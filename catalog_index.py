#!/usr/bin/env python3
"""SQLite FTS index over catalog recitations: title / description / tags /
thumbnail OCR / caption chunks (30s windows, 15s step, with start
offset). Disk-based, low RAM; built incrementally by build_index.py,
queried by bot.py for keyword search and transcript phrase matching.
"""
import json
import math
import os
import re
import sqlite3
import threading

import textnorm

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "catalog-index.sqlite3")
_lock = threading.Lock()
_conn = None


def db():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.executescript("""
        CREATE TABLE IF NOT EXISTS recitations(
            id TEXT PRIMARY KEY, title TEXT, description TEXT,
            tags TEXT, uploader TEXT, thumbnail TEXT, ocr_text TEXT,
            linked_ids TEXT, caption_lang TEXT, caption_chars INTEGER,
            status TEXT, fetched_at REAL);
        CREATE VIRTUAL TABLE IF NOT EXISTS lesson_fts USING fts5(
            id UNINDEXED, title, body);
        CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
            id UNINDEXED, start UNINDEXED, lang UNINDEXED, text);
        """)
        _conn.commit()
    return _conn


def _fts_query(words, phrase=False):
    ws = [w.replace('"', " ") for w in words if w and len(w) > 1]
    if not ws:
        return None
    if phrase:
        return '"' + " ".join(ws) + '"'
    return " OR ".join(f'"{w}"' for w in ws)


# ---------------- writing (build_index) ----------------

def lesson_status(lesson_id):
    with _lock:
        row = db().execute("SELECT status,fetched_at FROM recitations WHERE id=?",
                           (lesson_id,)).fetchone()
    return row if row else (None, 0)


def save_lesson(item, meta, chunks, ocr_text=""):
    """meta: description/tags/uploader/thumbnail/linked_ids/caption_lang.
    chunks: [(start_sec, lang, normalized_text)]. Idempotent replace."""
    # A caption-pending refetch must never wipe chunks/description/OCR
    # that an earlier fetch already indexed (429s are common).
    existing = get_lesson(item["id"]) or {}
    if not chunks and (existing.get("caption_chars") or 0) > 0:
        chunks = None  # sentinel: keep existing chunk_fts rows
    description = meta.get("description") or existing.get("description") or ""
    tags = meta.get("tags") or existing.get("tags") or []
    ocr_text = ocr_text or existing.get("ocr_text") or ""
    caption_lang = meta.get("caption_lang") or existing.get("caption_lang") or ""
    if chunks is None and existing.get("caption_lang"):
        # preserved chunks keep their real language; a pending
        # refetch must not relabel them 'pending' (elaraby anomaly)
        caption_lang = existing["caption_lang"]
    caption_chars = (sum(len(t) for _, _, t in chunks) if chunks
                     else existing.get("caption_chars") or 0)
    status = meta.get("status") or "done"
    # chunks preserved + status caption_pending stays pending: the
    # indexed chunks may be partial (abdel 0DeB3blbdJA: 7 chunks for a
    # 37-min recitation, marked done and never retried). Forcing 'done'
    # here would cancel the retry after a single 429.
    body = " ".join([
        textnorm.norm(description),
        textnorm.norm(" ".join(tags)),
        textnorm.norm(ocr_text),
        textnorm.norm(textnorm.title_core(item["title"])),
    ])
    with _lock:
        c = db()
        c.execute("INSERT OR REPLACE INTO recitations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (item["id"], item["title"], description,
                   json.dumps(tags, ensure_ascii=False),
                   meta.get("uploader") or existing.get("uploader") or "",
                   meta.get("thumbnail") or existing.get("thumbnail") or "",
                   ocr_text,
                   json.dumps(meta.get("linked_ids")
                              or existing.get("linked_ids") or []),
                   caption_lang, caption_chars, status,
                   meta.get("fetched_at") or 0))
        c.execute("DELETE FROM lesson_fts WHERE id=?", (item["id"],))
        c.execute("INSERT INTO lesson_fts VALUES(?,?,?)",
                  (item["id"], textnorm.norm(item["title"]), body))
        if chunks is not None:
            c.execute("DELETE FROM chunk_fts WHERE id=?", (item["id"],))
            c.executemany("INSERT INTO chunk_fts VALUES(?,?,?,?)",
                          [(item["id"], float(s), lang, t)
                           for s, lang, t in chunks])
        c.commit()


def mark_failed(lesson_id, title, fetched_at):
    with _lock:
        c = db()
        c.execute("INSERT INTO recitations(id,title,status,fetched_at)"
                  " VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET"
                  " status='failed', fetched_at=excluded.fetched_at"
                  " WHERE recitations.status IS NULL OR"
                  " recitations.status NOT IN ('done','caption_pending')",
                  (lesson_id, title, "failed", fetched_at))
        c.commit()


def stats():
    with _lock:
        c = db()
        total = c.execute("SELECT COUNT(*) FROM recitations").fetchone()[0]
        done = c.execute("SELECT COUNT(*) FROM recitations WHERE status='done'"
                         ).fetchone()[0]
        withcap = c.execute("SELECT COUNT(*) FROM recitations WHERE"
                            " caption_chars>0").fetchone()[0]
        chunks = c.execute("SELECT COUNT(*) FROM chunk_fts").fetchone()[0]
    return {"indexed": total, "done": done, "with_captions": withcap,
            "chunks": chunks}


def get_lesson(lesson_id):
    with _lock:
        row = db().execute(
            "SELECT id,title,description,tags,uploader,thumbnail,ocr_text,"
            "linked_ids,caption_lang,caption_chars FROM recitations WHERE id=?",
            (lesson_id,)).fetchone()
    if not row:
        return None
    keys = ("id", "title", "description", "tags", "uploader", "thumbnail",
            "ocr_text", "linked_ids", "caption_lang", "caption_chars")
    d = dict(zip(keys, row))
    for k in ("tags", "linked_ids"):
        try:
            d[k] = json.loads(d[k] or "[]")
        except Exception:
            d[k] = []
    return d


# ---------------- querying (bot) ----------------

def keyword_candidates(query, limit=12):
    """Recitations whose title/description/tags/OCR contain query words.
    Returns {id: matched_content_words_set}."""
    cw = list(dict.fromkeys(textnorm.content_words(query)))
    if not cw:
        return {}
    q = _fts_query(cw)
    out = {}
    try:
        with _lock:
            rows = db().execute(
                "SELECT id,title,body FROM lesson_fts WHERE lesson_fts"
                " MATCH ? LIMIT 200", (q,)).fetchall()
    except Exception:
        return {}
    stem_q = {textnorm.stem(w): w for w in cw}
    for lid, title, body in rows:
        text_stems = {textnorm.stem(w) for w in (title + " " + body).split()}
        hits = {orig for st, orig in stem_q.items() if st in text_stems}
        if hits:
            out[lid] = hits
    return dict(sorted(out.items(), key=lambda kv: -len(kv[1]))[:limit])


def caption_keyword_candidates(text, limit=8):
    """Distinctive-word overlap between a transcript/caption text and
    recitation caption chunks. Returns {id: (distinct_hits, best_start)}.
    Weak signal on its own; used only as supporting evidence."""
    cw = [w for w in dict.fromkeys(textnorm.content_words(text))
          if len(w) >= 4]
    if len(cw) < 4:
        return {}
    # rarest-looking words first (long words), cap query size
    cw = sorted(cw, key=lambda w: -len(w))[:40]
    q = _fts_query(cw)
    try:
        with _lock:
            rows = db().execute(
                "SELECT id,start,text FROM chunk_fts WHERE chunk_fts"
                " MATCH ? ORDER BY bm25(chunk_fts) LIMIT 300",
                (q,)).fetchall()
    except Exception:
        return {}
    qset = set(cw)
    per = {}
    for lid, start, ctext in rows:
        hits = qset & set(ctext.split())
        cur = per.setdefault(lid, [set(), float(start), 0])
        cur[0] |= hits
        if len(hits) > cur[2]:
            cur[2] = len(hits)
            cur[1] = float(start)
    out = {lid: (len(v[0]), v[1]) for lid, v in per.items()
           if len(v[0]) >= 4}
    return dict(sorted(out.items(), key=lambda kv: -kv[1][0])[:limit])


def _lcs_len(a, b):
    return _lcs_pos(a, b)[0]


def _lcs_pos(a, b):
    """Longest common contiguous word run: (length, start_in_b)."""
    if not a or not b:
        return 0, 0
    pos = {}
    for i, w in enumerate(b):
        pos.setdefault(w, []).append(i)
    best, best_j = 0, 0
    for i, w in enumerate(a):
        for j in pos.get(w, ()):
            k = 1
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            if k > best:
                best, best_j = k, j
    return best, best_j


def phrase_match(text, max_windows=24):
    """Match a transcript / clip-caption / exact clip title against
    catalog caption chunks.

    Exact phrase windows (5+ words) via FTS phrase queries, plus fuzzy
    10-word windows scored by longest common run inside top chunks
    (whisper wording differs from YouTube auto-captions).

    Returns [{id, exact_windows, longest_run, fuzzy_windows, offset}]
    sorted by strength. Conservative thresholds live in evidence.py.
    """
    ws = textnorm.words(text)
    exact_by_size = []
    if len(ws) < 5:
        # short exact title (e.g. «حبك للشيخ ممكن يفسده» = 4 words):
        # whole phrase first, then its 3-word windows
        if len(ws) >= 3:
            exact_by_size.append([(0,ws)])
            exact_by_size.append([(i,ws[i:i + 3])
                                  for i in range(len(ws) - 2)])
    else:
        for size in (8, 6, 5):
            if len(ws) < size:
                continue
            step = max(2, size // 2)
            seen, wins = set(), []
            for i in range(0, len(ws) - size + 1, step):
                w = tuple(ws[i:i + size])
                if w not in seen:
                    seen.add(w)
                    wins.append((i,list(w)))
            exact_by_size.append(wins[:max_windows])
    per = {}

    def note(lid, start, exact=0, run=0, fuzzy=0, pos=None, span=0,
             starts=None):
        cur = per.setdefault(lid, {"id": lid, "exact_windows": 0,
                                   "longest_run": 0, "fuzzy_windows": 0,
                                   "offsets": [], "positions": set(),
                                   "implied": []})
        cur["exact_windows"] += exact
        cur["fuzzy_windows"] += fuzzy
        cur["longest_run"] = max(cur["longest_run"], run)
        cur["offsets"].append(float(start))
        if pos is not None and exact:
            cur["positions"].update(range(pos, min(len(ws), pos+span)))
            # every occurrence of this window in the recitation, as an
            # implied clip start: a passage repeated inside one long
            # recitation (elaraby 63_AOCldyXo @747 vs @7120, 2026-12-28)
            # must surface as two clusters, never silently earliest
            for st in (starts or [start]):
                cur["implied"].append((float(st) - pos / 2.2, pos))

    try:
        with _lock:
            c = db()
            for wins in exact_by_size:
                hits_this_size = 0
                for wi,w in wins:
                    q = _fts_query(w, phrase=True)
                    if not q:
                        continue
                    rows = c.execute(
                        "SELECT id,start,text FROM chunk_fts WHERE chunk_fts"
                        " MATCH ? LIMIT 20", (q,)).fetchall()
                    hit_lessons = {}
                    for lid, start, ctext in rows:
                        # refine: phrase word position inside the 30s
                        # chunk approximates its second (chunk start
                        # alone can be ~25s early); keep EVERY
                        # occurrence, not only the earliest
                        cwords = ctext.split()
                        run, at = _lcs_pos(w, cwords)
                        frac = at / max(1, len(cwords))
                        est = float(start) + 30.0 * frac
                        hit_lessons.setdefault(lid, []).append(est)
                    for lid, starts in hit_lessons.items():
                        note(lid, min(starts), exact=1, run=len(w),
                             pos=wi, span=len(w), starts=starts)
                        hits_this_size += 1
                if hits_this_size:
                    break  # longest exact windows already matched
            # fuzzy windows: content-word OR query, verify run in python
            if len(ws) >= 8:
                for i in range(0, len(ws) - 7, 6):
                    win = ws[i:i + 12]
                    cw = [w for w in win if w not in textnorm.STOP
                          and len(w) > 2]
                    if len(cw) < 5:
                        continue
                    q = _fts_query(cw[:10])
                    rows = c.execute(
                        "SELECT id,start,text FROM chunk_fts WHERE"
                        " chunk_fts MATCH ? ORDER BY bm25(chunk_fts)"
                        " LIMIT 12", (q,)).fetchall()
                    best_per = {}
                    win_set = {w for w in win if len(w) > 2}
                    for lid, start, ctext in rows:
                        cwords = ctext.split()
                        run, run_at = _lcs_pos(win, cwords)
                        overlap = len(win_set & set(cwords))
                        # whisper vs caption wording differs: a window
                        # with most content words present in the chunk
                        # counts even without a long exact run
                        if (run >= 4 or overlap >= 7) and \
                                run + overlap > best_per.get(lid, (0, 0, 0))[0] \
                                + best_per.get(lid, (0, 0, 0))[2]:
                            est = float(start) + 30.0 * \
                                run_at / max(1, len(cwords))
                            best_per[lid] = (run, est, overlap)
                    for lid, (run, start, overlap) in best_per.items():
                        note(lid, start, run=run, fuzzy=1, pos=i, span=12)
    except Exception as e:
        print("phrase_match failed:", type(e).__name__, flush=True)
        return []
    out = []
    for cur in per.values():
        offs = sorted(cur.pop("offsets"))
        # offset estimate: earliest consistent hit (clip start region)
        cur["offset"] = offs[0] if offs else None
        positions=cur.pop("positions",set())
        cur["coverage"]=len(positions)/max(1,len(ws))
        cur["span"]=(max(positions)-min(positions)+1)/max(1,len(ws)) if positions else 0
        # repeated-passage clusters of implied clip starts
        implied = sorted(cur.pop("implied", []))
        groups = []
        for off, wi in implied:
            if groups and off - groups[-1][-1][0] <= 60:
                groups[-1].append((off, wi))
            else:
                groups.append([(off, wi)])
        clusters = []
        for g in groups:
            offs_g = sorted(o for o, _ in g)
            clusters.append({
                "offset": max(0.0, offs_g[len(offs_g) // 2]),
                "exact_windows": len({wi for _, wi in g}),
                "_wis": {wi for _, wi in g}})
        clusters.sort(key=lambda c: -c["exact_windows"])
        # Edited clip: opening windows match earlier, tail windows
        # (different clip positions, in order) match at a later
        # implied start and form the bigger cluster. Anchor on the
        # opening cluster; same-position clusters are repeats.
        _edited = None
        if len(clusters) >= 2:
            _n = max(1, len(ws))
            _opening = [c for c in clusters if c["_wis"]
                        and min(c["_wis"]) <= max(12, 0.15 * _n)
                        and max(c["_wis"]) >= 0.18 * _n
                        and c["exact_windows"] >= 3]
            if _opening:
                _op = min(_opening, key=lambda c: c["offset"])
                if any(c is not _op
                       and c["offset"] - _op["offset"] > 20
                       and min(c["_wis"]) > min(_op["_wis"])
                       and len(_op["_wis"] & c["_wis"])
                           <= 0.3 * len(_op["_wis"])
                       for c in clusters):
                    _edited = _op
        cur["offset_clusters"] = [
            {k: v for k, v in c.items() if not k.startswith("_")}
            for c in clusters[:4]]
        # offset must be the implied CLIP START, not the median hit
        # position inside the recitation: a 179s clip whose phrases hit
        # around 3217s actually starts at 3160s, and reporting the
        # hit median made the minute ~56s late (inf3_7xhcAs,
        # 2026-12-28). Fuzzy-only hits have no implied start, so
        # they carry no timestamp rather than a late guess.
        if clusters:
            cur["offset"] = (_edited or clusters[0])["offset"]
        elif cur["exact_windows"] == 0:
            cur["offset"] = None
        strong = [c for c in clusters if c["exact_windows"] >= 3]
        cur["offset_ambiguous"] = bool(
            len(strong) >= 2
            and abs(strong[0]["offset"] - strong[1]["offset"]) > 60
            and not _edited)
        cur["strength"] = (cur["exact_windows"] * 10 + cur["fuzzy_windows"] * 4
                           + cur["longest_run"])
        out.append(cur)
    out.sort(key=lambda x: -x["strength"])
    return out[:6]


# ---------------- on-demand candidate indexing / alignment ----------------

def chunks_from_segments(segments, lang="ar"):
    """Timed caption segments [(start, text)] -> 30s/15s chunks."""
    segs = []
    for start, text in segments or []:
        ws = textnorm.words(text)
        if ws:
            segs.append((float(start), ws))
    if not segs:
        return []
    end = segs[-1][0] + 5
    chunks, start = [], 0.0
    while start < end:
        ws = []
        for s, seg_ws in segs:
            if start <= s < start + 30:
                ws.extend(seg_ws)
        if len(ws) >= 5:
            chunks.append((start, lang, " ".join(ws)))
        start += 15
    return chunks


def index_caption_segments(item, segments, lang="ar"):
    """Index a catalog recitation's timed captions fetched on demand
    (prioritized: a user actually asked about this recitation). Existing
    description/tags/OCR are preserved by save_lesson."""
    chunks = chunks_from_segments(segments, lang)
    if not chunks:
        return 0
    import time as _time
    save_lesson(item, {"caption_lang": lang, "status": "done",
                       "fetched_at": _time.time()}, chunks)
    return len(chunks)


def distinctive_keyword_candidates(text, limit=10):
    """Catalog recitations whose title/description/tags/OCR share RARE
    words with a clip transcript/captions/title, IDF-weighted with
    title hits x3 and long descriptions normalized down.

    Plain keyword overlap is dominated by common words (الانسان،
    اللي، حياه) and long chapter-list descriptions; a renamed clip
    («قانون المصائب») is found through its rare spoken title words
    (اقرأ باسم ربك -> «إقرأ باسم ربك» recitation, ranked first).
    Returns [(id, score, [rare words])] best first."""
    q_words = {textnorm.stem(w) for w in textnorm.content_words(text or "")}
    if not q_words:
        return []
    try:
        with _lock:
            rows = db().execute(
                "SELECT id,title,body FROM lesson_fts").fetchall()
    except Exception:
        return []
    if not rows:
        return []
    docs, df = {}, {}
    for lid, title, body in rows:
        title_stems = {textnorm.stem(w) for w in title.split()
                       if len(w) > 2}
        body_stems = {textnorm.stem(w) for w in body.split()
                      if len(w) > 2}
        docs[lid] = (title_stems, body_stems, len(body.split()))
        for st in (title_stems | body_stems) & q_words:
            df[st] = df.get(st, 0) + 1
    n = len(rows)
    out = []
    for lid, (title_stems, body_stems, body_len) in docs.items():
        score, hits = 0.0, []
        for st in (title_stems | body_stems) & q_words:
            if df.get(st, 99) > 15:
                continue
            idf = math.log((n + 1) / (df[st] + 1)) + 0.5
            score += idf * (3.0 if st in title_stems else 1.0)
            hits.append(st)
        if not hits:
            continue
        if body_len > 60:
            score /= 1 + math.log10(body_len / 60)
        out.append((lid, round(score, 2), sorted(hits)))
    out.sort(key=lambda t: -t[1])
    return out[:limit]

def _word_stream(segments_or_text):
    """[(word, start_sec_or_None)] normalized word stream."""
    out = []
    if isinstance(segments_or_text, str):
        return [(w, None) for w in textnorm.words(segments_or_text)]
    for start, text in segments_or_text or []:
        for w in textnorm.words(text):
            out.append((w, float(start)))
    return out


def match_timed_segments(clip, lesson_segments):
    """Phrase-match clip captions/transcript (text or timed segments)
    against a recitation's timed caption segments.

    Returns {exact_windows, longest_run, fuzzy_windows, offset,
    strength}. Offset is MEASURED from recitation segment timestamps:
    with timed clip segments, lesson_t - clip_t per matched window
    (median of the consistent cluster); with clip text only, the
    speaking rate is fitted from exact hits across the clip and the
    clip start extrapolated (a single earliest window would report
    that window's minute, not the clip's). Exact windows are counted
    at the largest size (8/6/5) that hits, so overlapping smaller
    windows do not inflate strength. A verse alone can repeat across
    recitations, so callers must also check margin vs other candidates."""
    clip_words = _word_stream(clip)
    lesson_words = _word_stream(lesson_segments)
    if len(clip_words) < 4 or len(lesson_words) < 8:
        return {"exact_windows": 0, "longest_run": 0, "fuzzy_windows": 0,
                "offset": None, "strength": 0, "coverage": 0, "span": 0}
    lesson_only = [w for w, _ in lesson_words]
    pos = {}
    for j, w in enumerate(lesson_only):
        pos.setdefault(w, []).append(j)
    exact, longest, exact_size = 0, 0, 0
    exact_hits = []   # (clip_word_i, clip_t_or_None, lesson_t)
    for size in (8, 6, 5):
        if len(clip_words) < size:
            continue
        step = max(2, size // 2)
        seen_windows, hits = set(), []
        for i in range(0, len(clip_words) - size + 1, step):
            win = tuple(w for w, _ in clip_words[i:i + size])
            if win in seen_windows:
                continue
            seen_windows.add(win)
            found = 0
            for j in pos.get(win[0], ()):
                if tuple(lesson_only[j:j + size]) == win:
                    hits.append((i, clip_words[i][1],
                                 lesson_words[j][1]))
                    found += 1
                    if found >= 12:
                        break
        if hits:
            exact, longest, exact_hits, exact_size = len({h[0] for h in hits}), size, hits, size
            break
    fuzzy, fuzzy_hits = 0, []
    if len(clip_words) >= 8:
        for i in range(0, len(clip_words) - 7, 6):
            win = [w for w, _ in clip_words[i:i + 12]]
            cand_js = set()
            for w in win:
                if w not in textnorm.STOP and len(w) > 2:
                    cand_js.update(pos.get(w, ())[:40])
            best_run, best_j, best_overlap = 0, None, 0
            win_set = {w for w in win if len(w) > 2}
            for j in cand_js:
                seg = lesson_only[max(0, j - 6):j + 18]
                run, at = _lcs_pos(win, seg)
                overlap = len(win_set & set(seg))
                if run + overlap > best_run + best_overlap:
                    best_run, best_overlap = run, overlap
                    best_j = max(0, j - 6) + at
            longest = max(longest, best_run)
            if best_j is not None and (best_run >= 4 or best_overlap >= 7):
                fuzzy += 1
                fuzzy_hits.append((i, clip_words[i][1],
                                   lesson_words[best_j][1]))

    def _offset_from(hits):
        if not hits:
            return None
        if hits[0][1] is not None:  # timed clip segments
            offs = sorted(max(0.0, lt - ct) for _, ct, lt in hits
                          if lt - ct >= -5)
            if not offs:
                return None
            # edited clips (deletions/speed) make implied starts
            # drift later; the true start is the earliest tight
            # cluster, not the median of a 45s-wide cluster
            # (inf3_7xhcAs: hits 3160..3217, median gave 53:02,
            # true start 52:40, 2026-12-28)
            cluster = [o for o in offs if o - offs[0] <= 20]
            return cluster[len(cluster) // 2]
        # text-only clip: fit speaking rate (words/sec) from hit span
        hits = sorted(hits)
        rate = 2.2
        if len(hits) >= 2 and hits[-1][0] - hits[0][0] >= 20:
            span_t = hits[-1][2] - hits[0][2]
            if span_t > 0:
                rate = min(3.5, max(1.2,
                                     (hits[-1][0] - hits[0][0]) / span_t))
        offs = sorted(lt - i / rate for i, _, lt in hits)
        # consistent cluster around the median estimate
        med = offs[len(offs) // 2]
        cluster = [o for o in offs if abs(o - med) <= 30]
        return max(0.0, cluster[len(cluster) // 2]) if cluster else None

    # Repeated-passage guard (2026-12-28): cluster ALL exact
    # occurrences by implied clip start. The old first-occurrence
    # scan reported the EARLIER repeat's minute (747) for a clip
    # whose audio sits at the later repeat (7120). Two strong
    # clusters = caption sequence alone cannot choose the minute;
    # callers must resolve by audio alignment / transcript proof.
    def _clusters(hits):
        implied = []
        for i, ct, lt in hits:
            off = (lt - ct) if ct is not None else (lt - i / 2.2)
            if off >= -5:
                implied.append((max(0.0, off), i, ct, lt))
        implied.sort()
        groups = []
        for rec in implied:
            if groups and rec[0] - groups[-1][-1][0] <= 45:
                groups[-1].append(rec)
            else:
                groups.append([rec])
        out = []
        for g in groups:
            wins = sorted({r[1] for r in g})
            positions = set()
            for i in wins:
                positions.update(range(i, min(len(clip_words),
                                               i + exact_size)))
            refined = _offset_from([(r[1], r[2], r[3]) for r in g])
            offs_g = sorted(r[0] for r in g)
            out.append({
                "offset": refined if refined is not None
                          else offs_g[len(offs_g) // 2],
                "exact_windows": len(wins),
                "coverage": len(positions) / max(1, len(clip_words)),
                "span": (max(positions) - min(positions) + 1)
                        / max(1, len(clip_words)) if positions else 0,
                "_positions": positions})
        out.sort(key=lambda c: (-c["exact_windows"], -c["coverage"],
                                c["offset"]))
        return out

    clusters = _clusters(exact_hits)
    # Edited/montage clip (dm8glpKkUDQ, 2026-12-29): opening words
    # match at 80:44, a ~42s deletion makes the tail match at an
    # implied start ~54s later, and the tail cluster is bigger, so
    # clusters[0] reported 81:46. Clusters covering DIFFERENT clip
    # positions in order = an edit: anchor the minute on the
    # opening cluster. Clusters covering the SAME positions = a
    # repeated passage: the ambiguity guard below still applies.
    _edited = None
    if len(clusters) >= 2:
        _n = max(1, len(clip_words))
        _opening = [c for c in clusters if c["_positions"]
                    and min(c["_positions"]) <= max(12, 0.15 * _n)
                    and max(c["_positions"]) >= 0.18 * _n
                    and c["exact_windows"] >= 3]
        if _opening:
            _op = min(_opening, key=lambda c: c["offset"])
            # a later cluster over later, mostly disjoint clip
            # positions (boundary-crossing windows may overlap a
            # little) confirms an edit, whether or not the opening
            # cluster is already the biggest
            if any(c is not _op
                   and c["offset"] - _op["offset"] > 20
                   and min(c["_positions"]) > min(_op["_positions"])
                   and len(_op["_positions"] & c["_positions"])
                       <= 0.3 * len(_op["_positions"])
                   for c in clusters):
                _edited = _op
    strong = [c for c in clusters
              if c["exact_windows"] >= 3 and c["coverage"] >= 0.30
              and c["span"] >= 0.50]
    ambiguous = bool(len(strong) >= 2
                     and abs(strong[0]["offset"]
                             - strong[1]["offset"]) > 60
                     and not _edited)
    if clusters:
        _chosen = _edited or clusters[0]
        offset = _chosen["offset"]
        exact = (sum(c["exact_windows"] for c in clusters)
                 if _edited else clusters[0]["exact_windows"])
        positions = (set().union(*[c["_positions"] for c in clusters])
                     if _edited else clusters[0]["_positions"])
    else:
        offset = _offset_from(fuzzy_hits)
        positions = set()
    return {"exact_windows": exact, "longest_run": longest,
            "fuzzy_windows": fuzzy, "offset": offset,
            "coverage": len(positions)/max(1,len(clip_words)),
            "span": (max(positions)-min(positions)+1)/max(1,len(clip_words)) if positions else 0,
            "offset_clusters": [{k: v for k, v in c.items()
                                 if not k.startswith("_")}
                                for c in clusters[:4]],
            "offset_ambiguous": ambiguous,
            "strength": exact * 10 + fuzzy * 4 + longest}

