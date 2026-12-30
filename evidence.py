#!/usr/bin/env python3
"""Conservative evidence scoring for recitation identification.

Rule (Mohamed): identify alone whenever evidence allows; choices only
when truly uncertain, max 3 (Mohamed 2026-12-29), top labeled «أنا برجح إنه يكون ده» with
distinguishing info. Never assert a recitation on one weak signal
(e.g. a few title words appearing in a transcript).
"""
import re

import catalog_index
import textnorm


def _title_stems(title):
    return [textnorm.stem(w)
            for w in textnorm.content_words(textnorm.title_core(title))]


def distinguishing(item, offset=None):
    """Human distinguishing info for a choice button/message:
    series/topic from title + duration (+ caption snippet if indexed)."""
    core = textnorm.title_core(item["title"])
    dur = int(item.get("duration") or 0)
    dur_txt = f"{dur//3600} ساعة و{(dur%3600)//60} دقيقة" if dur >= 3600 \
        else f"{max(1, dur//60)} دقيقة"
    bits = [core, f"مدته {dur_txt}"]
    info = catalog_index.get_lesson(item["id"])
    if info and info.get("description"):
        first = re.split(r"[\n#]", info["description"])[0].strip()
        if len(first) > 12 and textnorm.norm(first) not in textnorm.norm(core) \
                and not textnorm.mentions_sheikh(first) \
                and "اشترك" not in first and "قناة" not in first:
            bits.append(first[:90])
    if offset is not None:
        bits.append(f"⏱ المقطع بيبدأ عند {int(offset)//60}:{int(offset)%60:02d} منه")
    else:
        bits.append("⏱ توقيت المقطع جواه لسه ما اتحددش")
    return " — ".join(bits)


class Candidate:
    __slots__ = ("item", "score", "reasons", "offset", "decisive",
                 "signal_types")

    def __init__(self, item):
        self.item = item
        self.score = 0.0
        self.reasons = []
        self.offset = None
        self.decisive = False
        self.signal_types = set()

    def add(self, points, reason, signal, offset=None, decisive=False):
        self.score += points
        self.reasons.append(reason)
        self.signal_types.add(signal)
        if offset is not None and (self.offset is None
                                   or signal == "fingerprint"):
            self.offset = offset
        if decisive:
            self.decisive = True


def _rank(cands, want_summary=False):
    # full recitation wins ties; summaries (ملخص) penalized unless asked
    for c in cands.values():
        if not want_summary and "ملخص" in c.item["title"]:
            c.score *= 0.72
    # A short catalog excerpt must not outrank the fuller recitation
    # with the exact same title core just because its own captions
    # phrase-match. Recitation tuning (2026-12-29): fuller means
    # >=300s (catalog median ~588s; lesson-era 900s missed most
    # canonical items), compilations >5400s never penalize a normal
    # excerpt/complete surah, and a fingerprint-proved candidate is
    # never penalized (same surah, different recording is common).
    by_core = {}
    for c in cands.values():
        core = textnorm.norm(textnorm.title_core(c.item["title"]))
        by_core.setdefault(core, []).append(c)
    for group in by_core.values():
        if len(group) < 2:
            continue
        fullest = max(group, key=lambda c: c.item.get("duration") or 0)
        full_d = fullest.item.get("duration") or 0
        if full_d < 300 or full_d > 5400:
            continue
        for c in group:
            if c is not fullest and "fingerprint" not in c.signal_types and \
                    (c.item.get("duration") or 0) * 2 <= full_d:
                c.score *= 0.55
                c.decisive = False
    # decisive evidence breaks score ties before duration: a proved
    # recitation must never be buried under a longer rival whose capped
    # points merely saturated to the same total (sample-200 replay,
    # 2026-12-28: true recitation decisive at 121, rivals also 121)
    # Duration tie-break capped at 5400s: a multi-hour compilation
    # must not outrank a complete surah/excerpt on length alone;
    # among capped items the shorter (more usable) one wins.
    out = sorted(cands.values(),
                 key=lambda c: (-c.score, not c.decisive,
                                -min(c.item.get("duration") or 0, 5400),
                                c.item.get("duration") or 0))
    return [c for c in out if c.score >= 18]


def decide(ranked):
    """-> ('assert', cand) | ('choices', [cand, ...max3]) | ('none', [])"""
    if not ranked:
        return "none", []
    top = ranked[0]
    second = ranked[1].score if len(ranked) > 1 else 0
    margin = top.score - second
    if top.decisive and margin >= 8:
        return "assert", [top]
    if top.score >= 72 and len(top.signal_types) >= 2 and margin >= 22:
        return "assert", [top]
    if top.score >= 88 and margin >= 30 and len(top.signal_types) >= 2:
        return "assert", [top]
    if top.score >= 30:
        return "choices", ranked[:3]
    return "none", []


def score_clip(catalog_by_id, *, clip_title="", beside="", description="",
               comments_text="", ocr_text="", linked_ids=(),
               clip_duration=None, fingerprint=(), phrase_sources=(),
               transcript=""):
    """Aggregate all clip evidence. phrase_sources: list of
    (source_name, phrase_match_results). fingerprint:
    [(mean, max_r, item, offset)]."""
    cands = {}

    def cand(item):
        if item["id"] not in cands:
            cands[item["id"]] = Candidate(item)
        return cands[item["id"]]

    # 1) description links a catalog recitation («لسماع التلاوة كاملةاً: …»)
    desc_norm = textnorm.norm(description)
    says_full = any(w in desc_norm for w in
                    ("كاملا", "التلاوة الكاملة", "التلاوه كامله",
                     "اسمع التلاوة", "لسماع", "سورة كاملة"))
    for lid in linked_ids or ():
        item = catalog_by_id.get(lid)
        if item and (says_full or (clip_duration or 10**9) <= 900):
            cand(item).add(100, "وصف المقطع رابط التلاوة الكاملة نفسه",
                           "desc_link", decisive=True)

    # 2) audio fingerprint
    if fingerprint:
        mean0 = fingerprint[0][0]
        margin = mean0 - (fingerprint[1][0] if len(fingerprint) > 1 else 0)
        for i, fp in enumerate(fingerprint[:3]):
            mean, mx, item, offset = fp[:4]
            consistent = fp[4] if len(fp) > 4 else 3
            if mean < 0.42:
                continue
            decisive = i == 0 and mean >= 0.60 and margin >= 0.12 \
                and (consistent >= 2 or mean >= 0.75)
            cand(item).add(mean * 95 + (margin * 40 if i == 0 else 0),
                           f"بصمة صوتية {mean:.2f}", "fingerprint",
                           # decisive fingerprint identity (mean>=0.60,
                           # margin>=0.12, consistent>=2) also proves
                           # its measured minute; withholding it gave
                           # a correct recitation with no minute
                           # (nx2qxiJJRaw 0.628/2 @1645, 2026-12-28)
                           offset=(offset if decisive or mean >= 0.70 or
                                   (mean >= 0.62 and consistent >= 4)
                                   else None),
                           decisive=decisive)

    # 3) caption phrase matching (clip captions / transcript / title)
    phrase_best={}
    for source, results in phrase_sources:
        if not results:
            continue
        top_strength = results[0]["strength"]
        second = results[1]["strength"] if len(results) > 1 else 0
        for i, r in enumerate(results[:3]):
            item = catalog_by_id.get(r["id"])
            if not item:
                continue
            pts = min(54, r["exact_windows"] * 18) \
                + min(24, r["fuzzy_windows"] * 8) \
                + min(20, r["longest_run"] * 1.5)
            if source == "title":
                pts = min(pts, 40)  # short title phrase: strong, not alone
            cov=r.get("coverage",0); span=r.get("span",0)
            if r["exact_windows"] == 0:
                # fuzzy-only (no exact window): weak support, must not
                # saturate to the same cap as a candidate with exact
                # windows (WzuNBQ3AbwY distorted, sample-200 replay)
                pts = min(pts, 15)
            if cov < 0.15: pts=min(pts,25)
            elif cov < 0.30: pts=min(pts,45)
            # Point caps saturate: a rival containing only part of the
            # passage reached the same 121 total as the proved recitation
            # (strength 114 vs 298, coverage 0.37 vs 0.99) and the
            # margin vanished. When the top candidate is proved
            # containment, scale rivals by relative strength so the
            # ordering phrase_match measured survives into decide().
            # True twins (ratio ~1) stay tied -> choices, never a
            # confident guess. No threshold is lowered.
            top_r = results[0]
            if i > 0 and source != "title" and top_strength > 0 \
                    and top_r.get("coverage", 0) >= 0.30 \
                    and top_r.get("span", 0) >= 0.50 \
                    and top_r["exact_windows"] >= 3:
                pts *= max(0.45, r["strength"] / top_strength)
            second_r = results[1] if len(results) > 1 else None
            second_proved = bool(second_r
                                 and second_r.get("coverage", 0) >= 0.30
                                 and second_r.get("span", 0) >= 0.50
                                 and second_r["exact_windows"] >= 3)
            # If a rival also proved-contains the passage (compilation
            # / twin recording), saturation no longer vetoes the
            # margin, so require real strength dominance (>=12%)
            # before asserting; otherwise choices with the top
            # recommended. Fingerprint proof in the full pipeline
            # remains the discriminator for true twins.
            # Recitations: Qur'an text is identical across reciters
            # and the same passage sits in several Ebada recordings
            # (excerpt / complete surah / compilation), so a caption
            # or transcript phrase match proves WHICH VERSES, not
            # whose recording. It earns points + measured offset but
            # is never decisive alone; fingerprint (or title +
            # verified-uploader support) must carry identity.
            decisive = False
            pts=max(0,pts-phrase_best.get(item["id"],0))
            phrase_best[item["id"]]=phrase_best.get(item["id"],0)+pts
            cand(item).add(pts,
                           f"عبارة مطابقة في تفريغ التلاوة ({source}: "
                           f"exact={r['exact_windows']} "
                           f"run={r['longest_run']})",
                           f"phrase_{source}",
                           offset=(None if r.get("offset_ambiguous")
                                   else r.get("offset")),
                           decisive=decisive)

    # 4) exact title phrase + title token overlap (clip title / beside)
    query_text = " ".join(x for x in (clip_title, beside) if x).strip()
    q_core = textnorm.title_core(clip_title) if clip_title else beside
    q_norm = textnorm.norm(q_core)
    q_stems = [textnorm.stem(w) for w in textnorm.content_words(q_core)]
    if len(q_stems) >= 2:
        exact_hits = []
        for item in catalog_by_id.values():
            t_core = textnorm.title_core(item["title"])
            t_norm = textnorm.norm(t_core)
            t_stems = _title_stems(item["title"])
            if len(q_norm) >= 10 and (q_norm in t_norm or
                                      (len(t_norm) >= 10 and t_norm in q_norm)):
                exact_hits.append(item)
                cand(item).add(58, "عنوان المقطع مطابق لعنوان التلاوة",
                               "title_exact")
            elif q_stems and t_stems:
                matched = [s for s in set(q_stems) if s in set(t_stems)]
                if matched:
                    ratio = len(matched) / len(set(q_stems))
                    pts = ratio * 34 + (14 if ratio == 1.0 else 0)
                    if pts >= 12:
                        cand(item).add(pts, f"كلمات العنوان {len(matched)}/"
                                       f"{len(set(q_stems))}", "title_tokens")
        whole = [i for i in exact_hits
                 if textnorm.norm(textnorm.title_core(i["title"])) == q_norm]
        # bare surah name («سورة الكهف», 1 content word) exact-matching
        # a short excerpt title must not decisively beat the complete
        # surah versions: require >=2 content words for decisive
        if len(whole) == 1 and len(set(q_stems)) >= 2:
            # clip title IS the recitation title, not merely inside a
            # longer title («قانون السببية» vs «افهم قانون السببية»)
            c = cand(whole[0])
            c.decisive = True
            c.score += 35
            c.reasons.append("عنوان المقطع هو عنوان التلاوة نفسه بالظبط")
        elif len(exact_hits) == 1:
            c = cand(exact_hits[0])
            c.decisive = True
            c.score += 25
        elif len(exact_hits) > 1:
            # same exact title in catalog as clip + full recitation
            # (e.g. «ماذا يعني أن الله على كل شيء قدير» 5:40 vs 30:38):
            # the clearly fuller one is the recitation the clip is from
            exact_hits.sort(key=lambda i: -(i.get("duration") or 0))
            top_d = exact_hits[0].get("duration") or 0
            second_d = exact_hits[1].get("duration") or 0
            if 300 <= top_d <= 5400 and top_d >= second_d * 2:
                c = cand(exact_hits[0])
                c.decisive = True
                c.score += 25
                c.reasons.append("أطول نسخة كاملة بنفس العنوان بالظبط")

    # 5) comments / OCR mentioning a recitation title core
    for source, text, cap in (("comments", comments_text, 30),
                              ("ocr", ocr_text, 30)):
        if not text:
            continue
        nt = textnorm.norm(text)
        t_stems_text = {textnorm.stem(w)
                        for w in textnorm.content_words(text)}
        for item in catalog_by_id.values():
            core_norm = textnorm.norm(textnorm.title_core(item["title"]))
            core_stems = set(_title_stems(item["title"]))
            if len(core_norm) >= 12 and core_norm in nt:
                cand(item).add(cap, f"عنوان التلاوة مذكور في {source}",
                               source)
            elif len(core_stems) >= 2 and core_stems <= t_stems_text:
                cand(item).add(cap * 0.7,
                               f"كلمات عنوان التلاوة في {source}", source)

    # 6) index keyword evidence (description/tags/OCR of recitations)
    if query_text:
        for lid, hits in catalog_index.keyword_candidates(query_text).items():
            item = catalog_by_id.get(lid)
            if item and len(hits) >= 2:
                cand(item).add(min(20, len(hits) * 5),
                               f"وصف/وسوم التلاوة فيها {len(hits)} كلمات",
                               "index_keywords")

    # 7) transcript distinctive-word overlap with captions (supporting)
    if transcript:
        for lid, (hits, start) in \
                catalog_index.caption_keyword_candidates(transcript).items():
            item = catalog_by_id.get(lid)
            if item and hits >= 6:
                cand(item).add(15 if hits < 10 else 25,
                               f"كلمات مميزة مشتركة مع تفريغ التلاوة ({hits})",
                               "caption_keywords")
    return _rank(cands, want_summary="ملخص" in (clip_title + beside))


def score_search(query, catalog):
    """User typed words (not a link). Exact title phrase wins outright;
    otherwise title stems + index keywords + caption phrase/keywords."""
    by_id = {i["id"]: i for i in catalog}
    cands = {}

    def cand(item):
        if item["id"] not in cands:
            cands[item["id"]] = Candidate(item)
        return cands[item["id"]]

    q_norm = textnorm.norm(textnorm.title_core(query))
    q_stems = [textnorm.stem(w) for w in textnorm.content_words(query)]
    q_set = set(q_stems)
    if not q_set:
        return []
    exact = []
    for item in catalog:
        t_norm = textnorm.norm(textnorm.title_core(item["title"]))
        t_set = set(_title_stems(item["title"]))
        if len(q_norm) >= 8 and q_norm in t_norm:
            exact.append(item)
            cand(item).add(70, "عبارة البحث في عنوان التلاوة", "title_exact")
        elif q_set and t_set:
            matched = q_set & t_set
            if matched:
                ratio = len(matched) / len(q_set)
                pts = ratio * 45 + (18 if ratio == 1.0 else 0)
                # series number in query must match title number
                q_nums = {w for w in textnorm.words(query) if w.isdigit()}
                t_nums = {w for w in textnorm.words(item["title"])
                          if w.isdigit()}
                if q_nums and not (q_nums & t_nums):
                    pts *= 0.35
                elif q_nums and q_nums & t_nums:
                    pts += 15
                if pts >= 14:
                    cand(item).add(pts, "كلمات العنوان", "title_tokens")
    whole = [i for i in exact
             if textnorm.norm(textnorm.title_core(i["title"])) == q_norm]
    if len(whole) == 1 and len(q_set) >= 2:
        c = cand(whole[0])
        c.decisive = True
        c.score += 40
        c.reasons.append("البحث هو عنوان التلاوة نفسه بالظبط")
    elif len(exact) == 1:
        c = cand(exact[0])
        c.decisive = True
        c.score += 30
    elif len(exact) > 1:
        exact.sort(key=lambda i: -(i.get("duration") or 0))
        top_d = exact[0].get("duration") or 0
        second_d = exact[1].get("duration") or 0
        if 300 <= top_d <= 5400 and top_d >= second_d * 2:
            c = cand(exact[0])
            c.decisive = True
            c.score += 30
            c.reasons.append("أطول نسخة كاملة بنفس العنوان بالظبط")
    for lid, hits in catalog_index.keyword_candidates(query).items():
        item = by_id.get(lid)
        if item and len(hits) >= max(2, len(q_set) - 1):
            cand(item).add(min(22, len(hits) * 6), "وصف/وسوم التلاوة",
                           "index_keywords")
    # phrase inside captions (user typed words they heard, e.g. the
    # opening verse «يأتي البند الثاني وهو وما أصابكم من مصيبة…»):
    # a strong exact phrase with a clear margin is decisive alone —
    # previously it scored 54 and only ever produced a choice.
    if len(textnorm.words(query)) >= 4:
        results = catalog_index.phrase_match(query)
        top_strength = results[0]["strength"] if results else 0
        second = results[1]["strength"] if len(results) > 1 else 0
        for i, r in enumerate(results[:3]):
            item = by_id.get(r["id"])
            if item and (r["exact_windows"] >= 1 or r["longest_run"] >= 5):
                strong = (r["exact_windows"] >= 2
                          or r["longest_run"] >= 8
                          or (r["exact_windows"] >= 1
                              and r["fuzzy_windows"] >= 2))
                cand(item).add(
                    72 + min(20, r["longest_run"] * 2) if strong
                    else 38 + min(20, r["longest_run"] * 2),
                    "العبارة موجودة في تفريغ التلاوة",
                    "phrase_search", offset=(None if r.get("offset_ambiguous") else r.get("offset")),
                    decisive=bool(i == 0 and strong
                                  and top_strength >= second + 8))
        # distinctive-word overlap with captions (supporting signal,
        # e.g. whisper-garbled verse words still share rare words)
        for lid, (hits, start) in \
                catalog_index.caption_keyword_candidates(query).items():
            item = by_id.get(lid)
            if item and hits >= 6:
                cand(item).add(15 if hits < 10 else 25,
                               f"كلمات مميزة مشتركة مع تفريغ التلاوة ({hits})",
                               "caption_keywords")
    return _rank(cands, want_summary="ملخص" in query)
