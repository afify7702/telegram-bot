#!/usr/bin/env python3
"""Link identification stages for the Mohamed Ebada (عبادة القلب) bot.

CLI modes (JSON on stdout):
  metadata URL   structured: title/description/uploader/tags/duration/
                 thumbnail/comments/linked_ids/clip_captions
                 (yt-dlp + facebook-cli post+comments + oEmbed + OG,
                  raced in parallel, each with hard timeouts)
  download URL DIR   clip audio/video (first ~2.5 min, size-capped)
  search QUERY       external verified search, all platforms
  transcribe PATH    whisper transcript
External results are ONLY returned when محمد عبادة is verified in
title/description/uploader (fetched, not just search snippet) and the
query phrase/words actually match. Exact-title phrase wins ranking.
"""
import time
import html as html_mod
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "vendor"))
sys.path.insert(0, BASE)
import textnorm
from textnorm import norm

FB_CLI = os.environ.get("FB_CLI", "")  # optional; empty disables facebook-cli metadata
WHISPER_PY = os.environ.get("WHISPER_PY", sys.executable)
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "ar,en;q=0.8"}


def _run_json(cmd, timeout):
    try:
        out = subprocess.check_output(cmd, timeout=timeout,
                                      stderr=subprocess.DEVNULL)
        return json.loads(out.decode("utf-8", "ignore"))
    except Exception as e:
        print("cmd failed", cmd[0], type(e).__name__, flush=True)
        return None


# ---------------- metadata sources ----------------

def facebook_metadata(url):
    """facebook-cli (read-only): decode share links, post caption +
    top comments (comments often name the full recitation)."""
    target = url
    if "/share/" in url:
        d = _run_json([FB_CLI, "link-sharing", "decode-url", "--url", url], 25)
        if d:
            target = d.get("original_url") or target
    d = _run_json([FB_CLI, "post", "read", "--url", target], 25)
    out = {"title": "", "description": "", "uploader": "",
           "comments": "", "thumbnail": ""}
    post_id = None
    if d:
        for p in d.get("posts", []) or [d]:
            if not isinstance(p, dict):
                continue
            post_id = post_id or p.get("post_id") or p.get("id")
            for k in ("post_caption", "caption", "text", "title"):
                if p.get(k) and len(str(p[k])) > len(out["description"]):
                    out["description"] = str(p[k])
            for k in ("owner_name", "username", "author_name", "page_name"):
                if p.get(k):
                    out["uploader"] = str(p[k])
                    break
            for k in ("thumbnail", "image", "photo_url", "preview_image"):
                if p.get(k):
                    out["thumbnail"] = str(p[k])
                    break
    if post_id:
        c = _run_json([FB_CLI, "post", "comments", "read",
                       "--post-id", str(post_id), "--limit", "20"], 25)
        texts = []
        if c:
            for cm in c.get("comments", []) or c.get("data", []) or []:
                if isinstance(cm, dict):
                    t = cm.get("text") or cm.get("message") or cm.get("body")
                    if t:
                        texts.append(str(t))
        out["comments"] = " ".join(texts)[:4000]
    if out["description"]:
        out["title"] = out["description"].split("\n")[0][:200]
    return out


def oembed_text(url):
    for host, endpoint in [
            ("youtube", "https://www.youtube.com/oembed?format=json&url="),
            ("youtu.be", "https://www.youtube.com/oembed?format=json&url="),
            ("tiktok", "https://www.tiktok.com/oembed?url="),
            ("soundcloud", "https://soundcloud.com/oembed?format=json&url=")]:
        if host in url:
            try:
                req = urllib.request.Request(
                    endpoint + urllib.parse.quote(url, safe=""), headers=UA)
                with urllib.request.urlopen(req, timeout=12) as r:
                    d = json.load(r)
                return {"title": d.get("title") or "",
                        "uploader": d.get("author_name") or "",
                        "thumbnail": d.get("thumbnail_url") or "",
                        "description": d.get("description") or ""}
            except Exception as e:
                print("oembed failed:", type(e).__name__, flush=True)
    return {}


def og_text(url):
    urls = [url]
    m = re.search(r"instagram\.com/(?:reel|p|tv)/([\w-]+)", url)
    if m:
        urls.append(f"https://www.instagram.com/p/{m.group(1)}/embed/captioned/")
    out = {"title": "", "description": "", "thumbnail": "", "comments": ""}
    for u in urls:
        try:
            req = urllib.request.Request(u, headers=UA)
            with urllib.request.urlopen(req, timeout=12) as r:
                page = r.read(800_000).decode("utf-8", "ignore")
            for pat, key in [
                    (r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', "title"),
                    (r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']', "title"),
                    (r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)', "description"),
                    (r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description["\']', "description"),
                    (r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', "thumbnail"),
                    (r'"caption"\s*:\s*\{\s*"text"\s*:\s*"((?:[^"\\]|\\.){5,800})"', "description"),
                    (r'"accessibility_caption"\s*:\s*"((?:[^"\\]|\\.){5,800})"', "comments")]:
                for hit in re.findall(pat, page, re.I):
                    try:
                        hit = json.loads(f'"{hit}"') if "\\" in hit else hit
                    except Exception:
                        pass
                    hit = html_mod.unescape(hit).strip()
                    if "log in" in hit.lower() or "login" in hit.lower():
                        continue
                    if len(hit) > len(out[key]):
                        out[key] = hit
        except Exception as e:
            print("og fetch failed:", type(e).__name__, flush=True)
    return out


def _caption_segments(info):
    """Arabic (else English) timed caption segments of a video:
    (lang, [[start_sec, text], ...]). Timed segments let the bot
    MEASURE a clip's mm:ss offset inside a recitation (recitation segment
    time minus clip segment time) instead of estimating it."""
    subs, auto = info.get("subtitles") or {}, \
        info.get("automatic_captions") or {}
    for lang, source in (("ar", subs), ("ar", auto), ("en", auto)):
        tracks = [t for t in source.get(lang) or []
                  if t.get("ext") == "json3" and t.get("url")]
        if not tracks:
            continue
        try:
            req = urllib.request.Request(tracks[0]["url"], headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read(20_000_000).decode("utf-8", "ignore"))
            segments = []
            for ev in data.get("events") or []:
                text = "".join(s.get("utf8", "")
                               for s in ev.get("segs") or [])
                text = re.sub(r"\s+", " ", text).strip()
                if text:
                    segments.append([round((ev.get("tStartMs") or 0)
                                           / 1000.0, 2), text])
            if segments:
                return lang, segments
        except Exception as e:
            print("captions failed:", type(e).__name__, flush=True)
            return "", []
    return "", []


def _clip_captions(info):
    """Caption text of the clip itself. NOT truncated at 8000 chars:
    a 37-minute recitation's phrase at 27:45 sits past char 9000, and
    truncating silently broke phrase matching for long recitations."""
    _lang, segments = _caption_segments(info)
    return " ".join(t for _s, t in segments)[:80000]

def ytdlp_metadata(url, comments=True):
    try:
        import yt_dlp
        opts = {"quiet": True, "no_warnings": True, "socket_timeout": 15,
                "retries": 1, "extractor_retries": 1,
                "extractor_args": {"youtube": {"lang": ["ar"]}}}
        if comments and ("youtube" in url or "youtu.be" in url):
            opts["getcomments"] = True
            opts["extractor_args"]["youtube"].update(
                {"max_comments": ["20", "20", "0", "0"],
                 "comment_sort": ["top"]})
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                d = y.extract_info(url, download=False)
        except Exception:
            # bot-check is client-dependent; tv_embedded/android_vr
            # often pass where web/android fail
            d = None
            clients = ("tv_embedded", "android_vr", "mweb", "ios") \
                if ("youtube" in url or "youtu.be" in url) else ()
            for client in clients:
                try:
                    opts["extractor_args"] = {"youtube": {
                        "lang": ["ar"], "player_client": [client]}}
                    with yt_dlp.YoutubeDL(opts) as y:
                        d = y.extract_info(url, download=False)
                    break
                except Exception:
                    continue
            if d is None:
                raise RuntimeError("metadata all clients failed")
        if d.get("_type") == "playlist" and d.get("entries"):
            d = d["entries"][0]
        comment_text = " ".join(
            (c.get("text") or "") for c in (d.get("comments") or []))[:4000]
        cap_lang, cap_segments = _caption_segments(d)
        return {"title": d.get("title") or "",
                "description": d.get("description") or "",
                "uploader": d.get("uploader") or d.get("channel") or "",
                "duration": d.get("duration"),
                "tags": d.get("tags") or [],
                "thumbnail": d.get("thumbnail") or "",
                "comments": comment_text,
                "caption_lang": cap_lang,
                "caption_segments": cap_segments,
                "clip_captions": " ".join(
                    t for _s, t in cap_segments)[:80000]}
    except Exception as e:
        print("yt-dlp metadata failed:", type(e).__name__, str(e)[:160],
              flush=True)
        return {}


# ---------------- Telegram public post (2026-12-30, Afifi 807) ----------------
# t.me itself connection-closes from this network (yt-dlp telegram:embed
# and plain fetch both fail in ~1-4s), so every Telegram post link got
# empty metadata + failed download -> instant apology, even when the
# recitation is in the catalog. The same embed on telegram.me answers:
# post text/author/duration/thumbnail and, when Telegram allows embed
# streaming, the direct video/audio URL. Large videos (807: 23.5MB)
# get NO media URL in the embed (video_player not_supported); then the
# post text still identifies candidates, but no minute is invented.
_TG_POST_RE = re.compile(
    r"https?://(?:t\.me|telegram\.me)/([A-Za-z0-9_]{3,})/(\d+)")

def telegram_post(url):
    """Public Telegram post -> metadata dict (+media_url) or {} on
    fetch failure. A fetched post with no embed media returns the
    text with media_url='' (too large for embed / text-only post)."""
    m = _TG_POST_RE.search(url or "")
    if not m or m.group(1) in ("s", "c", "joinchat", "addstickers"):
        return {}
    ch, mid = m.group(1), m.group(2)
    embed = f"https://telegram.me/{ch}/{mid}?embed=1&single"
    try:
        req = urllib.request.Request(embed, headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            page = r.read(600_000).decode("utf-8", "ignore")
    except Exception as e:
        print("telegram embed failed:", type(e).__name__, flush=True)
        return {}
    def clean(frag):
        frag = re.sub(r"<br\s*/?>", " ", frag or "")
        frag = re.sub(r"<[^>]+>", " ", frag)
        return re.sub(r"\s+", " ", html_mod.unescape(frag)).strip()
    tm = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>',
                   page, re.S)
    text = clean(tm.group(1)) if tm else ""
    am = re.search(r'tgme_widget_message_author[^>]*>(.*?)</a>',
                   page, re.S)
    author = clean(am.group(1)) if am else ch
    dm = re.search(r'duration[^>]*>([\d:]+)</time>', page)
    duration = None
    if dm:
        parts = [int(x) for x in dm.group(1).split(":")]
        duration = 0
        for p in parts:
            duration = duration * 60 + p
    thumb = re.search(
        r"video_thumb\"[^>]+background-image:url\('([^']+)'\)", page)
    media = re.search(r'<video[^>]+src="([^"]+)"', page)
    kind = "video"
    if not media:
        media = re.search(r'<audio[^>]+src="([^"]+)"', page)
        kind = "audio"
    return {"title": text[:200], "description": text,
            "uploader": author, "duration": duration,
            "thumbnail": html_mod.unescape(thumb.group(1))
            if thumb else "",
            "media_url": html_mod.unescape(media.group(1))
            if media else "",
            "media_kind": kind if media else ""}


def _telegram_mirror_download(ch, mid, outdir):
    """Public RSS mirror fallback (2026-12-30, Mohamed: fingerprint
    not title, no api keys): when the official embed withholds media
    ("Media is too big", e.g. Shiekh_Muhammad_Obada/807, 35MB), the
    public TelegramRSS mirror tg.i-c-a.su serves the same public
    post's media enclosure with Range support. No credentials, no
    login: only public channels. The enclosure is accepted ONLY if
    the feed guid is exactly this post (id=700 once returned 699).
    Parallel range chunks: 35MB in ~17s vs ~70s sequential ffmpeg.
    Third-party single-operator service: embed stays primary, this
    is fallback only, and any failure returns '' so the honest
    no-audio path still applies. -> path or ''."""
    import xml.etree.ElementTree as ET
    from concurrent.futures import ThreadPoolExecutor
    feed = (f"https://tg.i-c-a.su/rss/{urllib.parse.quote(ch)}"
            f"?id={mid}&limit=1")
    try:
        req = urllib.request.Request(feed, headers=UA)
        with urllib.request.urlopen(req, timeout=25) as r:
            root = ET.fromstring(r.read(2_000_000))
    except Exception as e:
        print("telegram mirror feed failed:", type(e).__name__,
              flush=True)
        return ""
    enc = None
    for item in root.findall(".//item"):
        guid = (item.findtext("guid") or "").strip().lower()
        if guid.endswith(f"/{ch.lower()}/{mid}"):
            enc = item.find("enclosure")
            break
    if enc is None:
        print("telegram mirror: exact post not in feed", flush=True)
        return ""
    murl = enc.get("url") or ""
    mtype = (enc.get("type") or "").lower()
    try:
        want = int(enc.get("length") or 0)
    except ValueError:
        want = 0
    if not murl.startswith("https://tg.i-c-a.su/media/") or \
            not (mtype.startswith("video/") or
                 mtype.startswith("audio/")) or \
            want <= 10_000 or want > 200 * 1024 * 1024:
        print("telegram mirror: enclosure rejected", mtype, want,
              flush=True)
        return ""
    ext = os.path.splitext(urllib.parse.urlparse(murl).path)[1].lower()
    if ext not in (".mp4", ".mov", ".mkv", ".webm", ".mp3", ".m4a",
                   ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac"):
        ext = ".mp4" if mtype.startswith("video/") else ".ogg"
    path = os.path.join(outdir, "clip" + ext)
    n = 8
    chunk = (want + n - 1) // n
    parts = [f"{path}.part{i}" for i in range(n)]
    def fetch(i):
        s, e = i * chunk, min(want - 1, (i + 1) * chunk - 1)
        subprocess.run(
            ["curl", "-sS", "--retry", "3", "--retry-all-errors",
             "--max-time", "100", "-A", UA["User-Agent"],
             "-H", f"Range: bytes={s}-{e}", "-o", parts[i], murl],
            timeout=110, stderr=subprocess.DEVNULL, check=False)
        return os.path.getsize(parts[i]) if os.path.exists(parts[i]) else 0
    try:
        with ThreadPoolExecutor(max_workers=n) as ex:
            sizes = list(ex.map(fetch, range(n)))
        if sum(sizes) != want:
            print("telegram mirror incomplete", sizes, "of", want,
                  flush=True)
            return ""
        with open(path, "wb") as out:
            for p in parts:
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, out)
    except Exception as e:
        print("telegram mirror download failed:", type(e).__name__,
              flush=True)
        return ""
    finally:
        for p in parts:
            try:
                os.remove(p)
            except OSError:
                pass
    print("telegram mirror downloaded", want, "bytes", flush=True)
    return path

def _telegram_download(url, outdir):
    """-> path, '' (post fetched, no embed media: do not burn a
    doomed t.me yt-dlp attempt), or None (fetch failed: fall through
    to the normal downloaders)."""
    post = telegram_post(url)
    if not post:
        return None
    if not post.get("media_url"):
        print("telegram post has no embed media (too large?)",
              flush=True)
        m = _TG_POST_RE.search(url or "")
        if m:
            got = _telegram_mirror_download(m.group(1), m.group(2),
                                            outdir)
            if got:
                return got
        return ""
    ext = ".mp4" if post.get("media_kind") == "video" else ".ogg"
    path = os.path.join(outdir, "clip" + ext)
    # telesco streams truncate silently through this network via
    # urllib (3090: 4.0MB of 9.4MB, moov missing); curl with resume
    # completes it. Verify against a HEAD Content-Length when known.
    want = None
    try:
        req = urllib.request.Request(post["media_url"], headers=UA,
                                     method="HEAD")
        with urllib.request.urlopen(req, timeout=20) as r:
            cl = r.headers.get("Content-Length")
            want = int(cl) if cl else None
    except Exception:
        pass
    try:
        subprocess.run(
            ["curl", "-sS", "--retry", "6", "--retry-all-errors",
             "-C", "-", "--max-time", "100", "-A", UA["User-Agent"],
             "-o", path, post["media_url"]],
            timeout=115, stderr=subprocess.DEVNULL, check=False)
    except Exception as e:
        print("telegram curl failed:", type(e).__name__, flush=True)
    total = os.path.getsize(path) if os.path.exists(path) else 0
    if total > 10_000 and (want is None or total >= want):
        return path
    print("telegram media incomplete", total, "of", want, flush=True)
    m = _TG_POST_RE.search(url or "")
    if m:
        got = _telegram_mirror_download(m.group(1), m.group(2), outdir)
        if got:
            return got
    return ""


def collect_metadata(url):
    from concurrent.futures import ThreadPoolExecutor
    jobs = {}
    ex = ThreadPoolExecutor(max_workers=4)
    if "facebook.com" in url or "fb.watch" in url:
        jobs["fb"] = ex.submit(facebook_metadata, url)
    jobs["oe"] = ex.submit(oembed_text, url)
    jobs["yt"] = ex.submit(ytdlp_metadata, url)
    if "instagram.com" in url or "tiktok.com" in url:
        jobs["og"] = ex.submit(og_text, url)
    if _TG_POST_RE.search(url):
        jobs["tg"] = ex.submit(telegram_post, url)
    res = {}
    _meta_deadline = time.time() + 35
    for k, f in jobs.items():
        try:
            res[k] = f.result(timeout=max(1, _meta_deadline - time.time()))
        except Exception:
            res[k] = {}
    ex.shutdown(wait=False)
    yt = res.get("yt") or {}
    parts = [yt, res.get("fb") or {}, res.get("oe") or {},
             res.get("og") or {}, res.get("tg") or {}]
    merged = {"title": "", "description": "", "uploader": "", "thumbnail": "",
              "comments": "", "duration": yt.get("duration") or (res.get("tg") or {}).get("duration"),
              "tags": yt.get("tags") or [],
              "caption_lang": yt.get("caption_lang") or "",
              "caption_segments": yt.get("caption_segments") or [],
              "clip_captions": yt.get("clip_captions") or ""}
    for key in ("title", "description", "uploader", "thumbnail", "comments"):
        best = ""
        for p in parts:
            v = (p.get(key) or "").strip()
            if len(v) > len(best):
                best = v
        merged[key] = best
    if not merged["title"] and merged["description"]:
        merged["title"] = merged["description"].split("\n")[0][:200]
    merged["linked_ids"] = [
        x for x in re.findall(
            r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))([\w-]{11})",
            merged["description"] + " " + merged["comments"])]
    merged["text"] = " ".join(x for x in (
        merged["title"], merged["description"], merged["uploader"],
        " ".join(merged["tags"])) if x)
    return merged


# ---------------- audio/video download ----------------

def download_audio(url, outdir):
    """Download first ~3.4 minutes (size-capped; shorts run to ~3min). Prefer a format with
    video when cheap (frame OCR), else audio. Returns path or ''."""
    os.makedirs(outdir, exist_ok=True)
    if _TG_POST_RE.search(url):
        _tg = _telegram_download(url, outdir)
        if _tg is not None:
            return _tg
    if re.search(r"\.(mp3|m4a|ogg|opus|wav|mp4)(\?|$)", url, re.I):
        path = os.path.join(outdir, "clip" + os.path.splitext(
            urllib.parse.urlparse(url).path)[1])
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r, \
                    open(path, "wb") as f:
                f.write(r.read(40_000_000))
            return path
        except Exception as e:
            print("direct download failed:", type(e).__name__, flush=True)
            return ""
    attempts = [(True, "tv_embedded"), (True, None),
                (False, "tv_embedded"), (False, "android_vr"),
                (False, "android"), (False, "ios"), (False, "mweb"),
                (True, "android_vr"), (True, "mweb")] \
        if ("youtube" in url or "youtu.be" in url) \
        else ([(True, None)] if "t.me/" in url
              else [(True, None), (False, None)])
    # t.me post links: yt-dlp usually cannot fetch them and each
    # attempt burned ~90s live (208.9s job 2026-12-30); one attempt
    # only, then external/prove path decides sooner
    for ranged, client in attempts:
        try:
            import yt_dlp
            opts = {"quiet": True, "no_warnings": True, "socket_timeout": 20,
                    "retries": 2, "fragment_retries": 2,
                    "format": "b[height<=480]/ba[abr<=70]/ba/b",
                    "http_chunk_size": 1048576,
                    "max_filesize": 60_000_000,
                    "outtmpl": os.path.join(outdir, "clip.%(ext)s"),
                    "force_keyframes_at_cuts": False,
                    "noplaylist": True}
            if ranged:
                opts["download_ranges"] = yt_dlp.utils.download_range_func(
                    None, [(0, 205)])
            if client:
                opts["extractor_args"] = {"youtube": {"player_client": [client]}}
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([url])
        except Exception as e:
            print("yt-dlp download failed ranged=", ranged, ":",
                  type(e).__name__, str(e)[:160], flush=True)
        for name in sorted(os.listdir(outdir)):
            p = os.path.join(outdir, name)
            if os.path.getsize(p) > 10_000:
                return p
            try:
                os.remove(p)
            except Exception:
                pass
    return ""


def transcribe(path, timeout=240):
    script = os.path.join(BASE, "transcribe.py")
    try:
        out = subprocess.check_output([WHISPER_PY, script, path],
                                      timeout=timeout,
                                      stderr=subprocess.DEVNULL)
        return out.decode("utf-8", "ignore").strip()
    except Exception as e:
        print("transcribe failed:", type(e).__name__, flush=True)
        return ""


# ---------------- external search (verified only) ----------------

# No verified Ebada Telegram channel known; t.me covered by web search.
TG_CHANNELS = []
# Official channel @mohoobada (UCIjFCjIAimrtdHLQsPCI6Dg) plus the
# secondary «تلاوات الشيخ محمد عبادة» channel that carries part of
# the catalog. Bare «عبادة» is not a trusted uploader string.
TRUSTED_UPLOADERS = ("mohoobada", "محمد عبادة", "محمد عباده",
                     "mohamed obada", "muhammad obada",
                     "تلاوات الشيخ محمد عبادة")


def _match_score(query, title, body=""):
    """Exact phrase in title >> phrase in body >> content-word overlap.
    Returns (score, exact)."""
    q_norm = norm(textnorm.title_core(query))
    t_norm = norm(title)
    b_norm = norm(body)
    if len(q_norm) >= 8 and q_norm in t_norm:
        return 100, True
    if len(q_norm) >= 8 and q_norm in b_norm:
        return 80, True
    q_stems = {textnorm.stem(w) for w in textnorm.content_words(query)}
    if not q_stems:
        return 0, False
    t_stems = {textnorm.stem(w) for w in textnorm.content_words(title)}
    b_stems = {textnorm.stem(w) for w in textnorm.content_words(body)}
    in_title = len(q_stems & t_stems)
    in_body = len(q_stems & (t_stems | b_stems))
    score = (in_title / len(q_stems)) * 55 + (in_body / len(q_stems)) * 25
    return score, False


def _verified(query, title, body="", uploader=""):
    """محمد عبادة verified in fetched title/body/uploader (or trusted
    @mohoobada uploader) AND query actually matches."""
    sheikh = textnorm.mentions_sheikh(f"{title} {body} {uploader}") or \
        any(norm(u) in norm(uploader) for u in TRUSTED_UPLOADERS)
    if not sheikh:
        return None
    score, exact = _match_score(query, title, body)
    q_len = len(set(textnorm.content_words(query)))
    if exact or score >= 45 or (q_len <= 2 and score >= 35):
        return {"score": score, "exact": exact}
    return None


def telegram_search(query):
    found = []
    for ch in TG_CHANNELS:
        try:
            url = f"https://t.me/s/{ch}?q=" + urllib.parse.quote(query)
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                page = r.read(800_000).decode("utf-8", "ignore")
            for block in re.split(r'tgme_widget_message_wrap', page)[1:]:
                link = re.search(rf'href="(https://t\.me/{ch}/\d+)"', block)
                text_m = re.search(
                    r'tgme_widget_message_text[^>]*>(.*?)</div>', block, re.S)
                if not link or not text_m:
                    continue
                text = html_mod.unescape(
                    re.sub(r"<[^>]+>", " ", text_m.group(1)))
                text = re.sub(r"\s+", " ", text).strip()
                v = _verified(query, text, uploader=ch)
                if v:
                    found.append({"title": text[:160], "url": link.group(1),
                                  "source": "تيليجرام", "duration": 0,
                                  **v})
        except Exception as e:
            print("telegram search failed", ch, type(e).__name__, flush=True)
    return found[:3]


def _ddg(query):
    for host in ("html.duckduckgo.com/html/", "lite.duckduckgo.com/lite/"):
        try:
            url = f"https://{host}?q=" + urllib.parse.quote(query)
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                page = r.read(500_000).decode("utf-8", "ignore")
            results = []
            for href, title in re.findall(
                    r'class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                    page):
                title = html_mod.unescape(
                    re.sub(r"<[^>]+>", "", title)).strip()
                m = re.search(r"uddg=([^&]+)", href)
                link = urllib.parse.unquote(m.group(1)) if m else href
                results.append((title, link))
            if results:
                return results
        except Exception as e:
            print("ddg failed:", host, type(e).__name__, flush=True)
    return []


def _source_of(host):
    for needle, name in (("facebook", "فيسبوك"), ("instagram", "إنستجرام"),
                         ("tiktok", "تيك توك"), ("youtu", "يوتيوب"),
                         ("soundcloud", "ساوند كلاود"), ("t.me", "تيليجرام")):
        if needle in host:
            return name
    return "موقع"


def _brave(query):
    """Brave web search (DDG currently bot-challenges this IP).
    Rate-limits fast: callers must keep queries few."""
    try:
        url = "https://search.brave.com/search?q=" + \
            urllib.parse.quote(query)
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=15) as r:
            page = r.read(900_000).decode("utf-8", "ignore")
    except Exception as e:
        print("brave failed:", type(e).__name__, flush=True)
        return []
    out = []
    for link, inner in re.findall(
            r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        title = html_mod.unescape(re.sub(r"<[^>]+>", " ", inner))
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) >= 8:
            out.append((title, html_mod.unescape(link)))
    return out


def ddg_search(query):
    """All-platform web search; every candidate is then fetched and
    verified (snippet alone never suffices)."""
    candidates = []
    queries = [f'"{query}" محمد عبادة',
               f"محمد عبادة {query} site:facebook.com",
               f"محمد عبادة {query} site:instagram.com",
               f"محمد عبادة {query} site:tiktok.com",
               f"محمد عبادة {query} site:soundcloud.com",
               f"محمد عبادة {query} site:t.me",
               f'"{query}"']
    seen = set()
    web_results = []
    for q in queries[:2]:
        web_results += _ddg(q)
    if not web_results:
        import time as _t
        for q in (f'"{query}" محمد عبادة',
                  f'"{query}" site:facebook.com',
                  f"محمد عبادة {query} "
                  f"(site:instagram.com OR site:tiktok.com OR "
                  f"site:soundcloud.com OR site:t.me)"):
            web_results += _brave(q)
            _t.sleep(2)
    for title, link in web_results:
        host = urllib.parse.urlparse(link).netloc
        if not any(d in host for d in
                   ("facebook.com", "youtube.com", "instagram.com",
                    "tiktok.com", "youtu.be", "soundcloud.com", "t.me")):
            continue
        key = re.sub(r"[?&].*$", "", link)
        if key in seen:
            continue
        seen.add(key)
        candidates.append((title, link, host))
        if len(candidates) >= 14:
            break
    found = []
    for title, link, host in candidates[:14]:
        # verify against the fetched page, not the snippet
        meta = {}
        try:
            meta = oembed_text(link) or {}
            if not meta.get("title"):
                meta = {**og_text(link), **{k: v for k, v in meta.items() if v}}
        except Exception:
            pass
        v = _verified(query, meta.get("title") or title,
                      meta.get("description") or "",
                      meta.get("uploader") or "")
        if v:
            found.append({"title": meta.get("title") or title, "url": link,
                          "source": _source_of(host), "duration": 0, **v})
    return found


def yt_sc_search(query):
    found = []
    try:
        import yt_dlp
    except Exception:
        return found
    searches = [(f'ytsearch8:"{query}" محمد عبادة', "يوتيوب"),
                (f"ytsearch8:محمد عبادة {query}", "يوتيوب"),
                (f"scsearch6:محمد عبادة {query}", "ساوند كلاود")]
    for prefix_q, source in searches:
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                   "extract_flat": True,
                                   "socket_timeout": 15}) as y:
                d = y.extract_info(prefix_q, download=False)
            for e in d.get("entries") or []:
                title = e.get("title") or ""
                url = e.get("webpage_url") or e.get("url") or ""
                if not url.startswith("http"):
                    continue
                uploader = e.get("channel") or e.get("uploader") or ""
                v = _verified(query, title, e.get("description") or "",
                              uploader)
                if v:
                    found.append({"title": title, "url": url,
                                  "source": source,
                                  "duration": int(e.get("duration") or 0),
                                  "uploader": uploader, **v})
        except Exception as e:
            print("yt/sc search failed:", type(e).__name__, flush=True)
    return found


def external_search(query):
    """Exact-title phrase first, then overlap; full recitations ranked
    above clips of the same match quality. Verified محمد عبادة only."""
    query = (query or "").strip()
    if len(textnorm.content_words(query)) < 1:
        return []
    from concurrent.futures import ThreadPoolExecutor
    found = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(yt_sc_search, query),
                ex.submit(telegram_search, query),
                ex.submit(ddg_search, query)]
        for f in futs:
            try:
                found += f.result(timeout=100)
            except Exception:
                pass
    # mark catalog recitations so the bot answers from the catalog
    try:
        catalog_ids = {c["id"] for c in json.load(open(
            os.path.join(BASE, "catalog.json"), encoding="utf-8"))}
    except Exception:
        catalog_ids = set()
    seen, out = set(), []
    for f in found:
        key = re.sub(r"[?&].*$", "", f["url"])
        if key in seen:
            continue
        seen.add(key)
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", f["url"])
        f["catalog_id"] = m.group(1) if m and m.group(1) in catalog_ids \
            else None
        # recitation lengths: catalog median ~588s, so full-length
        # bonus starts at 600s (lesson-era 900s would miss most)
        f["rank"] = f["score"] + (12 if f["duration"] >= 600 else
                                  6 if f["duration"] >= 300 else 0) \
            + (8 if any(norm(u) in norm(f.get("uploader") or "")
                        for u in TRUSTED_UPLOADERS) else 0)
        # YouTube version preferred for proof (timed captions);
        # SoundCloud duplicates of same recording must not crowd it out
        f["rank"] += 4 if f.get("source") == "يوتيوب" else 0
        out.append(f)
    out.sort(key=lambda x: -x["rank"])
    deduped, seen_rec = [], set()
    for f in out:
        rec = (norm(textnorm.title_core(f["title"])),
               int(f.get("duration") or 0) // 60)
        if rec[1] and rec in seen_rec:
            continue
        seen_rec.add(rec)
        deduped.append(f)
    return deduped[:6]


def download_full_audio(url, outdir):
    """Download a FULL recitation's audio (low bitrate) for on-demand
    fingerprint alignment when a candidate recitation has no cached
    features yet. The bot caches the computed features afterwards,
    so this cost is paid once per recitation."""
    os.makedirs(outdir, exist_ok=True)
    for client in ("tv_embedded", "android_vr", None, "tv", "mweb"):
        try:
            import yt_dlp
            opts = {"quiet": True, "no_warnings": True,
                    "socket_timeout": 25, "retries": 2,
                    "fragment_retries": 2,
                    "format": "ba[abr<=70]/ba/b[height<=480]/b",
                    "http_chunk_size": 1048576,
                    "max_filesize": 160_000_000,
                    "outtmpl": os.path.join(outdir, "full.%(ext)s"),
                    "noplaylist": True}
            if client:
                opts["extractor_args"] = {
                    "youtube": {"player_client": [client]}}
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([url])
        except Exception as e:
            print("full download failed", client, type(e).__name__,
                  str(e)[:120], flush=True)
        for name in sorted(os.listdir(outdir)):
            p = os.path.join(outdir, name)
            if os.path.getsize(p) > 100_000:
                return p
            try:
                os.remove(p)
            except Exception:
                pass
    return ""



def faqieh_candidates(phrases, catalog_ids):
    """Faqieh public API transcript search (added 2026-12-27, Instinct
    proposal, verified on 5 previously-unresolved clips): a distinctive
    spoken phrase searched inside recitation transcripts returns the recitation
    + segment start time. Candidate only — the bot still proves identity
    by word-by-word transcript match / fingerprint before asserting,
    and the minute is measured, never taken from the hint alone."""
    # DISABLED for recitations (2026-12-29): faqieh indexes recitation
    # transcripts; a Qur'an phrase matches every reciter's recitation,
    # so its candidates would mislead more than help. Re-enable only
    # after verifying it returns Ebada recitations specifically.
    return {}
    found = {}
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    def get(url):
        out = subprocess.check_output(
            ["curl", "-s", "-m", "20", "-A", "Mozilla/5.0",
             "-H", "Accept: application/json", url], timeout=25)
        return json.loads(out.decode("utf-8", "ignore"))
    for phrase in phrases[:4]:
        phrase = (phrase or "").strip()
        if len(textnorm.content_words(phrase)) < 3:
            continue
        try:
            d = get("https://faqieh.com/api/v1/search?" +
                    urllib.parse.urlencode(
                        {"q": phrase, "types": "transcripts"}))
            results = (d.get("data", {}).get("transcripts", {})
                       .get("results") or [])[:6]
        except Exception as e:
            print("faqieh search failed:", type(e).__name__, flush=True)
            continue
        for r in results:
            title = r.get("medium_title") or ""
            if not textnorm.mentions_sheikh(title):
                continue
            mid = r.get("medium_id")
            if not mid:
                continue
            try:
                m = (get(f"https://faqieh.com/api/v1/media/{mid}")
                     .get("data") or {})
            except Exception:
                continue
            url = m.get("source_url") or ""
            vid = m.get("platform_id") or ""
            duration = int(m.get("duration") or 0)
            if not url.startswith("http") or duration < 600:
                continue
            cur = found.setdefault(vid or url, {
                "id": vid, "title": m.get("title") or title, "url": url,
                "source": "فقيه", "duration": duration, "uploader": "",
                "catalog_id": vid if vid in catalog_ids else None,
                "hint_offset": float(r.get("start_time") or 0),
                "hits": 0})
            cur["hits"] += 2
    return found


def phrase_candidates(phrases):
    """YouTube candidates for spoken phrases from a clip.

    Exact quoted phrases return nothing (YouTube search does not
    index caption text that way), so queries are unquoted distinctive
    words + محمد عبادة. A candidate is only a CANDIDATE here: محمد عبادة
    must be verified in its fetched title/uploader, and the bot must
    still prove it by caption phrase matching or audio fingerprint
    alignment before asserting it. Catalog recitations and full-length
    videos rank first."""
    try:
        catalog_ids = {c["id"] for c in json.load(open(
            os.path.join(BASE, "catalog.json"), encoding="utf-8"))}
    except Exception:
        catalog_ids = set()
    found = faqieh_candidates(phrases, catalog_ids)
    try:
        import yt_dlp
    except Exception:
        return []
    for pi, phrase in enumerate(phrases[:4]):
        phrase = (phrase or "").strip()
        if len(textnorm.content_words(phrase)) < 2:
            continue
        # SoundCloud candidates too (Mohamed: listen to SC candidates
        # and prove them, don't title-search only) — first phrases
        searches = [(f"ytsearch8:{phrase} محمد عبادة", "يوتيوب")]
        if pi < 2:
            searches.append((f"scsearch6:{phrase} محمد عبادة",
                             "ساوند كلاود"))
        for search_q, source in searches:
         try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                   "extract_flat": True,
                                   "socket_timeout": 15}) as y:
                d = y.extract_info(search_q, download=False)
         except Exception as e:
            print("phrase search failed:", type(e).__name__, flush=True)
            continue
         for e in d.get("entries") or []:
            title = e.get("title") or ""
            url = e.get("webpage_url") or e.get("url") or ""
            if not url.startswith("http"):
                continue
            uploader = e.get("channel") or e.get("uploader") or ""
            if not (textnorm.mentions_sheikh(f"{title} {uploader}")
                    or any(norm(u) in norm(uploader)
                           for u in TRUSTED_UPLOADERS)):
                continue
            duration = int(e.get("duration") or 0)
            m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", url)
            vid = m.group(1) if m else (e.get("id") or "")
            if duration and duration < 180 and vid not in catalog_ids:
                continue  # another short clip, not a full recitation
                # (catalog canonical items start at 186s; 180s floor)
            cur = found.setdefault(vid or url, {
                "id": vid, "title": title, "url": url,
                "source": source, "duration": duration,
                "uploader": uploader,
                "catalog_id": vid if vid in catalog_ids else None,
                "hits": 0})
            cur["hits"] += 1
    out = list(found.values())
    out.sort(key=lambda f: (-(1 if f["catalog_id"] else 0),
                            -(1 if f.get("source") == "فقيه" else 0),
                            -(1 if f["duration"] >= 600 else 0),
                            -f["hits"], -f["duration"]))
    return out[:10]


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "metadata":
        print(json.dumps(collect_metadata(sys.argv[2]), ensure_ascii=False))
    elif mode == "download":
        print(json.dumps({"path": download_audio(sys.argv[2], sys.argv[3])}))
    elif mode == "search":
        print(json.dumps(external_search(sys.argv[2]), ensure_ascii=False))
    elif mode == "phrase_search":
        print(json.dumps(phrase_candidates(json.loads(sys.argv[2])),
                         ensure_ascii=False))
    elif mode == "captions":
        meta = ytdlp_metadata(sys.argv[2], comments=False)
        print(json.dumps({
            "title": meta.get("title") or "",
            "duration": meta.get("duration"),
            "uploader": meta.get("uploader") or "",
            "description": meta.get("description") or "",
            "caption_lang": meta.get("caption_lang") or "",
            "segments": meta.get("caption_segments") or [],
        }, ensure_ascii=False))
    elif mode == "download_full":
        print(json.dumps({"path": download_full_audio(sys.argv[2],
                                                      sys.argv[3])}))
    elif mode == "candidate_transcript":
        # bot.py _transcript_word_proof calls this stage; it was
        # missing in maqrami, so transcript proof silently never
        # ran (stage failed IndexError, 2026-12-28 retest)
        import tempfile
        url, offset, dur = sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
        text = ""
        tmp = tempfile.mkdtemp(prefix="cand-tr-", dir=os.path.join(BASE, "tmp"))
        try:
            import yt_dlp
            opts = {"quiet": True, "no_warnings": True,
                    "socket_timeout": 20, "format": "ba/b",
                    "outtmpl": os.path.join(tmp, "win.%(ext)s"),
                    "download_ranges": yt_dlp.utils.download_range_func(
                        None, [(max(0, offset - 5), offset + dur)]),
                    "force_keyframes_at_cuts": True, "noplaylist": True}
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([url])
            for name in sorted(os.listdir(tmp)):
                fp_ = os.path.join(tmp, name)
                if os.path.getsize(fp_) > 20000:
                    text = transcribe(fp_, timeout=180)
                    break
        except Exception as e:
            print("candidate_transcript failed:", type(e).__name__,
                  flush=True)
        finally:
            for name in os.listdir(tmp):
                try: os.remove(os.path.join(tmp, name))
                except Exception: pass
            try: os.rmdir(tmp)
            except Exception: pass
        print(json.dumps({"text": text}, ensure_ascii=False))
    elif mode == "transcribe":
        print(json.dumps({"text": transcribe(sys.argv[2])},
                         ensure_ascii=False))
