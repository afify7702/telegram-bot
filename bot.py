#!/usr/bin/env python3
"""بوت عبادة القلب: أي مقطع قصير -> التلاوة الكاملة للشيخ محمد عبادة.

Identification is evidence-scored and conservative (evidence.py):
catalog/description links, exact title phrase, clip captions and
whisper transcript phrase-matched against catalog caption index
(catalog-index.sqlite3, with mm:ss offset), audio fingerprint vs
recitation features, comments, thumbnail/frame OCR, description/tags
keyword index, then verified external exact-title search on all
platforms (محمد عبادة must be verified in fetched title/body/uploader).

Rule: identify alone whenever evidence allows. Choices only when
truly uncertain: max 3 (Mohamed 2026-12-29), top labeled «أنا برجح إنه يكون ده», each with
distinguishing info. Timestamp rule (all bots): an identified clip
ALWAYS carries its minute timestamp mm:ss inside the full recitation as
accuracy proof (+ &t= link); if the offset truly cannot be located
after fingerprint/phrase search, say so honestly instead of inventing
one — never assert a timestamp that was not measured. Reliability: result cache (all messages),
coalescing, rate limits, fair queue, sequential deduped progress
stages, per-stage timeouts, systemd watchdog.
"""
import json, os, re, signal, socket, subprocess, sys, tempfile, threading, time
import urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "vendor")); sys.path.insert(0, BASE)

from pathlib import Path


def ensure_features():
    """Fetch the precomputed features/*.npy bundle on a fresh start.

    features/ is far too big for the repo, so a new container would
    otherwise come up with an empty fingerprint index ("features 0 of
    423"). Downloads the split 7z parts from the release, joins them,
    extracts into BASE, and does nothing when the .npy files are
    already on disk. Never fatal: a failed download only means the
    fingerprint stage has no features.
    """
    features_dir = Path(BASE) / "features"
    if features_dir.exists() and any(features_dir.rglob("*.npy")):
        return
    try:
        print("downloading features...", flush=True)
        base = "https://github.com/afify7702/telegram-bot/releases/download/v1/"
        parts = []
        for name in ["features.7z.001", "features.7z.002", "features.7z.003"]:
            data = urllib.request.urlopen(base + name, timeout=180).read()
            parts.append(data)
            print("downloaded", name, len(data), flush=True)
        archive_path = Path(BASE) / "features.7z"
        archive_path.write_bytes(b"".join(parts))
        import py7zr
        with py7zr.SevenZipFile(str(archive_path), "r") as archive:
            archive.extractall(BASE)
        print("features extracted", flush=True)
    except Exception as e:
        print("features download failed:", e, flush=True)


ensure_features()
# Telegram credential: set TG_BOT_TOKEN env var with YOUR bot token.
# Never share/commit the token. Optional TG_BOT_API_BASE for a local Bot API server.
def _tg_url(method):
    _base = (os.environ.get("TG_BOT_API_BASE") or "https://api.telegram.org").rstrip("/")
    _tok = os.environ.get("TG_BOT_TOKEN") or ""
    if not _tok and os.path.exists(os.path.join(BASE, ".token")):
        _tok = open(os.path.join(BASE, ".token"), encoding="utf-8").read().strip()
    if not _tok:
        raise RuntimeError("Set TG_BOT_TOKEN environment variable (your own bot token)")
    return f"{_base}/bot{_tok}/{method}"


SHEIKH_NAME = "الشيخ محمد عبادة"
BOT_NAME = "عبادة القلب"
CHANNEL = "https://www.youtube.com/@mohoobada"
CHANNEL_ID = "UCIjFCjIAimrtdHLQsPCI6Dg"
# Recitation length floor: canonical catalog items start at 186s
# (complete surahs from 241s, median ~588s); anything external
# shorter than 180s is another short clip, not التلاوة الكاملة.
FULL_MIN = 180
STATE = os.path.join(BASE, "state.json")
HEALTH = os.path.join(BASE, "health.txt")
ACK_TEXT = "جاري الرد... 🔍"
import catalog_index
import evidence
import ocr
import scalekit
try:
    import usage_counter
except Exception:
    usage_counter = None
import textnorm
from textnorm import norm

_CAPTURE = threading.local()
CATALOG = json.load(open(os.path.join(BASE, "catalog.json"), encoding="utf-8"))
BY_ID = {i["id"]: i for i in CATALOG}
# Juz Amma + full-mushaf compilations (Afifi 2026-12-30): already in
# catalog with fingerprints and inside every whole-catalog scan, so a
# clip found in no standalone recitation can still land here with its
# minute inside the compilation. Their captions are Qur'an text only
# (identical across reciters, never identity proof) and indexing a
# 6-12h mushaf on demand burned ~15s of the weak-clip path live.
COMPILATION_IDS = {"Fg1IYYGMt5k", "kfp8Itx_yXg", "N4AyZny-YC0",
                   "uuKBX-35YWs", "TK_oV16CGYA"}
FEATURES_DIR = os.path.join(BASE, "features")
FEATURE_IDS = set()
FEATURES_READY = threading.Event()


def _load_features():
    try:
        os.makedirs(FEATURES_DIR, exist_ok=True)
        FEATURE_IDS.clear()
        FEATURE_IDS.update(n[:-4] for n in os.listdir(FEATURES_DIR)
                           if n.endswith(".npy"))
        print("features", len(FEATURE_IDS & set(BY_ID)), "of", len(CATALOG),
              "index", catalog_index.stats(), flush=True)
    except Exception as e:
        print("features load failed:", e, flush=True)
    FEATURES_READY.set()


threading.Thread(target=_load_features, daemon=True).start()


def _feat(item_id):
    import numpy as np
    p = os.path.join(FEATURES_DIR, item_id + ".npy")
    if not os.path.exists(p):
        return None
    try:
        return np.load(p, mmap_mode="r")
    except Exception:
        return None


# ---------------- Telegram API ----------------

def api(method, timeout=20, **params):
    if _WORKER_MODE:
        # capped worker: never touch the network. Progress edits are
        # recorded for the parent to replay; finals never reach here
        # (send() captures them in the worker).
        _WORKER_MID[0] -= 1
        placeholder = _WORKER_MID[0]
        rec = {"method": method,
               "params": {k: v for k, v in params.items()
                          if v is not None}}
        if method == "sendMessage":
            rec["params"]["_placeholder"] = placeholder
        try:
            with open(_WORKER_PROGRESS, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return {"ok": True, "result": {"message_id": placeholder}}
    data = urllib.parse.urlencode(
        {k: (json.dumps(v, ensure_ascii=False)
             if isinstance(v, (dict, list)) else v)
         for k, v in params.items() if v is not None}).encode()
    req = urllib.request.Request(_tg_url(method), data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            desc = json.load(e).get("description", "")
        except Exception:
            desc = ""
        raise RuntimeError(f"telegram {e.code}: {desc}") from None


def _kb(buttons):
    if not buttons:
        return None
    rows = []
    for b in buttons:
        if len(b) == 3 and b[0] == "cb":
            rows.append([{"text": b[1], "callback_data": b[2]}])
        else:
            rows.append([{"text": b[0], "url": b[1]}])
    return {"inline_keyboard": rows}


GEN = {}

# One progress message per job, edited in place (Mohamed: don't spam
# many progress messages); deleted when the final answer is sent
# separately. Stack per chat for concurrent jobs.
PROGRESS = {}
_PROGRESS_LOCK = threading.Lock()


# ---- progress heartbeat (2026-12-28): the ONE progress message is
# edited in place at least every ~25s during long stages and queue
# waits, with the honest current stage + elapsed time, so the user
# never sits in silence (benchmark-round3: silent gaps to 250.9s
# because the old heartbeat ticked 45s/minute-text and direct
# handle_link calls had none at all). A _ProgressJob is shared by
# the job thread, the submit heartbeat and (recitation bots) the
# capped-worker progress replay; last_edit + lock dedupe tickers so
# exactly one edit lands per interval, on the SAME message_id, and
# none lands after the final answer starts (finished is claimed
# under the same lock the heartbeat edits under).
HEARTBEAT_INTERVAL = 25
_PROGRESS_JOBS = {}   # (chat_id, mid) -> _ProgressJob


class _ProgressJob:
    __slots__ = ("chat_id", "mid", "started", "stage", "last_edit",
                 "lock", "finished", "hb_started")

    def __init__(self, chat_id, mid, started):
        self.chat_id = chat_id
        self.mid = mid
        self.started = started
        self.stage = ACK_TEXT
        self.last_edit = started
        self.lock = threading.Lock()
        self.finished = False
        self.hb_started = False


def _progress_job_register(job):
    if job is not None and job.mid:
        with _PROGRESS_LOCK:
            _PROGRESS_JOBS[(job.chat_id, job.mid)] = job


def _progress_job_for(chat_id, mid):
    if not mid:
        return None
    with _PROGRESS_LOCK:
        return _PROGRESS_JOBS.get((chat_id, mid))


def _progress_resolve(chat_id, mid, job=None):
    if job is not None and job.chat_id == chat_id and \
            (mid is None or job.mid in (None, mid)):
        return job
    job = _progress_job_for(chat_id, mid)
    if job is not None:
        return job
    job = getattr(_CAPTURE, "progress_job", None)
    if job is not None and job.chat_id == chat_id and \
            (mid is None or job.mid in (None, mid)):
        return job
    return None


def _progress_note(chat_id, mid, text, job=None):
    """A real stage edit landed on mid: remember the honest stage
    text + time so the heartbeat reuses it instead of overwriting
    it with a generic line."""
    job = _progress_resolve(chat_id, mid, job)
    if job is None:
        return
    with job.lock:
        if job.finished:
            return
        job.mid = mid
        job.stage = text
        job.last_edit = time.time()
    _progress_job_register(job)


def _progress_finish_job(job):
    """Claim the ending exactly once -> True if this call did it.
    Waits out any in-flight heartbeat edit (<=5s api timeout) so no
    progress edit can land after the final answer starts."""
    if job is None:
        return False
    with job.lock:
        if job.finished:
            return False
        job.finished = True
    with _PROGRESS_LOCK:
        _PROGRESS_JOBS.pop((job.chat_id, job.mid), None)
    return True


def _progress_finish(chat_id, mid=None, job=None):
    return _progress_finish_job(_progress_resolve(chat_id, mid, job))


def _heartbeat_loop(job):
    while True:
        time.sleep(2)
        now = time.time()
        with job.lock:
            if job.finished:
                return
            if now - job.started > DEADLINE + 30:
                return  # the cap/apology path owns the ending by then
            if not job.mid or now - job.last_edit < HEARTBEAT_INTERVAL:
                continue
            text = ACK_TEXT
            job.last_edit = now
            try:
                api("editMessageText", timeout=5, chat_id=job.chat_id,
                    message_id=job.mid, text=text,
                    disable_web_page_preview=True)
            except Exception:
                pass  # not-modified/transient; next tick retries


def _progress_heartbeat_start(job):
    if job is None:
        return None
    with job.lock:
        if job.hb_started or job.finished:
            return job
        job.hb_started = True
    threading.Thread(target=_heartbeat_loop, args=(job,),
                     daemon=True).start()
    return job


def _ensure_progress_job(chat_id, mid=None, started=None):
    """This thread's progress job, creating + starting its heartbeat
    when absent/finished. Direct handle_link calls bypass submit()
    (exactly where the 250.9s silent gap was measured), so every
    entry point ensures one; an existing live job is reused as-is
    with its original start (cap counts queue + restart age)."""
    job = getattr(_CAPTURE, "progress_job", None)
    if job is not None and job.chat_id == chat_id and not job.finished:
        if mid and not job.mid:
            job.mid = mid
            _progress_job_register(job)
        return _progress_heartbeat_start(job)
    if mid is None:
        mid = getattr(_CAPTURE, "progress_mid", None)
        if job is not None and mid is not None and mid == job.mid:
            mid = None  # previous job's deleted progress, never reuse
            _CAPTURE.progress_mid = None
    job = _ProgressJob(chat_id, mid,
                       started if started is not None else time.time())
    _CAPTURE.progress_job = job
    _progress_job_register(job)
    return _progress_heartbeat_start(job)


def _progress_push(chat_id, mid):
    if mid:
        with _PROGRESS_LOCK:
            PROGRESS.setdefault(chat_id, []).append(mid)
        job = getattr(_CAPTURE, "progress_job", None)
        if job is not None and job.chat_id == chat_id and \
                job.mid in (None, mid) and not job.finished:
            job.mid = mid
            _progress_job_register(job)


def _progress_edit(chat_id, text, mid=None):
    if mid is None:
        mid = getattr(_CAPTURE, "progress_mid", None)
    if not mid:
        with _PROGRESS_LOCK:
            stack = PROGRESS.get(chat_id) or []
            mid = stack[-1] if stack else None
    if not mid:
        return None
    job = _progress_resolve(chat_id, mid)
    if job is not None:
        with job.lock:
            if job.finished:
                return mid  # final already started; never edit after it
            try:
                api("editMessageText", timeout=5, chat_id=chat_id,
                    message_id=mid, text=text,
                    disable_web_page_preview=True)
            except Exception:
                pass  # not-modified / transient: keep the one message
            job.mid = mid
            job.stage = text
            job.last_edit = time.time()
        _progress_job_register(job)
        return mid
    try:
        api("editMessageText", timeout=5, chat_id=chat_id,
            message_id=mid, text=text, disable_web_page_preview=True)
    except Exception:
        pass
    _progress_note(chat_id, mid, text)
    return mid


def _progress_clear(chat_id, mid=None):
    """Delete the progress message before the final answer.
    -> True if this call claimed the ending (or legacy no-job
    clear), False if the ending was already claimed, so a second
    payload/deadline watcher never deletes or apologises twice."""
    if mid is None:
        mid = getattr(_CAPTURE, "progress_mid", None)
        _CAPTURE.progress_mid = None
    job = _progress_resolve(chat_id, mid)
    if job is not None:
        if not _progress_finish_job(job):
            return False
        mid = mid or job.mid
    if mid:
        with _PROGRESS_LOCK:
            stack = PROGRESS.get(chat_id) or []
            if mid in stack:
                stack.remove(mid)
    elif job is None:
        with _PROGRESS_LOCK:
            stack = PROGRESS.get(chat_id) or []
            mid = stack.pop() if stack else None
    if mid:
        try:
            api("deleteMessage", timeout=5, chat_id=chat_id,
                message_id=mid)
        except Exception:
            pass
    return True


def _progress_detach(chat_id, mid=None):
    """Terminal progress text stays visible (queue-full / try-again):
    stop the heartbeat and forget the message without deleting it,
    so no later job edits it."""
    if mid is None:
        mid = getattr(_CAPTURE, "progress_mid", None)
    _progress_finish(chat_id, mid)
    if mid:
        with _PROGRESS_LOCK:
            stack = PROGRESS.get(chat_id) or []
            if mid in stack:
                stack.remove(mid)
    if getattr(_CAPTURE, "progress_mid", None) == mid:
        _CAPTURE.progress_mid = None



def send(chat_id, text, buttons=None):
    """Final/answer messages. During a captured job every answer is
    recorded (list) so the cache replays ALL of them, not just last."""
    if getattr(_CAPTURE, "on", False):
        _CAPTURE.payloads.append(
            {"text": text, "buttons": [list(b) for b in (buttons or [])]})
        if _WORKER_MODE:
            return None  # parent sends the captured final, once
        if GEN.get(chat_id, 0) != getattr(_CAPTURE, "gen",
                                          GEN.get(chat_id, 0)):
            return None  # stale job: cache it, don't reply late/wrong
    _progress_clear(chat_id)
    _dl = getattr(_CAPTURE, "job_deadline", None)
    for attempt in range(3):
        _timeout = 20
        if _dl:
            _left = _dl - time.time()
            if _left < 2:
                break
            _timeout = min(20, max(2, _left - 1))
        try:
            res = api("sendMessage", timeout=_timeout, chat_id=chat_id,
                      text=text[:4000],
                      reply_markup=_kb(buttons) if attempt < 2 else None,
                      disable_web_page_preview=True)
            _CAPTURE.final_sent = True
            return res.get("result", {}).get("message_id")
        except Exception as e:
            print("send failed:", e, flush=True)
            if "telegram 403" in str(e):
                return None  # user blocked the bot; nothing to retry
            _nap = 2 * (attempt + 1)
            if _dl:
                _nap = min(_nap, max(0, _dl - time.time() - 3))
            if _nap > 0:
                time.sleep(_nap)
    return None


# Sequential progress: fixed stage order, each stage sent at most
# once per job, never backwards, never repeated text.
STAGES = [ACK_TEXT] * 5


def _stage(chat_id, idx):
    text = STAGES[idx]
    seen = getattr(_CAPTURE, "stages_seen", None)
    if seen is None:
        seen = _CAPTURE.stages_seen = set()
    if idx in seen or (seen and idx < max(seen)):
        return None
    seen.add(idx)
    if getattr(_CAPTURE, "on", False) and \
            GEN.get(chat_id, 0) != getattr(_CAPTURE, "gen",
                                           GEN.get(chat_id, 0)):
        return None
    mid = _progress_edit(chat_id, text)
    if mid:
        return mid
    try:
        res = api("sendMessage", chat_id=chat_id, text=text,
                  disable_web_page_preview=True)
        mid = res.get("result", {}).get("message_id")
        _CAPTURE.progress_mid = mid
        _progress_push(chat_id, mid)
        _progress_note(chat_id, mid, text)
        return mid
    except Exception:
        return None


def _ts(sec):
    sec = int(sec)
    return f"{sec//60}:{sec%60:02d}"


def item_link(item, offset=None):
    link = item["url"]
    if offset is not None:
        link += f"&t={int(offset)}s"
    return link


def item_text(item, heading=None, offset=None, clip=True):
    """Identified clip ALWAYS shows its mm:ss timestamp inside the
    full recitation (accuracy proof). offset=None + clip=True means we
    searched and could not locate it: say that, never fabricate."""
    heading = heading or "🌿 التلاوة الكاملة"
    if offset is not None:
        at = f"\n⏱ المقطع بيبدأ عند {_ts(offset)} من التلاوة الكاملة"
    elif clip:
        at = ("\n⏱ توقيت المقطع جوه التلاوة: لسه ما قدرتش أحدده "
              "بالدقيقة، فمش هكتب توقيت مش متأكد منه")
    else:
        at = ""
    return (f"{heading}\n\n{item['title']}\nالشيخ محمد عبادة{at}\n\n"
            f"🎧 التلاوة كاملة من هنا:\n{item_link(item, offset)}\n\n"
            f"قناة الشيخ الرسمية:\n{CHANNEL}")


def item_buttons(item, offset=None):
    return [("🎧 التلاوة الكاملة", item_link(item, offset)),
            ("🌿 قناة الشيخ الرسمية", CHANNEL)]


MISSING_LOG = os.path.join(BASE, "missing-requests.jsonl")
_log_lock = threading.Lock()


_BLOG_LOCK = threading.Lock()


def blog(*a):
    try:
        with _BLOG_LOCK:
            with open(os.path.join(BASE, "bot.log"), "a",
                      encoding="utf-8") as f:
                f.write(datetime.now(ZoneInfo("Africa/Cairo"))
                        .isoformat(timespec="seconds")
                        + " " + " ".join(str(x) for x in a) + "\n")
    except Exception:
        pass


def log_missing(query, chat_id, status, external=None, link=None):
    rec = {"time": datetime.now(ZoneInfo("Africa/Cairo"))
           .isoformat(timespec="seconds"),
           "chat_id": chat_id, "query": query, "link": link,
           "status": status, "external": external or []}
    try:
        with _log_lock, open(MISSING_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if link:
            _seen = getattr(_CAPTURE, "missing_logged_links", None)
            if _seen is None:
                _seen = _CAPTURE.missing_logged_links = set()
            _seen.add(link)
        return True
    except Exception as e:
        print("log_missing failed:", e, flush=True)
        return False


# ---------------- subprocess stages ----------------

def run_stage(args, timeout):
    dl = getattr(_CAPTURE, "job_deadline", None)
    if dl:
        left = dl - FINAL_RESERVE - time.time()
        if left < 8:
            print("stage skipped, job deadline", args[0], flush=True)
            return None
        timeout = min(timeout, left)
    # own process group: on timeout kill the whole tree, so an
    # orphaned whisper grandchild cannot keep eating CPU past the
    # deadline (rhxtMj9LxBQ, 2026-12-28)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(BASE, "identify.py")] + args,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return json.loads(out.decode("utf-8", "ignore")
                          .strip().splitlines()[-1])
    except Exception as e:
        try:
            os.killpg(proc.pid, 9)
        except Exception:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        print("stage failed", args[0], type(e).__name__, flush=True)
        return None


CTX = {}

# ---- context follow-up + external candidate proof (Mohamed 2026-12-27:
# «عاوز التلاوة نفسه» is a follow-up to the previous clip, never a title
# search; external candidates incl. SoundCloud must be downloaded and
# listened to — fingerprint/transcript proof — before choosing) ----
_FOLLOWUP_FILLER = {"عاوز","عايز","عاوزه","عايزه","هات","جيب","ابعت","ممكن",
  "التلاوة","تلاوة","الدرس","درس","المحاضره","محاضره","التلاوه","تلاوه","المقطع","مقطع",
  "نفسه","نفسها","الكامل","الكامله","كامل","كامله","ده","دي",
  "هو","هي","بس","من","فضلك","لو","سمحت","عاوزها","عاوزه","هاتها","هاته",
  "جيبها","جيبه","ابعتها","ابعته","الاصلي","الأصلي","اصلي","كله","كلها"}
_FOLLOWUP_MARK = {"نفسه","نفسها","الكامل","الكامله","كامل","كامله","ده","دي",
  "عاوزها","عاوزه","هاتها","هاته","جيبها","جيبه","ابعتها","ابعته","الاصلي","الأصلي"}

def _is_followup(text):
    """Deictic follow-up with no topic of its own: «عاوز التلاوة نفسه»,
    «هات الكاملة», «التلاوة الكاملة». A topic word («تلاوة الصبر الكامل»)
    makes it a real search, not a follow-up."""
    words = [norm(w) for w in re.findall(r"[\w\u0600-\u06FF]+", text or "")]
    if not words or len(words) > 6:
        return False
    if not any(w in _FOLLOWUP_MARK for w in words):
        return False
    return all(w in _FOLLOWUP_FILLER for w in words)

def _ext_url_at(url, offset):
    """Timestamped link per platform: YouTube &t=Ns, SoundCloud #t=m:ss."""
    if offset is None:
        return url
    if "soundcloud.com" in url:
        return f"{url.split('#')[0]}#t={_ts(offset)}"
    if "youtube.com/watch" in url or "youtu.be" in url:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}t={int(offset)}s"
    return url


# ---- self-reference / short-copy guard (2026-12-28) ----
# The submitted clip itself, or another short copy of it, must
# never be presented as the full recitation. Only an explicitly
# marked standalone official clip (standalone_official, set at
# the official-channel source) may be presented, labelled as
# such. Canonical comparison catches shorts/watch/youtu.be and
# tracking-parameter variants of the same source.
def _canon_key(url):
    try:
        return scalekit.canonical_key(url or "")
    except Exception:
        return "url:" + (url or "")


def _is_submitted(item, submitted_url):
    if not submitted_url or not item:
        return False
    cand_url = item.get("url") or ""
    if cand_url and _canon_key(cand_url) == _canon_key(submitted_url):
        return True
    if item.get("id") in (submitted_url, cand_url) and \
            item.get("id") == submitted_url:
        return True
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})",
                  submitted_url or "")
    if m and item.get("id") == m.group(1):
        return True
    return False


def _filter_submitted(ext, submitted_url):
    return [f for f in (ext or ())
            if not _is_submitted(f, submitted_url)]


def _is_short_external(item):
    """Non-catalog candidate too short to be the full recitation
    (< FULL_MIN=180s; catalog canonical items start at 186s) and
    not an explicitly marked standalone official clip."""
    return bool(item) and item.get("id") not in BY_ID and \
        0 < (item.get("duration") or 0) < FULL_MIN and \
        not item.get("standalone_official")


def _strong_align(mean, consistent):
    return mean >= 0.70 or (mean >= 0.62 and (consistent or 0) >= 4)

_PROVE_SCORES = []

def _prove_external_candidates(chat_id, ext, clip_feats=None,
                               clip_path="", transcript="",
                               clip_text="", clip_segments=None,
                               submitted_url=None):
    """Download/listen to external candidates (SoundCloud included)
    and prove which one the clip is from: timed-caption/transcript
    phrase match first, then full-audio fingerprint alignment, which
    also measures the mm:ss. -> (verdict, proved, scores) where scores
    records every alignment mean so clear rejects are never offered
    as title-only choices."""
    ctx = CTX.get(chat_id) or {}
    saved = ctx.get("clip") or {}
    if clip_feats is None:
        clip_feats = saved.get("feats")
    if not clip_path:
        clip_path = saved.get("path") or ""
    transcript = transcript or saved.get("transcript") or ""
    clip_text = clip_text or saved.get("clip_text") or ""
    clip_segments = clip_segments or saved.get("segments") or []
    if clip_feats is None and not clip_path and not transcript \
            and not clip_text:
        return None, [], []
    ext = _filter_submitted(ext, submitted_url)
    # external candidates first (they are what must be listened to),
    # catalog twins/keyword candidates after
    pool = []
    for f in ext or ():
        if f.get("catalog_id") and f["catalog_id"] in BY_ID:
            pool.append(BY_ID[f["catalog_id"]])
        elif f.get("url"):
            pool.append({"id": f.get("id") or f["url"],
                         "title": f["title"], "url": f["url"],
                         "duration": f.get("duration") or 0,
                         "external": True,
                         "standalone_official":
                             bool(f.get("standalone_official")),
                         "hint_offset": f.get("hint_offset"),
                         "source": f.get("source") or "يوتيوب"})
    seen_urls = {i.get("url") for i in pool}
    for i in _candidate_pool([], transcript or clip_text, ext=ext,
                             submitted_url=submitted_url):
        if i.get("url") not in seen_urls:
            pool.append(i); seen_urls.add(i.get("url"))
    for f in ext or ():
        if f.get("url") and f["url"] not in seen_urls \
                and (f.get("duration") or 0) >= 300:
            pool.append({"id": f.get("id") or f["url"],
                         "title": f["title"], "url": f["url"],
                         "duration": f.get("duration") or 0,
                         "external": True,
                         "standalone_official":
                             bool(f.get("standalone_official")),
                         "hint_offset": f.get("hint_offset"),
                         "source": f.get("source") or "يوتيوب"})
            seen_urls.add(f["url"])
    if not pool:
        return None, [], []
    _stage(chat_id, 4)
    _PROVE_SCORES.clear()
    def left():
        return _work_left()
    audio_arg = clip_feats if clip_feats is not None else (clip_path or None)
    verdict, proved = _prove_pool(
        pool, clip_segments, clip_text, transcript, audio_arg, left,
        max_prove=min(8, len(pool)), submitted_url=submitted_url,
        require_audio_identity=True)
    blog("external proof", verdict,
         [(r["item"]["id"], round(r["offset"]), r["method"])
          for r in proved],
         "scores", [(s["id"], round(s["mean"], 3)) for s in _PROVE_SCORES])
    return verdict, proved, list(_PROVE_SCORES)

def _handle_followup_inner(chat_id):
    """«عاوز التلاوة نفسه»: act on the previous clip/result in context,
    never search the words as a title."""
    ctx = CTX.setdefault(chat_id, {})
    ext = ctx.get("external") or []
    if ext and (ctx.get("clip") or {}):
        verdict, proved, scores = _prove_external_candidates(
            chat_id, ext, submitted_url=ctx.get("link"))
        if verdict:
            _send_proved(chat_id, proved,
                         submitted_url=ctx.get("link"))
            return
    if ctx.get("link"):
        ctx["retried"] = False
        handle_link(chat_id, ctx["link"], "", force=True)
        return
    if ctx.get("last_result") in BY_ID:
        item = BY_ID[ctx["last_result"]]
        send(chat_id, item_text(item, clip=False), item_buttons(item))
        return
    send(chat_id, "🌿 ابعتلي لينك المقطع نفسه وأنا أجيبلك التلاوة "
                  "الكامل منه بإذن الله.")



def reply_choices(chat_id, cands, link=None):
    """Max 3, top recommended, each with distinguishing info."""
    if link:
        # clip candidates must be proved by listening first;
        # never offer title-only choices for a clip. Log it before
        # saying سجلت اللينك (2026-12-28: this path apologised
        # without any missing-requests entry); once per job, so a
        # caller that already logged external_unproved is not doubled.
        if link not in (getattr(_CAPTURE, "missing_logged_links", None)
                        or set()):
            log_missing(link, chat_id, "unidentified_link",
                        [{"id": getattr(c, "item", {}).get("id"),
                          "title": getattr(c, "item", {}).get("title")}
                         for c in (cands or [])], link)
        send(chat_id, "🌿 سمعت المقطع وقارنته بالمرشحين، وما قدرتش أتحقق من مصدره بدقة كفاية، فمش هبعتلك حاجة مش متأكد منها.\n\nسجلت اللينك وهنراجعه ونضيف مصدره بإذن الله.")
        return
    cands = cands[:3]
    CTX.setdefault(chat_id, {})["candidates"] = [
        {"id": c.item["id"], "offset": c.offset} for c in cands]
    lines = ["🌿 أنا دوّرت كويس، وأقرب حاجة وصلتلها:"]
    btns = []
    for i, c in enumerate(cands):
        label = "أنا برجح إنه يكون ده" if i == 0 else "أو ممكن يكون ده"
        lines.append(f"\n{i+1}) {label}:\n"
                     f"{evidence.distinguishing(c.item, c.offset)}\n"
                     f"{item_link(c.item, c.offset)}")
        btns.append(("cb", f"{i+1}) {textnorm.title_core(c.item['title'])[:48]}",
                     f"pick:{c.item['id']}"))
    lines.append("\nاختار الرقم.")
    send(chat_id, "\n".join(lines), btns)


def reply_external(chat_id, ext, query, link=None,
                   clip_feats=None, clip_path="", transcript="",
                   clip_text="", clip_segments=None, proof_done=False):
    """Verified external results: single full recitation asserted; else
    max 3 choices with distinguishing info, minute and link each."""
    ext = _filter_submitted(ext, link)
    ext = [f for f in ext
           if f.get("catalog_id") or f.get("standalone_official")
           or textnorm.mentions_sheikh(f.get("title") or "")
           or not _mentions_other_sheikh(f.get("title") or "")]
    if not ext:
        return False
    log_missing(query, chat_id, "found_external", ext, link)
    CTX.setdefault(chat_id, {})["external"] = ext
    # Listen before choosing: download external candidates
    # (SoundCloud included) and prove by transcript/fingerprint.
    if proof_done:
        # _identify already listened to these candidates in its
        # prove pool; reuse its alignment scores, never re-download
        verdict, proved, scores = None, [], list(_PROVE_SCORES)
    else:
        verdict, proved, scores = _prove_external_candidates(
            chat_id, ext, clip_feats=clip_feats, clip_path=clip_path,
            transcript=transcript, clip_text=clip_text,
            clip_segments=clip_segments, submitted_url=link)
    if verdict:
        _send_proved(chat_id, proved, submitted_url=link)
        return True
    ext_scores = {s["url"]: s for s in scores if s.get("url")}
    if scores and len(scores) >= min(2, len(ext)) and \
            all(s["mean"] < 0.42 for s in scores):
        # listened and every candidate is clearly NOT this clip:
        # never offer them as title-only choices
        blog("external candidates rejected by listening",
             [(s["id"], round(s["mean"], 3)) for s in scores])
        return False
    if ext_scores:
        ext = sorted(ext, key=lambda f: -(
            ext_scores.get(f["url"], {}).get("mean") or 0))
    if link:
        # a short copy (or unknown-duration copy proved short in
        # the pool) is not offered as a source choice for a clip;
        # only full-length or explicitly standalone official
        _short_urls = {sc.get("url") for sc in scores
                       if sc.get("short_copy")}
        _kept = []
        for f in ext:
            if f.get("catalog_id") or f.get("standalone_official"):
                _kept.append(f)
                continue
            if f.get("url") in _short_urls:
                continue
            if not (f.get("duration") or 0):
                _m = run_stage(["metadata", f["url"]],
                               timeout=45) or {}
                if _m.get("duration"):
                    f = dict(f, duration=int(_m["duration"]))
            if (f.get("duration") or 0) >= FULL_MIN:
                _kept.append(f)
            else:
                blog("external choice rejected short/unknown copy",
                     f.get("url"), f.get("duration"))
        ext = _kept
        if not ext:
            return False
    # catalog recitation found externally -> answer from catalog
    for f in ext:
        if f.get("catalog_id") and f["catalog_id"] in BY_ID and \
                not _is_submitted(BY_ID[f["catalog_id"]], link):
            item = BY_ID[f["catalog_id"]]
            _prioritize_features(item["id"])
            send(chat_id, item_text(item), item_buttons(item))
            return True
    # identical exact clips on several platforms are one result,
    # not a choice: present the best single one honestly
    if len(ext) > 1 and all(f.get("exact") for f in ext) and \
            len({norm(textnorm.title_core(f["title"])) for f in ext}) == 1 \
            and all((f.get("duration") or 0) < FULL_MIN for f in ext):
        f = ext[0]
        send(chat_id,
             f"🌿 لقيت المقطع نفسه بالعنوان ده ({f['source']}):\n\n"
             f"{f['title']}\n{f['url']}\n\n"
             "لسه ما تحققتش من التلاوة الكاملة اللي المقطع منه، وسجلته "
             "عشان نراجعه. سجلته وهنراجعه ونضيف مصدره.",
             [(f"🎧 المقطع ({f['source']})", f["url"]),
              ("🌿 قناة الشيخ الرسمية", CHANNEL)])
        return True
    full = [f for f in ext if (f.get("duration") or 0) >= FULL_MIN]
    if len(ext) == 1 or (full and ext[0] is full[0]
                         and ext[0].get("exact")):
        f = ext[0]
        send(chat_id,
             f"🌿 لقيته لك ({f['source']}):\n\n{f['title']}\n"
             "⏱ توقيت المقطع جواه: لسه ما قدرتش أحدده بالدقيقة، "
             f"فمش هكتب توقيت مش متأكد منه\n{f['url']}",
             [(f"🎧 افتحه ({f['source']})", f["url"]),
              ("🌿 قناة الشيخ الرسمية", CHANNEL)])
        return True
    lines = ["🌿 سمعت المرشحين وقارنتهم بالمقطع نفسه، وأقرب "
             "نتائج:" if ext_scores else
             "🌿 أقرب نتائج متحقق من عنوانها:"]
    btns = []
    for i, f in enumerate(ext[:3]):
        label = "أنا برجح إنه يكون ده" if i == 0 else "أو ممكن يكون ده"
        dur = f.get("duration") or 0
        dur_txt = f" — مدته {dur//60} دقيقة" if dur else ""
        sc = ext_scores.get(f["url"]) or {}
        _minute_ok = _strong_align(sc.get("mean", 0),
                                   sc.get("consistent", 0))
        at = (f"\n⏱ المقطع بيبدأ عند {_ts(sc['offset'])} منه"
              if _minute_ok
              and sc.get("offset") is not None
              else "\n⏱ توقيت المقطع جواه لسه ما اتحددش")
        furl = _ext_url_at(f["url"], sc.get("offset")
                           if _minute_ok else None)
        lines.append(f"\n{i+1}) {label} ({f['source']}{dur_txt}):\n"
                     f"{f['title']}{at}\n{furl}")
        btns.append((f"{i+1}) {f['source']}: {f['title'][:42]}", furl))
    send(chat_id, "\n".join(lines),
         btns + [("🌿 قناة الشيخ الرسمية", CHANNEL)])
    return True


def _external_async(query, stage="search"):
    """Start external all-platform search NOW, in parallel with
    catalog/download/fingerprint work (Mohamed: search everywhere
    from the start, never channel-first-then-external).
    Returns (thread, holder)."""
    holder = {}
    _dl = getattr(_CAPTURE, "job_deadline", None)
    def run():
        _CAPTURE.job_deadline = _dl
        try:
            holder["ext"] = run_stage([stage, query], timeout=180) or []
        except Exception:
            holder["ext"] = []
    th = threading.Thread(target=run, daemon=True)
    if query:
        th.start()
    else:
        # start a no-op so callers can always join() safely
        # (empty query = untitled link, e.g. a Facebook reel;
        # joining an unstarted thread crashed identify 2026-12-27)
        holder["ext"] = []
        th = threading.Thread(target=lambda: None, daemon=True)
        th.start()
    return th, holder


def reply_missing(chat_id, query, link=None, allow_external=True,
                  ext=None, clip_feats=None, clip_path="", transcript="",
                  clip_text="", clip_segments=None):
    if ext is None:
        ext = []
        if allow_external and query:
            _stage(chat_id, 4)
            ext = run_stage(["search", query], timeout=150) or []
    if ext:
        return reply_external(chat_id, ext, query, link,
                              clip_feats=clip_feats, clip_path=clip_path,
                              transcript=transcript, clip_text=clip_text,
                              clip_segments=clip_segments)
    log_missing(query, chat_id, "not_verified_external", [], link)
    send(chat_id,
         "🌿 دوّرت في كل مكان (القناة ويوتيوب وفيسبوك وإنستجرام وتيك توك "
         "وساوند كلاود وتيليجرام) وما قدرتش أتحقق من نتيجة مؤكدة باسم "
         "الشيخ محمد عبادة، فمش هبعتلك حاجة مش متأكد منها.\n\n"
         "سجلت طلبك وهنراجعه. هنراجعه ونضيف مصدره بإذن الله.",
         [("🌿 قناة الشيخ الرسمية", CHANNEL)])
    return False


def _phrase_async(phrases):
    """Distinctive-phrase external search (faqieh + YouTube/SoundCloud)
    started as soon as clip captions are known, in parallel with
    download/fingerprint/transcription — Mohamed 2026-12-28: search
    outside the candidates from the start, not after time runs out."""
    holder = {}
    _dl = getattr(_CAPTURE, "job_deadline", None)
    def run():
        _CAPTURE.job_deadline = _dl
        try:
            holder["ext"] = run_stage(
                ["phrase_search", json.dumps(phrases)], timeout=170) or []
        except Exception:
            holder["ext"] = []
    t = threading.Thread(target=run, daemon=True)
    if phrases:
        t.start()
    else:
        holder["ext"] = []
        t.start()
    return t, holder


def _reply_search_inner(chat_id, query):
    # search everywhere from the start, in parallel: external
    # all-platform title search and spoken-phrase search launch now,
    # alongside catalog scoring — not after it
    ext_thread, ext_holder = _external_async(clean_query(query))
    phrases0 = _distinctive_phrases(query) \
        if len(textnorm.words(query)) >= 4 else []
    phr_thread, phr_holder = _external_async(
        json.dumps(phrases0), stage="phrase_search") if phrases0 \
        else (None, {})
    ranked = evidence.score_search(query, CATALOG)
    kind, picked = evidence.decide(ranked)
    blog("search", query, kind,
         [(c.item["id"], round(c.score), c.reasons) for c in ranked[:3]])
    if kind == "assert":
        c = picked[0]
        CTX.setdefault(chat_id, {})["last_result"] = c.item["id"]
        _prioritize_features(c.item["id"])
        send(chat_id, item_text(c.item, offset=c.offset, clip=False),
             item_buttons(c.item, offset=c.offset))
    elif kind == "choices":
        reply_choices(chat_id, picked)
    elif len(textnorm.words(query)) >= 4:
        # User typed words they heard (e.g. an opening verse) and the
        # caption index does not cover the recitation yet: prove rare-word
        # catalog candidates by fetching their timed captions on
        # demand, then external spoken-phrase candidates the same
        # way. The old path searched the whole verse as a title and
        # verified nothing.
        def left():
            return _work_left()

        _CAPTURE.stages_seen = set()
        _stage(chat_id, 4)
        pool = _candidate_pool(ranked, query)
        blog("search prove pool", [i["id"] for i in pool])
        verdict, proved = _prove_pool(pool, [], query, "", None, left)
        if verdict:
            _send_proved(chat_id, proved)
            return
        phrases = phrases0 or _distinctive_phrases(query)
        if phr_thread is not None:
            phr_thread.join(timeout=max(0, min(120, _work_left())))
            ext_phrase = phr_holder.get("ext") or []
        else:
            ext_phrase = run_stage(
                ["phrase_search", json.dumps(phrases)],
                timeout=120) or []
        pool = [i for i in _candidate_pool([], query, ext=ext_phrase)
                if i["id"] not in BY_ID]
        if pool:
            verdict, proved = _prove_pool(pool, [], query, "", None,
                                          left, max_prove=4)
            if verdict:
                _send_proved(chat_id, proved)
                return
        reply_missing(chat_id, query, allow_external=False)
    else:
        _stage(chat_id, 4)
        ext_thread.join(timeout=max(0, min(180, _work_left())))
        reply_missing(chat_id, query,
                      ext=ext_holder.get("ext") or [])

# ---------------- fingerprint ----------------

IDENTIFY_Q = scalekit.FairQueue(slots=1, max_waiting=60)
DEADLINE = 360  # whole identify job; heartbeat covers queue
# Only the head of an incoming clip is decoded/fingerprinted
# (Afifi 2026-12-30): 60s is plenty for a match and it keeps the
# fingerprint stage short whatever the clip length is.
CLIP_SECONDS = 60
# Candidates whose screen score is within this of the best are
# all fully scored and compared against each other (the close ones).
CLOSE_MARGIN = 0.10


_FP_TRANSFORMED = {}


def _feat_transformed(item_id):
    """Transformed recitation features, cached by mtime. Re-transforming
    every recitation on every clip (and again per stretch retry) was the
    fingerprint stage's main cost; caching makes room for candidate
    alignment within the deadline."""
    import fingerprint as fp
    import numpy as np
    path = os.path.join(FEATURES_DIR, item_id + ".npy")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    hit = _FP_TRANSFORMED.get(item_id)
    if hit and hit[0] == mtime:
        return hit[1]
    full = _feat(item_id)
    if full is None:
        return None
    transformed = fp.transform(
        np.asarray(full, dtype=np.float32)).astype(np.float32)
    if len(_FP_TRANSFORMED) > 2000:  # catalog>400: clear() thrashed every scan (Ebada 423, 2026-12-30)
        _FP_TRANSFORMED.clear()
    _FP_TRANSFORMED[item_id] = (mtime, transformed)
    return transformed


def _fp_windows(feats):
    """Clip fingerprint windows: (starts, transformed segments)."""
    import fingerprint as fp
    dur = len(feats)
    win = min(200, dur)
    if win < 50:
        return [], []
    starts = sorted({0, max(0, dur // 4 - win // 2),
                     max(0, dur // 2 - win // 2),
                     max(0, 3 * dur // 4 - win // 2), max(0, dur - win)})
    return starts, [fp.transform(feats[s:s + win]) for s in starts]


def _fp_score_against(feats, full_t):
    """(mean_top3, max_r, offset, consistent) of clip feats inside
    one recitation's transformed features. Offset is measured from the
    agreeing windows' correlation peaks."""
    import fingerprint as fp
    starts, segs = _fp_windows(feats)
    if not segs or full_t is None or len(full_t) < len(segs[0]):
        return None
    rs, offsets = [], []
    for (s0, _seg), (r, at) in zip(
            zip(starts, segs), fp.screen_segments(segs, full_t)):
        rs.append(r)
        offsets.append(at / 10.0 - s0 / 10.0)
    # Offset cluster = the cluster with the MOST agreeing windows
    # (tie: higher summed r), not the cluster around the single
    # highest-r window: an edited clip whose tail jumps ahead in
    # the lesson (3wgWR7E18I4: 4 windows offset 1204.6, tail
    # window r=0.862 offset 1240.3) otherwise reports the tail's
    # minute, 36s late, with consistent=1 hiding the majority.
    clusters = []
    for i in range(len(offsets)):
        cluster = [j for j in range(len(offsets))
                   if abs(offsets[j] - offsets[i]) <= 20]
        if cluster not in clusters:
            clusters.append(cluster)
    def _key(cluster):
        return (len(cluster), sum(rs[j] for j in cluster))
    best_cluster = max(clusters, key=_key)
    # Edited/montage clip (dm8glpKkUDQ, 2026-12-29): a deletion
    # mid-clip makes later windows imply a later start and they
    # can outvote the opening. When the opening window anchors
    # earlier with an agreeing neighbour (or alone very strong),
    # the minute is the opening's, not the majority tail's.
    if rs and starts and starts[0] == 0 and rs[0] >= 0.40:
        early = [j for j in range(len(offsets))
                 if rs[j] >= 0.40 and abs(offsets[j] - offsets[0]) <= 20]
        early_off = sorted(offsets[j] for j in early)
        best_off = sorted(offsets[j] for j in best_cluster)
        if (len(early) >= 2 or rs[0] >= 0.55) and early_off and \
                best_off[len(best_off) // 2] - early_off[len(early_off) // 2] > 20:
            best_cluster = early
    agreeing = sorted(offsets[j] for j in best_cluster)
    offset = agreeing[len(agreeing) // 2]
    return (float(sum(sorted(rs, reverse=True)[:3]) / min(3, len(rs))),
            float(max(rs)), max(0.0, offset), len(agreeing))


def _fp_match_feats(feats):
    starts, segs = _fp_windows(feats)
    if not segs:
        return []
    import fingerprint as fp
    _screen_segs = [segs[0], segs[len(segs) // 2]]
    def _screen(item):
        if item["id"] not in FEATURE_IDS:
            return None
        full_t = _feat_transformed(item["id"])
        if full_t is None or len(full_t) < len(segs[0]):
            return None
        r, at = max(fp.screen_segments(_screen_segs, full_t))
        return (r, item, at / 10.0)
    with ThreadPoolExecutor(max_workers=4) as _ex:
        first = [x for x in _ex.map(_screen, CATALOG) if x]
    first.sort(key=lambda t: -t[0])
    # One pass over the catalog, then compare the close ones: every
    # candidate within CLOSE_MARGIN of the best screen score gets a
    # full score, so near-ties are decided by real comparison rather
    # than by the screen order. A decisive screen (clear gap to the
    # runner-up) still only scores the top 3 to keep the easy path fast.
    _n = 0
    if first:
        top_r = first[0][0]
        decisive = (len(first) > 1 and top_r >= 0.90
                    and top_r - first[1][0] >= 0.15)
        if decisive:
            _n = 3
        else:
            close = [t for t in first if top_r - t[0] <= CLOSE_MARGIN]
            _n = max(3, min(15, len(close)))
    out = []
    for _r0, item, _off0 in first[:_n]:
        scored = _fp_score_against(feats, _feat_transformed(item["id"]))
        if scored:
            mean, mx, offset, consistent = scored
            out.append((mean, mx, item, offset, consistent))
    out.sort(key=lambda t: -t[0])
    return out[:5]

def _clip_feats(clip_path):
    import fingerprint as fp
    x = fp.decode(clip_path, timeout=60, max_seconds=CLIP_SECONDS)
    if len(x) < 5 * 8000:
        return None
    return fp.features(x)


def _specific_first(matches):
    """Same recording often sits in a standalone recitation AND in
    Juz Amma / the full mushaf (both fingerprint ~0.99). Afifi:
    standalone first, compilations are the fallback. Among strong
    twins within 0.02 of the top, answer the most specific (shortest
    container, minute measured inside it) and drop the other proved
    containers so evidence does not stall on a false tie."""
    if not matches or matches[0][0] < 0.85:
        return matches
    twins = [m for m in matches
             if m[0] >= 0.85 and matches[0][0] - m[0] <= 0.02]
    if len(twins) < 2:
        return matches
    twins.sort(key=lambda m: m[2].get("duration") or 10 ** 9)
    rest = [m for m in matches if m not in twins]
    return [twins[0]] + rest


def fingerprint_match_feats(feats):
    FEATURES_READY.wait(timeout=30)
    _load_features()
    if not FEATURE_IDS or feats is None:
        return []
    best = _fp_match_feats(feats)
    if best and best[0][0] >= 0.75:
        return _specific_first(best)
    # decisive plain fingerprint (evidence gate >=0.60, margin
    # >=0.12): stretch rescans after it only burn ~60s (Elaraby
    # nx2qxiJJRaw pattern, applied systemically 2026-12-30)
    if best and best[0][0] >= 0.60 and \
            best[0][0] - (best[1][0] if len(best) > 1 else 0) >= 0.12:
        return _specific_first(best)
    # Time-stretch retries (reels sped ±5-10%) only when the plain
    # scan found something plausible: when the true recitation simply has
    # no cached features yet, the top score is a wrong recitation ~0.35
    # and four stretch rescans burn a minute proving nothing. That
    # time is better spent aligning candidate recitations on demand.
    # audit 2026-12-28: speed1.10 true tops measure 0.34-0.41;
    # only skip rates when there is no signal at all (<0.30)
    if not best or best[0][0] < 0.30:
        return _specific_first(best)
    import numpy as np
    for rate in (1.10, 0.90, 1.05, 0.95):
        n = int(len(feats) * rate)
        idx = np.linspace(0, len(feats) - 1, n)
        stretched = np.stack([np.interp(idx, np.arange(len(feats)),
                                        feats[:, j])
                              for j in range(feats.shape[1])], axis=1)
        # stretch retries on plain top candidates only, never four
        # more whole-catalog scans: weak/negative clips burned
        # 80-115s here live (Ebada log 2026-12-30, Afifi slowness)
        res = []
        for _m in best[:5]:
            _sc = _fp_score_against(stretched,
                                    _feat_transformed(_m[2]["id"]))
            if _sc:
                res.append((_sc[0], _sc[1], _m[2], _sc[2], _sc[3]))
        res.sort(key=lambda t: -t[0])
        if res and res[0][0] > best[0][0]:
            best = res
            if best[0][0] >= 0.75:
                break
    return _specific_first(best)


def fingerprint_match(clip_path):
    return fingerprint_match_feats(_clip_feats(clip_path))


def _prioritize_features(item_id):
    """Queue a background feature build for a recitation a user actually
    asked about (prioritized over the sequential catalog sweep)."""
    if os.path.exists(os.path.join(FEATURES_DIR, item_id + ".npy")):
        return
    try:
        log = open(os.path.join(BASE, "features-priority.log"), "ab")
        subprocess.Popen(
            ["nice", "-n", "10", sys.executable,
             os.path.join(BASE, "build_features.py"), "--only", item_id],
            stdout=log, stderr=log, start_new_session=True, cwd=BASE)
        blog("prioritize features", item_id)
    except Exception as e:
        blog("prioritize features failed", item_id, type(e).__name__)

# ---------------- link identification ----------------

def handle_link(chat_id, url, beside, force=False):
    if _WORKER_MODE:
        # nested from followup inside the capped worker: identify
        # directly under the same hard cap, capture already on
        ctx = CTX.setdefault(chat_id, {})
        if ctx.get("link") != url:
            ctx.update({"link": url, "retried": False, "candidates": []})
        _identify(chat_id, url, beside,
                  _CAPTURE.job_deadline - FINAL_RESERVE - DEADLINE)
        return
    deadline = _ensure_job_deadline()
    gen = GEN.get(chat_id, 0)
    _ensure_progress_job(chat_id, started=deadline - DEADLINE)
    _CAPTURE.missing_logged_links = set()
    _CAPTURE.final_sent = False
    ctx = CTX.setdefault(chat_id, {})
    if ctx.get("link") != url:
        ctx.update({"link": url, "retried": False, "candidates": []})
    key = "ebada-v6-notitle-relay1:" + scalekit.canonical_key(url)  # v6: title-only removed (Mohamed 2026-12-30); relay for oversize direct files
    if not force and not beside:
        hit = scalekit.cache_get(key)
        if hit:
            for p in hit.get("payloads") or [hit]:
                send(chat_id, p["text"],
                     [tuple(b) for b in p["buttons"]])
            return
    if not scalekit.allow(chat_id, "heavy"):
        send(chat_id, "🌿 وصلتني طلبات كتير منك في وقت قصير، استنى "
                      "دقيقة وابعت تاني، عشان الدقة والعدل بين الكل.")
        return
    leader, ev, holder = scalekit.coalesce_begin(key + (":f" if force else ""))
    if not leader:
        ev.wait(timeout=max(0, deadline - FINAL_RESERVE - time.time()))
        payload = holder.get("payload") or scalekit.cache_get(key)
        if payload:
            _send_payloads(chat_id, payload.get("payloads") or [payload],
                           gen)
        else:
            log_missing(url, chat_id, "deadline_timeout", [], url)
            _send_payloads(chat_id, [{"text":
                "🌿 حقك عليّا، الطلب طوّل عليّا وما قدرتش أتحقق منه "
                "بدقة كفاية، فمش هبعتلك حاجة مش متأكد منها.\n\n"
                "سجلت اللينك وهنراجعه ونضيف مصدره بإذن الله.",
                "buttons": []}], gen)
        return
    payload = None
    try:
        if not IDENTIFY_Q.acquire(
                chat_id,
                timeout=max(0, min(180, deadline - FINAL_RESERVE
                                   - time.time()))):
            if deadline - FINAL_RESERVE - time.time() < 10:
                log_missing(url, chat_id, "deadline_timeout", [], url)
                _send_payloads(chat_id, [{"text":
                    "🌿 حقك عليّا، الطلب طوّل عليّا وما قدرتش أتحقق "
                    "منه بدقة كفاية، فمش هبعتلك حاجة مش متأكد "
                    "منها.\n\nسجلت اللينك وهنراجعه ونضيف مصدره "
                    "بإذن الله.", "buttons": []}], gen)
            else:
                send(chat_id, "🌿 فيه ضغط كبير دلوقتي، ابعت اللينك "
                              "تاني بعد دقايق.")
            return
        try:
            _status, payloads = _run_capped(
                chat_id, "identify", {"url": url, "beside": beside},
                deadline, log_query=beside or url, log_link=url)
            payload = {"payloads": payloads}
            _send_payloads(chat_id, payloads, gen)
        finally:
            IDENTIFY_Q.release()
        if payload and not beside:
            neg = any(w in p["text"] for p in payload["payloads"]
                      for w in ("مش متأكد", "ما قدرتش", "برجح", "حقك عليّا"))
            if not neg:
                scalekit.cache_put(key, payload, ttl=30 * 86400)
    finally:
        scalekit.coalesce_finish(key + (":f" if force else ""), payload)

_QUERY_FILLER = {"مقطع", "قصير", "جميل", "رائع", "مؤثر", "حفظه",
                 "للدكتور", "الدكتور", "شيخنا", "استمع", "شاهد",
                 "جديد", "حصريا", "حصريًا"}


def clean_query(title):
    """Clip title -> searchable exact phrase: drop emojis, sheikh
    name parts and filler (مقطع قصير جميل للدكتور… حفظه الله)."""
    core = textnorm.title_core(title or "")
    core = re.sub(r"حفظه الله|رحمه الله|رضي الله عنه", " ", core)
    core = re.sub(r"[^\w\s\u0600-\u06FF]", " ", core)
    words = [w for w in core.split()
             if norm(w) not in _QUERY_FILLER
             and norm(w) not in ("محمد", "عبادة", "عباده", "mohoobada",
                                 "obada", "ebada", "mohamed_obada")]
    return " ".join(words).strip() or (title or "").strip()


def _offset_for(item_id, matches=(), phrase_sources=(), transcript=""):
    """Measured mm:ss offset for an already-identified recitation, from
    fingerprint (mean>=0.42) or exact phrase hits. None if unmeasured
    — callers must then say so, never invent a timestamp."""
    for mean, mx, item, offset, *rest in matches or ():
        consistent = rest[0] if rest else 0
        if item["id"] == item_id and _strong_align(mean, consistent):
            return offset
    for _src, results in phrase_sources or ():
        for r in results or ():
            if r["id"] == item_id and (r["exact_windows"] >= 1
                                       or r["longest_run"] >= 5) \
                    and not r.get("offset_ambiguous"):
                return r.get("offset")
    return None



# ---------------- on-demand candidate proof / alignment ----------------
# A renamed clip («قانون المصائب» from «إقرأ باسم ربك») or a weak
# external hit («كلام جميل عن الرزق» -> «فابتغوا عند الله الرزق»,
# score 40, no timestamp) must be PROVED against candidate recitations:
# fetch the candidate's timed captions and phrase-match the clip's
# spoken words, and/or download the candidate's full audio and
# fingerprint-align the clip inside it. Both measure the mm:ss
# offset; neither fabricates one. Proved catalog captions/features
# are cached (prioritized indexing) so the next clip is instant.

def _strong_caption_match(m):
    return bool(m and m.get("coverage",0) >= 0.30 and m.get("span",0) >= 0.50 and m["exact_windows"] >= 3)


def _align_audio_to_item(item, clip_feats, deadline_left):
    """Fingerprint-align clip feats inside one candidate recitation,
    downloading its full audio and caching its features if needed.
    -> (mean, offset, consistent) or None."""
    if clip_feats is None or deadline_left() < 45:
        return None
    full_t = _feat_transformed(item["id"]) \
        if item["id"] in BY_ID else None
    if full_t is None:
        tmp = tempfile.mkdtemp(prefix="ebada-full-",
                               dir=os.path.join(BASE, "tmp"))
        try:
            dl = run_stage(["download_full", item["url"], tmp],
                           timeout=max(60, min(240, int(deadline_left())))) or {}
            path = dl.get("path") or ""
            if not path or not os.path.exists(path):
                return None
            import fingerprint as fp
            import numpy as np
            x = fp.decode(path, timeout=300)
            if len(x) < 30 * 8000:
                return None
            feats = fp.features(x)
            if item["id"] in BY_ID:
                # prioritized feature cache for this recitation
                out = os.path.join(FEATURES_DIR, item["id"] + ".npy")
                tmp_out = out + ".tmp.npy"
                np.save(tmp_out, feats.astype(np.float16))
                os.replace(tmp_out, out)
                FEATURE_IDS.add(item["id"])
                _FP_TRANSFORMED.pop(item["id"], None)
                blog("features built on demand", item["id"],
                     round(len(x) / 8000), "s")
            full_t = fp.transform(feats.astype(np.float32)).astype(np.float32)
        except Exception as e:
            blog("align download failed", item["id"], type(e).__name__)
            return None
        finally:
            try:
                for name in os.listdir(tmp):
                    os.remove(os.path.join(tmp, name))
                os.rmdir(tmp)
            except Exception:
                pass
    scored = _fp_score_against(clip_feats, full_t)
    if scored and scored[0] < 0.60:
        # speed-changed clip: stretch retries against this one recitation
        import numpy as np
        for rate in (1.10, 0.90, 1.05, 0.95):
            n = int(len(clip_feats) * rate)
            idx = np.linspace(0, len(clip_feats) - 1, n)
            stretched = np.stack(
                [np.interp(idx, np.arange(len(clip_feats)),
                           clip_feats[:, j])
                 for j in range(clip_feats.shape[1])], axis=1)
            alt = _fp_score_against(stretched, full_t)
            if alt and alt[0] > scored[0]:
                scored = alt
                if scored[0] >= 0.75:
                    break
    if not scored:
        return None
    mean, _mx, offset, consistent = scored
    if not item.get("duration"):
        item["duration"] = int(len(full_t) / 10)
    blog("align audio", item["id"], round(mean, 3), "offset",
         round(offset), "consistent", consistent)
    return mean, offset, consistent


def _transcript_word_proof(item, offset, clip_text, transcript, deadline_left):
    """Primary proof: transcribe candidate window, match word-by-word."""
    clip_words = textnorm.words(transcript or clip_text or "")
    if offset is None or len(clip_words) < 8 or deadline_left() < 60:
        return None
    dur = min(180, max(30, len(clip_words) / 2.2))
    got = run_stage(["candidate_transcript", item["url"],
                     str(offset), str(dur)], timeout=300) or {}
    cand_words = textnorm.words(got.get("text") or "")
    if len(cand_words) < 8:
        return None
    # longest common word run + coverage (word-by-word)
    cand_set = set(cand_words)
    cover = sum(1 for w in clip_words if w in cand_set) / len(clip_words)
    best = cur = 0
    cand_str = " " + " ".join(cand_words) + " "
    for i in range(len(clip_words)):
        for j in range(i + 4, min(len(clip_words), i + 25) + 1):
            if " " + " ".join(clip_words[i:j]) + " " in cand_str:
                best = max(best, j - i)
    # ordered sequence coverage: scattered/repeated words are not identity
    dp=[0]*(len(cand_words)+1)
    for w in clip_words:
        prev=0
        for j,cw in enumerate(cand_words,1):
            cur=dp[j]
            dp[j]=prev+1 if w==cw else max(dp[j],dp[j-1])
            prev=cur
    seq=dp[-1]/max(1,len(clip_words))
    blog("transcript proof", item["id"], round(cover, 2), best, round(seq,2))
    if cover >= 0.55 and best >= 5 and seq >= 0.35:
        return {"item": item, "offset": offset,
                "strength": 180 + int(100 * cover) + best,
                "method": "transcript"}
    return None


def _prove_item(item, clip_segments, clip_text, transcript,
                clip_feats, deadline_left, audio=True, captions=True,
                weak_out=None, submitted_url=None,
                require_audio_identity=False):
    """Prove/disprove one candidate recitation for this clip.
    -> dict(item, offset, strength, method) or None if unproved.
    require_audio_identity (clip identification): caption/transcript
    text proof alone NEVER proves whose recording this is - Qur'an
    text is identical across reciters (Basil clip D-iGNdfGpLM was
    caption-proved into an Ebada item, fresh sample 2026-12-30).
    Text proof then only nominates the candidate/minute; the audio
    fingerprint gates below (unchanged) must corroborate identity.
    Text-search callers keep caption proof (no reciter claim)."""
    if _is_submitted(item, submitted_url):
        blog("prove rejected submitted itself", item.get("id"))
        return None
    best = None
    best_match = None
    # 1) timed captions phrase match (cheap, exact mm:ss)
    if captions and item.get("id") not in COMPILATION_IDS \
            and (clip_text or transcript) and deadline_left() > 25:
        cap = run_stage(["captions", item["url"]], timeout=45) or {}
        if cap.get("duration"):
            item["duration"] = int(cap["duration"])
        segments = [tuple(x) for x in cap.get("segments") or []]
        if segments:
            if item["id"] in BY_ID:
                try:
                    n = catalog_index.index_caption_segments(
                        BY_ID[item["id"]], segments,
                        cap.get("caption_lang") or "ar")
                    if n:
                        blog("captions indexed on demand", item["id"], n)
                except Exception as e:
                    blog("caption index failed", item["id"],
                         type(e).__name__)
            sources = [clip_segments or clip_text]
            if transcript and transcript != clip_text:
                sources.append(transcript)
            for clip_src in sources:
                if not clip_src:
                    continue
                m = catalog_index.match_timed_segments(clip_src, segments)
                blog("prove captions", item["id"], m["exact_windows"],
                     m["longest_run"], m["fuzzy_windows"],
                     None if m["offset"] is None else round(m["offset"]))
                if weak_out is not None:
                    weak_out.append((m["strength"], item, m))
                if _strong_caption_match(m) and m["offset"] is not None:
                    cand = {"item": item, "offset": m["offset"],
                            "strength": 100 + m["strength"],
                            "method": "captions"}
                    if best is None or cand["strength"] > best["strength"]:
                        best = cand
                        best_match = m
                    break
    caption_conflict = False
    if best:
        conflicts = []
        if best_match and best_match.get("offset_ambiguous"):
            conflicts.append(("repeated-clusters",
                              [(round(c["offset"]),
                                c["exact_windows"]) for c in
                               best_match.get("offset_clusters") or []]))
        _hint = item.get("hint_offset")
        if _hint is not None and abs(float(_hint) - best["offset"]) > 45:
            conflicts.append(("hint", round(float(_hint))))
        _fp_off = item.get("fp_offset")
        if _fp_off is not None and (item.get("fp_mean") or 0) >= 0.42 \
                and abs(float(_fp_off) - best["offset"]) > 45:
            conflicts.append(("fingerprint", round(float(_fp_off))))
        if not conflicts:
            if not require_audio_identity:
                return best
            blog("caption text proof is not reciter identity",
                 item["id"], round(best["offset"]),
                 "audio corroboration required")
            if not audio:
                return None
            # fall through to audio alignment; best kept only as
            # the nominated candidate/minute, never returned alone
        # caption sequence matches a repeated passage: its minute
        # is NOT proved (elaraby 747 vs 7120, 2026-12-28). Resolve
        # by audio alignment first, then hint transcript proof.
        caption_conflict = True
        blog("caption minute not asserted", item["id"],
             round(best["offset"]), conflicts)
        if not audio:
            return None
    # Weak exact but strong ordered fuzzy caption sequence
    # (poem intro: exact=1 run=11 fuzzy=7 @30 in both true
    # lessons, maqrami KdY2ZR6JJmg): caption alone does not
    # prove, so transcribe the candidate window at that minute
    # and apply the unchanged word-by-word proof gates.
    _weak_m = item.get("_weak_caption_match")
    if best is None and audio and _weak_m and \
            _weak_m.get("fuzzy_windows", 0) >= 5 and \
            _weak_m.get("longest_run", 0) >= 9 and \
            _weak_m.get("offset") is not None and \
            not _weak_m.get("offset_ambiguous") and \
            deadline_left() > 60:
        _wo = float(_weak_m["offset"])
        _hint0 = item.get("hint_offset")
        _fp0 = item.get("fp_offset")
        if not (_hint0 is not None and abs(float(_hint0) - _wo) > 45) \
                and not (_fp0 is not None
                         and (item.get("fp_mean") or 0) >= 0.42
                         and abs(float(_fp0) - _wo) > 45):
            blog("transcript proof at weak caption minute",
                 item["id"], round(_wo),
                 _weak_m.get("fuzzy_windows"),
                 _weak_m.get("longest_run"))
            tp = _transcript_word_proof(item, _wo, clip_text,
                                        transcript, deadline_left)
            if tp and not require_audio_identity:
                return tp
            if tp:
                blog("transcript text proof is not reciter identity",
                     item["id"], "audio corroboration required")
    # 1b) faqieh hint: transcribe candidate window at the hinted
    # minute, match word-by-word (ordered sequence, unchanged gates)
    hint = item.get("hint_offset")
    if hint is not None and audio and not caption_conflict \
            and deadline_left() > 60:
        tp = _transcript_word_proof(item, float(hint), clip_text,
                                    transcript, deadline_left)
        if tp and not require_audio_identity:
            return tp
        if tp:
            blog("transcript text proof is not reciter identity",
                 item["id"], "audio corroboration required")
    # 2) audio fingerprint alignment (downloads full recitation once)
    if audio and clip_feats is not None:
        aligned = _align_audio_to_item(item, clip_feats, deadline_left)
        if aligned:
            mean, offset, consistent = aligned
            _PROVE_SCORES.append({"id": item["id"],
                "url": item.get("url"), "mean": mean,
                "consistent": consistent, "offset": offset})
            if mean >= 0.70 or (mean >= 0.62 and consistent >= 4):
                return {"item": item, "offset": offset,
                        "strength": 100 + mean * 100,
                        "method": "fingerprint"}
            blog("audio proof rejected weak", item["id"], round(mean,3), consistent)

            # Montage/loop composite (TZMpYPzKlnE pattern,
            # 2026-12-30): whole-clip align dilutes on a reordered
            # clip while the catalog scan cluster is strong by the
            # align_acceptable standard and the caption sequence
            # independently agrees on the same item/minute. Minute
            # anchors on the opening head alignment when it differs.
            _fpm = item.get("fp_mean") or 0
            _fpc = item.get("fp_consistent") or 0
            _fpo = item.get("fp_offset")
            _wm2 = item.get("_weak_caption_match") or {}
            if _fpo is not None and ((_fpm >= 0.72 and _fpc >= 3)
                    or (_fpm >= 0.75 and _fpc >= 2)) \
                    and _wm2.get("exact_windows", 0) >= 3 \
                    and _wm2.get("longest_run", 0) >= 9 \
                    and _wm2.get("fuzzy_windows", 0) >= 8 \
                    and not _wm2.get("offset_ambiguous") \
                    and _wm2.get("offset") is not None \
                    and abs(float(_wm2["offset"]) - float(_fpo)) <= 45:
                _minute = float(_fpo)
                try:
                    if clip_feats is not None and len(clip_feats) > 300:
                        _ha = _align_audio_to_item(
                            item, clip_feats[:180], deadline_left)
                        if _ha and _ha[0] >= 0.60 and _ha[2] >= 2 \
                                and abs(float(_ha[1]) - _minute) > 45:
                            _minute = float(_ha[1])
                except Exception:
                    pass
                blog("montage composite proof", item["id"],
                     round(_minute), round(_fpm, 3), _fpc)
                return {"item": item, "offset": _minute,
                        "strength": 175, "method": "fingerprint"}
    if caption_conflict and item.get("hint_offset") is not None \
            and audio and deadline_left() > 60 \
            and not require_audio_identity:
        return _transcript_word_proof(
            item, float(item["hint_offset"]), clip_text, transcript,
            deadline_left)
    return None


def _dedupe_pool(pool):
    """Drop duplicate versions of same recitation (same title stems +
    near-equal duration), keeping longest — never offer both."""
    out=[]
    for item in pool:
        stems={textnorm.stem(w) for w in textnorm.content_words(item.get("title") or "")}
        dup=None
        for i,kept in enumerate(out):
            ks={textnorm.stem(w) for w in textnorm.content_words(kept.get("title") or "")}
            if stems and ks and len(stems&ks)/max(1,len(stems|ks))>=0.65:
                d1,d2=item.get("duration") or 0,kept.get("duration") or 0
                if d1 and d2 and min(d1,d2)/max(d1,d2)>=0.85:
                    dup=i;break
        if dup is None: out.append(item)
        elif (item.get("duration") or 0)>(out[dup].get("duration") or 0): out[dup]=item
    return out

def _candidate_pool(ranked, query_text, exclude_id=None, ext=(),
                    title_text="", linked_ids=(), fp_matches=(),
                    submitted_url=None):
    """Ordered candidate recitations to prove: strong evidence-ranked
    first, then rare-word (distinctive) catalog matches from the
    clip title and from its spoken words (separately: a long or
    translated caption text must not dilute the title's rare words
    — «كلام جميل عن الرزق» alone ranks «فابتغوا عند الله الرزق»
    first), then external hits. Deduped, max 8."""
    pool, seen = [], set()

    def add(item):
        if not item or item["id"] == exclude_id:
            return
        if _is_submitted(item, submitted_url):
            blog("pool rejected submitted itself", item.get("id"))
            return
        item = dict(item)  # never mutate shared catalog dicts
        if item["id"] in seen:
            # merge a later faqieh hint into the copy already in the
            # pool: dedupe used to drop the true recitation's hinted
            # minute, so proof time went to a wrong candidate
            # (rhxtMj9LxBQ, 2026-12-28)
            for _kept in pool:
                if _kept["id"] != item["id"]:
                    continue
                if item.get("hint_offset") is not None and \
                        _kept.get("hint_offset") is None:
                    _kept["hint_offset"] = item["hint_offset"]
                    _kept["hint_hits"] = item.get("hint_hits")
                if item.get("fp_offset") is not None and \
                        _kept.get("fp_offset") is None:
                    _kept["fp_offset"] = item["fp_offset"]
                    _kept["fp_mean"] = item.get("fp_mean")
                    _kept["fp_consistent"] = item.get("fp_consistent")
                if item.get("standalone_official"):
                    _kept["standalone_official"] = True
            return
        seen.add(item["id"]); pool.append(item)

    # explicit source link in description/comments: prove it first
    for lid in linked_ids or ():
        if lid in BY_ID:
            add(BY_ID[lid])
        elif lid != exclude_id:
            add({"id": lid, "title": "التلاوة الكاملة (رابط المصدر)",
                 "url": f"https://www.youtube.com/watch?v={lid}",
                 "duration": 0, "external": True, "source": "يوتيوب",
                 "linked": True})
    for c in (ranked or [])[:3]:
        if c.score >= 15:
            add(c.item)
    # fingerprint recall floor (audit 2026-12-28): a weak-but-top
    # fingerprint match (<0.42 evidence floor, e.g. speed/noise)
    # still enters the prove pool for transcript/caption proof;
    # it earns no score and cannot assert by itself
    for _m in (fp_matches or ())[:5]:
        if _m[0] >= 0.30:
            add(dict(_m[2], fp_offset=_m[3], fp_mean=_m[0],
                     fp_consistent=_m[4] if len(_m) > 4 else 0))
    title_cands = catalog_index.distinctive_keyword_candidates(
        title_text, limit=4) if title_text else []
    spoken_cands = catalog_index.distinctive_keyword_candidates(
        query_text, limit=8) if query_text else []
    for i in range(max(len(title_cands), len(spoken_cands))):
        if i < len(title_cands):
            add(BY_ID.get(title_cands[i][0]))
        if i < len(spoken_cands):
            add(BY_ID.get(spoken_cands[i][0]))
    # topic-title candidates: spoken topic words (صلاة/دعاء/ذكر…)
    # naming a full recitation's title — the Fahem series etc. must enter
    # the pool even when distinctive keywords are weak
    try:
        import textnorm as _tn
        stems = {_tn.stem(w) for w in _tn.content_words(
            (title_text or "") + " " + (query_text or ""))}
        topic = []
        for item in CATALOG:
            if item.get("duration", 0) < FULL_MIN:
                continue
            t_stems = {_tn.stem(w) for w in _tn.content_words(item["title"])}
            hits = len(stems & t_stems)
            if hits:
                topic.append((-hits, -item["duration"], item))
        for _h, _d, item in sorted(topic, key=lambda x: (x[0], x[1]))[:4]:
            add(item)
    except Exception:
        pass
    for f in ext or ():
        if f.get("catalog_id"):
            _it = BY_ID.get(f["catalog_id"])
            if _it is not None and f.get("standalone_official"):
                _it = dict(_it, standalone_official=True)
            if _it is not None and f.get("hint_offset") is not None:
                # keep the faqieh minute hint on the catalog copy:
                # dropping it meant the true recitation entered the pool
                # with no offset to prove at (aJlsYXgdG4M, 2026-12-28)
                _it = dict(_it, hint_offset=f["hint_offset"],
                           hint_hits=f.get("hits"))
            add(_it)
        elif f.get("url"):
            add({"id": f.get("id") or f["url"], "title": f["title"],
                 "url": f["url"], "duration": f.get("duration") or 0,
                 "external": True, "source": f.get("source") or "يوتيوب",
                 "standalone_official":
                     bool(f.get("standalone_official")),
                 "hint_offset": f.get("hint_offset"),
                 "hint_hits": f.get("hits")})
    if ext:
        ext_urls = {f.get("url") for f in ext if f.get("url")}
        ext_ids = {f.get("catalog_id") for f in ext
                    if f.get("catalog_id")}
        front = [i for i in pool
                 if (i.get("url") in ext_urls or i["id"] in ext_ids)
                 and (i["id"] in BY_ID
                      or (i.get("duration") or 0) >= FULL_MIN
                      or i.get("standalone_official"))]
        rest = [i for i in pool if i not in front]
        pool = front + rest
    return _dedupe_pool(pool)[:10]


def _prove_pool(pool, clip_segments, clip_text, transcript,
                clip_feats, deadline_left, max_prove=10,
                submitted_url=None, require_audio_identity=False):
    """Prove candidates. -> ('assert', proved) |
    ('choices', [proved, proved]) | (None, []).

    Linked/hinted candidates first (faqieh minute proved by
    listening), then timed-caption phrase proof for the pool head
    IN PARALLEL (each candidate fetches timed captions in a
    subprocess, ~7-13s; sequential proof of 6 candidates was the
    main hard-case time sink, 60-160s totals, 2026-12-28), then
    full-audio fingerprint alignment for the most caption-promising
    candidates. A candidate is proved once per mode: re-proving the
    hinted candidate in later passes wasted a caption fetch and
    appended a duplicate proved entry, so the margin was measured
    against itself. Thresholds / ordered-sequence proof unchanged;
    parallel results merge back in pool order."""
    pool = [i for i in (pool or ())
            if not _is_submitted(i, submitted_url)]
    proved, weak = [], []
    captions_done, audio_done = set(), set()
    _PROVE_SCORES.clear()

    def note(item, res):
        if not res:
            return
        if _is_submitted(item, submitted_url):
            blog("proved rejected submitted itself", item.get("id"))
            return
        if _is_short_external(item):
            blog("proved rejected short external copy",
                 item.get("id"), item.get("duration"))
            _PROVE_SCORES.append(
                {"id": item.get("id"), "url": item.get("url"),
                 "mean": 0, "consistent": 0, "offset": None,
                 "duration": item.get("duration"),
                 "short_copy": True})
            return
        # catalog recitation beats an external duplicate of the same
        # recording (same duration/offset) as the official answer
        if item["id"] in BY_ID:
            res["strength"] += 15
        for i, old in enumerate(proved):
            if old["item"]["id"] == item["id"]:
                if res["strength"] > old["strength"]:
                    proved[i] = res
                break
        else:
            proved.append(res)
        proved.sort(key=lambda r: -r["strength"])

    def clear():
        if not proved:
            return False
        second = proved[1]["strength"] if len(proved) > 1 else 0
        return proved[0]["strength"] >= 130 and \
            proved[0]["strength"] - second >= 25

    # linked/hinted first: explicit source link or faqieh minute
    # hint proved by listening before spending time on others
    for item in ([i for i in pool
                  if i.get("linked")
                  or i.get("hint_offset") is not None][:3]
                 if True else []):
        if deadline_left() < 45:
            break
        captions_done.add(item["id"]); audio_done.add(item["id"])
        note(item, _prove_item(item, clip_segments, clip_text,
                               transcript, clip_feats, deadline_left,
                               audio=True, captions=True,
                               weak_out=weak,
                               submitted_url=submitted_url,
                               require_audio_identity=require_audio_identity))
        if proved and proved[0]["strength"] >= 200:
            return "assert", [proved[0]]
        if clear():
            return "assert", [proved[0]]
    # caption pass, parallel; no early break: check every
    # candidate's captions before asserting — a weak early proof
    # must not beat a far stronger later/external one
    todo = [i for i in pool[:min(max_prove, 6)]
            if i["id"] not in captions_done]
    if todo and deadline_left() >= 35:
        _dl = getattr(_CAPTURE, "job_deadline", None)
        def _cap(item):
            _CAPTURE.job_deadline = _dl
            w = []
            try:
                res = _prove_item(item, clip_segments, clip_text,
                                  transcript, clip_feats, deadline_left,
                                  audio=False, weak_out=w,
                                  submitted_url=submitted_url,
                                  require_audio_identity=require_audio_identity)
            except Exception as e:
                blog("prove captions failed", item["id"],
                     type(e).__name__)
                res = None
            return item, res, w
        with ThreadPoolExecutor(max_workers=min(3, len(todo))) as ex:
            results = list(ex.map(_cap, todo))
        for item, res, w in results:  # pool order, deterministic
            captions_done.add(item["id"])
            weak.extend(w)
            note(item, res)
    # repeated ordered sequence across pool recitations?
    _seq_rivals = []
    if proved and proved[0].get("method") == "captions":
        _seen_seq = {proved[0]["item"]["id"]}
        _pool_pos = {i["id"]: n for n, i in enumerate(pool)}
        for _st, _it, *_m in sorted(
                weak, key=lambda t: _pool_pos.get(t[1]["id"], 99)):
            if not _m or _it["id"] in _seen_seq:
                continue
            _mm = _m[0]
            if _mm.get("fuzzy_windows", 0) >= 5 and \
                    _mm.get("longest_run", 0) >= 9 and \
                    _mm.get("offset") is not None and \
                    not _mm.get("offset_ambiguous"):
                _seen_seq.add(_it["id"])
                _seq_rivals.append(_it)
    repeat_sequence = len(_seq_rivals) >= 2
    if repeat_sequence:
        blog("caption sequence repeated across pool",
             proved[0]["item"]["id"],
             [i["id"] for i in _seq_rivals[:4]])
        # minute in each candidate = ordered caption sequence +
        # agreeing audio windows at the same offset; identity
        # across repeated-sequence recitations stays ambiguous
        for _st, _it, *_m in weak:
            if _m and "_weak_caption_match" not in _it:
                _it["_weak_caption_match"] = _m[0]
        _verified = []
        for _it in [proved[0]["item"]] + _seq_rivals[:3]:
            _wm = _it.get("_weak_caption_match") or {}
            _cap_off = _wm.get("offset")
            if _cap_off is None and _it["id"] == proved[0]["item"]["id"]:
                _cap_off = proved[0]["offset"]
            if _cap_off is None:
                continue
            _al = _align_audio_to_item(_it, clip_feats,
                                       deadline_left) \
                if clip_feats is not None else None
            if _al and _al[0] >= 0.30 and _al[2] >= 3 and \
                    abs(_al[1] - _cap_off) <= 20:
                _verified.append(
                    {"item": _it, "offset": _cap_off,
                     "strength": 150, "method": "captions+audio"})
        _verified.sort(key=lambda r: _pool_pos.get(r["item"]["id"], 99))
        blog("repeated sequence verified",
             [(r["item"]["id"], round(r["offset"]))
              for r in _verified])
        if len(_verified) >= 2:
            return "choices", _verified[:3]
        if len(_verified) == 1:
            return "assert", _verified
        # none verified by audio: caption minute unproved, demote
        proved = [r for r in proved
                  if r.get("method") != "captions"]
        repeat_sequence = False
    if clip_feats is not None and pool and (not clear() or repeat_sequence):
        # audio alignment (full-recitation downloads) goes to the most
        # caption-promising candidates first, pool head included
        weak.sort(key=lambda t: -t[0])
        for _st, _it, *_m in weak:
            if _m and "_weak_caption_match" not in _it:
                _it["_weak_caption_match"] = _m[0]
        audio_pool, seen_ids = [], set()
        _audio_order = ([proved[0]["item"]] + _seq_rivals[:3]
                        if repeat_sequence and proved else []) \
            + pool[:6] + [t[1] for t in weak]
        for item in _audio_order:
            if item["id"] not in seen_ids and \
                    item["id"] not in audio_done:
                seen_ids.add(item["id"])
                audio_pool.append(item)
        for item in audio_pool[:max(3, min(max_prove, 6))]:
            if deadline_left() < 45:
                break
            audio_done.add(item["id"])
            note(item, _prove_item(item, clip_segments, clip_text,
                                   transcript, clip_feats, deadline_left,
                                   audio=True, captions=False,
                                   submitted_url=submitted_url,
                                   require_audio_identity=require_audio_identity))
            if repeat_sequence and len(proved) >= 2:
                break
            if clear() and not repeat_sequence:
                break
    # weak caption-only proof (e.g. exact=3/run=5, strength 155)
    # is a repeated passage, not identity: keep searching external
    proved = [r for r in proved
              if not (r.get("method") == "captions"
                      and r["strength"] < 170)]
    if not proved:
        return None, []
    proved.sort(key=lambda r: -r["strength"])
    second = proved[1]["strength"] if len(proved) > 1 else 0
    if repeat_sequence and len(proved) >= 2:
        return "choices", proved[:3]
    if len(proved) == 1 or proved[0]["strength"] - second >= 25:
        return "assert", [proved[0]]
    return "choices", proved[:3]

# Other reciters/sheikhs: same surah, many voices — an external
# item naming one of these is never attributed to Mohamed Ebada.
_OTHER_SHEIKH_PATTERNS = (
    'عبد المنعم', 'عبدالمنعم', 'أحمد العربي', 'احمد العربي', 'باسل مؤنس',
    'محمد المقرمي', 'المقرمي', 'ماهر المعيقلي', 'مشاري راشد العفاسي',
    'مشاري العفاسي', 'عبد الرحمن السديس', 'سعود الشريم', 'سعد الغامدي',
    'محمد صديق المنشاوي', 'عبد الباسط عبد الصمد', 'محمود خليل الحصري',
    'إسلام صبحي', 'ياسر الدوسري', 'ناصر القطامي', 'رعد الكردي',
    'خالد الجليل', 'حسن صالح', 'وديع اليمني', 'محمد رفعت',
    'محمد خليل القارئ', 'عبد الله الجهني', 'بندر بليلة', 'صلاح بوخاطر')


def _mentions_other_sheikh(text):
    # hashtags join names with '_' which norm() keeps: split them
    nt = norm((text or "").replace("_", " "))
    return any(norm(p) in nt for p in _OTHER_SHEIKH_PATTERNS)


def _external_identity_ok(item):
    """Never attribute an external full recitation to this sheikh without
    identity evidence (round2 2026-12-28: another sheikh's clip with
    a description source link was caption-proved and asserted under
    this sheikh's name). Catalog and standalone-official items and
    external-search hits (verified at source) keep their path; a
    description-linked item must show this sheikh in its fetched
    title/uploader/description, and any external item explicitly
    naming another known sheikh is rejected."""
    if item.get("id") in BY_ID or item.get("standalone_official"):
        return True
    title = item.get("title") or ""
    if textnorm.mentions_sheikh(title):
        return True
    if _mentions_other_sheikh(title):
        blog("external identity rejected other sheikh in title",
             item.get("id"), title[:80])
        return False
    meta = {}
    if item.get("url"):
        try:
            meta = run_stage(["metadata", item["url"]], timeout=45) or {}
        except Exception:
            meta = {}
    mt = f"{meta.get('title') or ' '} {meta.get('uploader') or ' '}"
    if textnorm.mentions_sheikh(mt):
        if meta.get("title") and "رابط المصدر" in title:
            item["title"] = meta["title"]
        return True
    if _mentions_other_sheikh(mt):
        blog("external identity rejected other sheikh in metadata",
             item.get("id"), mt[:80])
        return False
    if item.get("linked"):
        if textnorm.mentions_sheikh(meta.get("description") or ""):
            if meta.get("title") and "رابط المصدر" in title:
                item["title"] = meta["title"]
            return True
        blog("external identity rejected linked without sheikh identity",
             item.get("id"), mt[:80])
        return False
    return True


def _send_proved(chat_id, proved_list, submitted_url=None):
    """Send a proved assert (single) or max-3 choices."""
    proved_list = [r for r in proved_list
                   if not _is_submitted(r["item"], submitted_url)
                   and not _is_short_external(r["item"])
                   and _external_identity_ok(r["item"])]
    if not proved_list:
        blog("send_proved: only self/short copy, not asserted")
        if submitted_url and submitted_url not in (
                getattr(_CAPTURE, "missing_logged_links", None) or set()):
            log_missing(submitted_url, chat_id, "unidentified_link",
                        [], submitted_url)
        send(chat_id,
             "🌿 سمعت المقطع وقارنته بالمرشحين، وما قدرتش أتحقق من "
             "التلاوة الكاملة بدقة كفاية، فمش هبعتلك المقطع نفسه على إنه "
             "التلاوة الكاملة.\n\nسجلت اللينك وهنراجعه ونضيف مصدره "
             "بإذن الله.")
        return
    if len(proved_list) == 1:
        res = proved_list[0]
        item = res["item"]
        if item["id"] in BY_ID:
            item = BY_ID[item["id"]]
            _prioritize_features(item["id"])
            send(chat_id, item_text(item, offset=res["offset"]),
                 item_buttons(item, offset=res["offset"]))
        else:
            send(chat_id,
                 f"🌿 التلاوة الكاملة ({item.get('source') or 'يوتيوب'}):\n\n"
                 f"{item['title']}\nالشيخ محمد عبادة\n"
                 f"⏱ المقطع بيبدأ عند {_ts(res['offset'])} منه\n\n"
                 f"🎧 التلاوة كاملة من هنا:\n"
                 f"{_ext_url_at(item['url'], res['offset'])}\n\n"
                 f"قناة الشيخ الرسمية:\n{CHANNEL}",
                 [("🎧 التلاوة الكاملة",
                   _ext_url_at(item['url'], res['offset'])),
                  ("🌿 قناة الشيخ الرسمية", CHANNEL)])
        return
    lines = ["🌿 أنا دوّرت كويس، وأقرب حاجة وصلتلها:"]
    btns = []
    for i, res in enumerate(proved_list[:3]):
        item = res["item"]
        label = "أنا برجح إنه يكون ده" if i == 0 else "أو ممكن يكون ده"
        if item["id"] in BY_ID:
            lines.append(f"\n{i+1}) {label}:\n"
                         f"{evidence.distinguishing(BY_ID[item['id']], res['offset'])}\n"
                         f"{item_link(BY_ID[item['id']], res['offset'])}")
            btns.append(("cb",
                         f"{i+1}) {textnorm.title_core(item['title'])[:48]}",
                         f"pick:{item['id']}"))
            CTX.setdefault(chat_id, {})["candidates"] = [
                {"id": r["item"]["id"], "offset": r["offset"]}
                for r in proved_list[:3] if r["item"]["id"] in BY_ID]
        else:
            lines.append(f"\n{i+1}) {label}:\n{item['title']} — "
                         f"⏱ المقطع بيبدأ عند {_ts(res['offset'])} منه\n"
                         + _ext_url_at(item['url'], res['offset']))
            btns.append((f"{i+1}) {item['title'][:42]}",
                         _ext_url_at(item['url'], res['offset'])))
    lines.append("\nاختار الرقم.")
    send(chat_id, "\n".join(lines), btns)


def _distinctive_phrases(clip_text, clip_title=""):
    """Spoken-phrase queries for external candidate search: windows
    of the clip's own words (opening / middle / ending), unquoted —
    exact quoted caption phrases return nothing from YouTube."""
    phrases = []
    words = textnorm.words(clip_text or "")
    if len(words) >= 5:
        for frac in (0.0, 0.45, 0.85):
            i = min(len(words) - 5, int(len(words) * frac))
            phrases.append(" ".join(words[i:i + 7]))
    if clip_title:
        phrases.append(clean_query(clip_title))
    seen, out = set(), []
    for ph in phrases:
        if ph and ph not in seen:
            seen.add(ph)
            out.append(ph)
    return out[:4]


def _identify(chat_id, url, beside, started):
    def left():
        return DEADLINE - (time.time() - started)

    exclude_id = None
    # catalog recitation link itself
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", url)
    clip_catalog_id = m.group(1) if m and m.group(1) in BY_ID else None

    ext_query = clean_query(beside)
    ext_thread, ext_holder = _external_async(ext_query)
    # Download in parallel with metadata: they were sequential and
    # metadata alone eats 7-20s live (Afifi slowness 2026-12-30);
    # the clip is needed for fingerprint proof in almost every
    # non-catalog case. Catalog-id links skip it (answered as-is).
    _dl_tmp = tempfile.mkdtemp(prefix="ebada-bot-",
                               dir=os.path.join(BASE, "tmp"))
    _dl_holder = {}
    _dl_deadline = getattr(_CAPTURE, "job_deadline", None)
    def _dl_run():
        _CAPTURE.job_deadline = _dl_deadline
        try:
            _dl_holder["dl"] = run_stage(
                ["download", url, _dl_tmp], timeout=120) or {}
        except Exception:
            _dl_holder["dl"] = {}
    _dl_thread = threading.Thread(target=_dl_run, daemon=True)
    if clip_catalog_id:
        _dl_holder["dl"] = {}
    else:
        _dl_thread.start()
    def _dl_discard():
        def _clean():
            _dl_thread.join(timeout=130)
            try:
                for _n in os.listdir(_dl_tmp):
                    os.remove(os.path.join(_dl_tmp, _n))
                os.rmdir(_dl_tmp)
            except Exception:
                pass
        threading.Thread(target=_clean, daemon=True).start()
    _stage(chat_id, 1)
    meta = run_stage(["metadata", url], timeout=90) or {}
    clip_title = (meta.get("title") or "").strip()
    if not ext_query:
        ext_query = clean_query(clip_title)
        ext_thread, ext_holder = _external_async(ext_query)
    blog("meta", url, clip_title[:80], "desc", len(meta.get("description") or ""),
         "comments", len(meta.get("comments") or ""),
         "captions", len(meta.get("clip_captions") or ""))
    # Explicit other-reciter gate: title/uploader naming another
    # known reciter/sheikh and NOT Mohamed Ebada (Basil clip
    # D-iGNdfGpLM, fresh sample 2026-12-30) must never be asserted
    # or offered as an Ebada recitation on verse-text/title proof.
    # Only a near-identical audio fingerprint (>=0.85, mislabelled
    # upload rescue) may override the named identity.
    _named_text = " ".join(x for x in (clip_title,
                                       meta.get("uploader") or "",
                                       beside) if x)
    other_reciter_named = _mentions_other_sheikh(_named_text) \
        and not textnorm.mentions_sheikh(_named_text)
    if other_reciter_named:
        blog("other reciter named in clip title/uploader",
             clip_title[:80])
    _cap_phrases = _distinctive_phrases(
        meta.get("clip_captions") or "", clip_title) \
        if meta.get("clip_captions") else []
    phrase_thread, phrase_holder = _phrase_async(_cap_phrases)
    if _cap_phrases:
        blog("phrase search started", _cap_phrases)
    # explicit full-episode link in description/comments may be a
    # non-catalog upload of a catalog recitation (P9: comments link
    # Wbtz6QYHrWQ = catalog ySde52PQ0OE «ماذا بعد رمضان؟» same
    # duration): map it to its catalog twin so it enters the prove
    # pool first and is proved by listening, never asserted on link
    meta["linked_twins"] = []
    for _lid in (meta.get("linked_ids") or [])[:2]:
        if _lid in BY_ID or _lid in url:
            continue
        _lm = run_stage(
            ["metadata", f"https://www.youtube.com/watch?v={_lid}"],
            timeout=60) or {}
        _lt = norm(textnorm.title_core(_lm.get("title") or ""))
        _ld = _lm.get("duration") or 0
        for _it in CATALOG:
            _ct = norm(textnorm.title_core(_it["title"]))
            if _lt and (_lt == _ct or _lt in _ct or _ct in _lt) \
                    and _ld and _it.get("duration") \
                    and abs(_ld - _it["duration"]) <= max(30, _ld * 0.05):
                meta["linked_twins"].append(_it["id"])
                blog("linked twin", _lid, "->", _it["id"])
                break
    # User sent a catalog item itself: every catalog entry is a
    # canonical full recitation (complete surah / excerpt /
    # compilation; shorts are excluded from the catalog), so answer
    # it as itself — never resolve it to a longer same-title item.
    if clip_catalog_id:
        item = BY_ID[clip_catalog_id]
        t = re.search(r"[?&]t=(\d+)", url)
        off = int(t.group(1)) if t else 0
        send(chat_id, item_text(item, offset=off),
             item_buttons(item, offset=off))
        _dl_discard()
        return

    # if we fell through with a catalog clip, it must resolve to a
    # DIFFERENT (full) recitation: exclude itself from all evidence
    if clip_catalog_id and exclude_id is None:
        exclude_id = clip_catalog_id
    ocr_text = ocr.ocr_url(meta.get("thumbnail") or "")
    clip_text = meta.get("clip_captions") or ""
    clip_segments = [tuple(x) for x in meta.get("caption_segments") or []]
    phrase_sources = []
    if meta.get("clip_captions"):
        phrase_sources.append(
            ("clip_captions",
             catalog_index.phrase_match(meta["clip_captions"])))
    title_for_phrase = beside or clip_title
    if title_for_phrase and len(textnorm.words(title_for_phrase)) >= 3:
        phrase_sources.append(
            ("title", catalog_index.phrase_match(title_for_phrase)))

    def evaluate(fingerprint=(), transcript="", extra_ocr="",
                 extra_meta=None):
        mm = extra_meta or meta
        by_id = BY_ID
        fp = fingerprint
        phrases = phrase_sources
        if exclude_id:
            by_id = {k: v for k, v in BY_ID.items() if k != exclude_id}
            fp = tuple(f for f in fingerprint if f[2]["id"] != exclude_id)
            phrases = [(src, [r for r in res if r["id"] != exclude_id])
                       for src, res in phrase_sources]
        return evidence.score_clip(
            by_id, clip_title=clip_title, beside=beside,
            description=mm.get("description") or "",
            comments_text=mm.get("comments") or "",
            ocr_text=(ocr_text + " " + extra_ocr).strip(),
            linked_ids=mm.get("linked_ids") or [],
            clip_duration=mm.get("duration"),
            fingerprint=fp, phrase_sources=phrases,
            transcript=transcript)

    ranked = evaluate()
    kind, picked = evidence.decide(ranked)
    blog("evidence-meta", kind,
         [(c.item["id"], round(c.score), c.reasons) for c in ranked[:3]])
    pending_assert = None
    if kind == "assert" and not other_reciter_named:
        c = picked[0]
        if c.offset is not None:
            _prioritize_features(c.item["id"])
            send(chat_id, item_text(c.item, offset=c.offset),
                 item_buttons(c.item, offset=c.offset))
            _dl_discard()
            return
        # identified, but timestamp rule: locate mm:ss in the audio
        # before answering (fingerprint / transcript phrase below)
        pending_assert = c

    # download + fingerprint + frame OCR + whisper (whisper only
    # when the clip has no usable captions of its own: accurate clip
    # captions make a 2-minute whisper pass redundant, and the saved
    # time funds on-demand candidate alignment below)
    _stage(chat_id, 2)
    tmp = _dl_tmp
    transcript = ""
    clip_feats = None
    matches = []
    try:
        _dl_thread.join(timeout=max(5, min(120, left() - 60)))
        dl = _dl_holder.get("dl") or {}
        clip_path = dl.get("path") or ""
        blog("download", url, bool(clip_path))
        if clip_path and os.path.exists(clip_path):
            _stage(chat_id, 3)
            try:
                clip_feats = _clip_feats(clip_path)
                # meta already asserted identity, only minute missing:
                # targeted align vs that item first (~1 item) instead
                # of whole-catalog scan; weak -> full scan as before
                if pending_assert is not None and clip_feats is not None:
                    _al = _align_audio_to_item(pending_assert.item,
                                               clip_feats, left)
                    if _al and _al[0] >= 0.75 and _al[2] >= 2:
                        matches = [(_al[0], _al[0], pending_assert.item,
                                    _al[1], _al[2])]
                        blog("pending targeted align assert",
                             pending_assert.item["id"], round(_al[0], 3),
                             round(_al[1]))
                        _prioritize_features(pending_assert.item["id"])
                        send(chat_id,
                             item_text(pending_assert.item, offset=_al[1]),
                             item_buttons(pending_assert.item,
                                          offset=_al[1]))
                        return
                matches = fingerprint_match_feats(clip_feats)
            except Exception as e:
                blog("fingerprint failed:", type(e).__name__)
                matches = []
            if matches:
                blog("fingerprint top", round(matches[0][0], 3),
                     matches[0][2]["id"], "offset", round(matches[0][3]),
                     "features", len(FEATURE_IDS), "of", len(CATALOG))
            # decisive fingerprint alone: answer now, skip OCR/whisper
            if matches and matches[0][0] >= 0.60 \
                    and (not other_reciter_named
                         or matches[0][0] >= 0.85):
                ranked_fp = evaluate(fingerprint=matches,
                                     transcript=clip_text)
                kind_fp, picked_fp = evidence.decide(ranked_fp)
                if kind_fp == "assert" and picked_fp[0].offset is not None:
                    c = picked_fp[0]
                    blog("evidence-fingerprint assert", c.item["id"],
                         round(c.score), round(c.offset))
                    _prioritize_features(c.item["id"])
                    send(chat_id, item_text(c.item, offset=c.offset),
                         item_buttons(c.item, offset=c.offset))
                    return
        if other_reciter_named:
            # named identity stands: no Ebada assert/choices on
            # verse text, title words or weak fingerprint
            log_missing(url, chat_id, "other_reciter_named", [], url)
            send(chat_id,
                 "🌿 سمعت المقطع وقارنته بتلاوات الشيخ محمد عبادة، "
                 "وما قدرتش أتحقق إنه بصوته، فمش هبعتلك تلاوة على "
                 "إنها منه وأنا مش متأكد.\n\n"
                 "سجلت اللينك وهنراجعه بإذن الله.\n\n"
                 f"قناة الشيخ الرسمية:\n{CHANNEL}",
                 [("🌿 قناة الشيخ الرسمية", CHANNEL)])
            return
        if clip_path and os.path.exists(clip_path):
            frame_ocr = ocr.ocr_frames(clip_path, meta.get("duration")) \
                if left() > 200 else ""
            if len(clip_text) >= 600 and (meta.get("duration") or 0) > 90:
                # long clip with its own captions: whisper redundant.
                # Short clips still get whisper: their captions are
                # sometimes a formal translation, not the spoken
                # words («كلام جميل عن الرزق» captions vs dialect
                # audio), and whisper is cheap at <=90s.
                transcript = clip_text
                blog("whisper skipped: clip captions", len(clip_text))
            elif len(matches) >= 2 and matches[0][0] >= 0.85 \
                    and matches[1][0] >= 0.85:
                # fingerprint twins: identical words, whisper cannot
                # distinguish them and must not eat the cap before
                # the choices/proof stage (round4 ebada-ext-ig)
                transcript = clip_text
                blog("whisper skipped: fingerprint twins",
                     round(matches[0][0], 3), round(matches[1][0], 3))
            elif left() > 70:
                tr = run_stage(["transcribe", clip_path],
                               timeout=max(45, min(300, left() - 150))) or {}
                transcript = tr.get("text") or ""
                if transcript:
                    phrase_sources.append(
                        ("transcript",
                         catalog_index.phrase_match(transcript)))
            CTX.setdefault(chat_id, {})["clip"] = {
                "url": url, "feats": clip_feats,
                "transcript": transcript, "clip_text": clip_text,
                "segments": clip_segments}
            ranked = evaluate(fingerprint=matches, transcript=transcript,
                              extra_ocr=frame_ocr)
            kind, picked = evidence.decide(ranked)
            blog("evidence-audio", kind,
                 [(c.item["id"], round(c.score), c.reasons)
                  for c in ranked[:3]], "transcript", transcript[:100])
            if kind == "assert":
                c = picked[0]
                if c.offset is None:
                    c.offset = _offset_for(c.item["id"], matches,
                                           phrase_sources, transcript)
                if c.offset is None:
                    # identified but no measured timestamp yet: align
                    # against this recitation itself (captions, then full
                    # audio fingerprint) before answering
                    proved = _prove_item(c.item, clip_segments, clip_text,
                                         transcript, clip_feats, left,
                                         submitted_url=url)
                    if proved:
                        c.offset = proved["offset"]
                _prioritize_features(c.item["id"])
                send(chat_id, item_text(c.item, offset=c.offset),
                     item_buttons(c.item, offset=c.offset))
                return
            if pending_assert is not None:
                # decisive title/description evidence stands; audio
                # only had to supply the timestamp
                off = _offset_for(pending_assert.item["id"], matches,
                                  phrase_sources, transcript)
                if off is None:
                    proved = _prove_item(pending_assert.item,
                                         clip_segments, clip_text,
                                         transcript, clip_feats, left,
                                         submitted_url=url)
                    if proved:
                        off = proved["offset"]
                _prioritize_features(pending_assert.item["id"])
                send(chat_id,
                     item_text(pending_assert.item, offset=off),
                     item_buttons(pending_assert.item, offset=off))
                return
    finally:
        try:
            for name in os.listdir(tmp):
                os.remove(os.path.join(tmp, name))
            os.rmdir(tmp)
        except Exception:
            pass

    if pending_assert is not None:
        off = _offset_for(pending_assert.item["id"], (),
                          phrase_sources, transcript)
        if off is None and (clip_text or transcript):
            proved = _prove_item(pending_assert.item, clip_segments,
                                 clip_text, transcript, clip_feats, left,
                                 submitted_url=url)
            if proved:
                off = proved["offset"]
        _prioritize_features(pending_assert.item["id"])
        send(chat_id, item_text(pending_assert.item, offset=off),
             item_buttons(pending_assert.item, offset=off))
        return

    # On-demand candidate proof: renamed clips and weak hits are
    # proved against candidate recitations (timed-caption phrase match,
    # then full-audio fingerprint alignment) instead of being
    # asserted on title words or given up on. Pool = evidence-ranked
    # + rare-word catalog matches from the clip's spoken words.
    _tried_ids = set()
    spoken = " ".join(x for x in (clip_title, beside, clip_text,
                                  transcript) if x)
    # phrase/faqieh + external title search ran in parallel from
    # metadata: take them into the FIRST prove pool with bounded
    # joins, instead of after it fails (aJlsYXgdG4M, 2026-12-28)
    ext_thread.join(timeout=max(0, min(45, left() - 150)))
    _ext_early = ext_holder.get("ext") or []
    _phrase_early = []
    if _cap_phrases:
        phrase_thread.join(timeout=max(0, min(60, left() - 120)))
        _phrase_early = phrase_holder.get("ext") or []
        blog("phrase external early",
             [(f.get("id"), f.get("catalog_id"),
               f.get("hint_offset")) for f in _phrase_early])

    if spoken and left() > 25:
        _stage(chat_id, 4)
        pool = _candidate_pool(ranked, spoken, exclude_id=exclude_id,
                               ext=_ext_early + _phrase_early,
                               fp_matches=matches,
                               title_text=clip_title + " " + beside,
                linked_ids=[x for x in (meta.get("linked_ids") or []) if x not in url] + (meta.get("linked_twins") or []),
                               submitted_url=url)
        blog("prove pool", [i["id"] for i in pool])
        _tried_ids = {i["id"] for i in pool}
        verdict, proved = _prove_pool(pool, clip_segments, clip_text,
                                      transcript, clip_feats, left,
                                      submitted_url=url,
                                      require_audio_identity=True)
        if verdict:
            blog("proved", verdict,
                 [(r["item"]["id"], round(r["offset"]), r["method"])
                  for r in proved])
            _send_proved(chat_id, proved, submitted_url=url)
            return

    # External spoken-phrase candidates (recitation may not be in the
    # catalog): unquoted distinctive phrases, candidates proved the
    # same way before anything is asserted.
    if (clip_text or transcript) and left() > 25:
        phrases = _distinctive_phrases(clip_text or transcript,
                                       clip_title)
        if phrases == _cap_phrases:
            phrase_thread.join(timeout=max(0, min(150, left())))
            ext_phrase = phrase_holder.get("ext") or []
        else:
            ext_phrase = run_stage(
                ["phrase_search", json.dumps(phrases)],
                timeout=120) or []
        blog("phrase external", phrases,
             [(f.get("id"), f.get("catalog_id")) for f in ext_phrase])
        pool = _candidate_pool([], spoken, exclude_id=exclude_id,
                               fp_matches=matches,
                               ext=[f for f in ext_phrase
                                    if f.get("url") != url],
                               submitted_url=url)
        pool = [i for i in pool if i["id"] not in _tried_ids]
        if pool:
            verdict, proved = _prove_pool(pool, clip_segments, clip_text,
                                          transcript, clip_feats, left,
                                          max_prove=4, submitted_url=url,
                                          require_audio_identity=True)
            if verdict:
                blog("proved external", verdict,
                     [(r["item"]["id"], round(r["offset"]), r["method"])
                      for r in proved])
                _send_proved(chat_id, proved, submitted_url=url)
                return

    # exact-title external search (all platforms, verified) — before
    # ever asking the user to choose between generic options
    query = ext_query or clean_query(beside or clip_title)
    if query and left() > 40:
        _stage(chat_id, 4)
        # external search has been running in parallel from the start
        ext_thread.join(timeout=max(0, min(180, left())))
        ext = ext_holder.get("ext") or []
        blog("external", query, [(f.get("title", "")[:50], f.get("source"),
                                  f.get("exact"), f.get("catalog_id"))
                                 for f in ext])
        if ext:
            # A weak/non-exact external hit is NOT asserted on title
            # words alone («كلام جميل عن الرزق» -> score-40 recitation
            # with no timestamp): prove it by alignment first, which
            # also measures the mm:ss. Exact-title hits keep the
            # established path, with alignment for the timestamp.
            pool = _candidate_pool([], "", exclude_id=exclude_id,
                                   ext=[f for f in ext
                                        if f.get("url") != url],
                                   submitted_url=url)
            if pool and left() > 25:
                verdict, proved = _prove_pool(
                    pool, clip_segments, clip_text, transcript,
                    clip_feats, left, max_prove=8, submitted_url=url,
                    require_audio_identity=True)
                if verdict:
                    blog("proved title-external", verdict,
                         [(r["item"]["id"], round(r["offset"]),
                           r["method"]) for r in proved])
                    _send_proved(chat_id, proved, submitted_url=url)
                    return
            top = ext[0]
            if top.get("exact") or (top.get("score") or 0) >= 60:
                if reply_external(chat_id, ext, query, link=url,
                                  clip_feats=clip_feats,
                                  transcript=transcript,
                                  clip_text=clip_text,
                                  clip_segments=clip_segments, proof_done=True):
                    return
            else:
                blog("external weak hit not asserted unproved",
                     top.get("title", "")[:60], top.get("score"))
                log_missing(query, chat_id, "external_unproved", ext,
                            link=url)

    if kind == "choices":
        reply_choices(chat_id, picked, link=url)
        return
    log_missing(query or url, chat_id, "unidentified_link", link=url)
    _tg_no_audio = ("t.me/" in url or "telegram.me/" in url) and not transcript and not clip_text
    send(chat_id,
         ("🌿 ما قدرتش أنزّل المقطع نفسه من تيليجرام، فمش هخمن مصدره. ابعته كملف مضغوط أقل من ٢٠ ميجا، أو ابعت لينكه من يوتيوب/فيسبوك، وأنا أجيبلك الكاملة والدقيقة بإذن الله.\n\nسجلت اللينك وهنراجعه.\n\n"
          if _tg_no_audio else
          "🌿 سمعت المقطع ودوّرت بعنوانه وكلماته، وما قدرتش أحدد التلاوة "
          "بدقة كفاية، ومش هبعتلك حاجة مش متأكد منها.\n\n"
          "سجلت اللينك وهنراجعه ونضيف مصدره بإذن الله.\n\n") +
         f"قناة الشيخ الرسمية:\n{CHANNEL}",
         [("🌿 قناة الشيخ الرسمية", CHANNEL)])


# ---------------- hard overall deadline (2026-12-28) ----------------
# Heavy work runs in a capped worker subprocess. The worker never
# sends a final answer: send() only captures payloads, progress
# edits are recorded to a file and replayed by the parent through
# the real (or fake, in tests) api. The parent kills the worker's
# whole descendant tree at deadline-FINAL_RESERVE, logs the request
# if needed, and sends exactly one final reply inside the reserve.
# A thread cannot be killed, so this is the only cap that holds
# under load / in-process CPU stages. Proof gates are unchanged;
# the worker simply gets DEADLINE-FINAL_RESERVE of work time.
FINAL_RESERVE = 15
_WORKER_MODE = False
_WORKER_PROGRESS = None
_WORKER_MID = [0]


def _ensure_job_deadline():
    """Full (not work) deadline for this job. submit() sets it fresh
    per message; a direct call gets now+DEADLINE. The fresh flag is
    consumed once so a stale deadline from a previous job in the
    same thread is never reused."""
    dl = getattr(_CAPTURE, "job_deadline", None)
    if dl and getattr(_CAPTURE, "deadline_fresh", False):
        _CAPTURE.deadline_fresh = False
        _CAPTURE.deadline_was_fresh = True
        return dl
    dl = time.time() + DEADLINE
    _CAPTURE.job_deadline = dl
    _CAPTURE.deadline_fresh = False
    _CAPTURE.deadline_was_fresh = False
    # direct call (no submit ack): a progress mid left by a previous
    # job in this thread is stale/deleted, never edit it again
    _CAPTURE.progress_mid = None
    _CAPTURE.progress_job = None
    return dl


def _work_left():
    dl = getattr(_CAPTURE, "job_deadline", None)
    if not dl:
        return DEADLINE - FINAL_RESERVE
    return dl - FINAL_RESERVE - time.time()


def _jsonable(x):
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()
                if k not in ("feats", "clip_feats")}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return str(x)


def _send_payloads(chat_id, payloads, gen):
    """Parent-side single final delivery. Suppressed if a newer
    message from this chat superseded the job (existing GEN rule)."""
    if GEN.get(chat_id, 0) != gen:
        blog("final suppressed, superseded", chat_id)
        return
    _CAPTURE.on = False
    for p in payloads or []:
        send(chat_id, p["text"], [tuple(b) for b in p.get("buttons") or []])


def _kill_tree(root_pid):
    """SIGSTOP then SIGKILL root and every descendant (stage
    subprocesses run in their own sessions, so killpg alone would
    miss them; descendant enumeration catches them all)."""
    try:
        ppid = {}
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    parts = f.read().rsplit(b")", 1)[-1].split()
                ppid[int(name)] = int(parts[1])
            except Exception:
                pass
        tree, frontier = [], [root_pid]
        while frontier:
            cur = frontier.pop()
            tree.append(cur)
            frontier.extend(p for p, pp in ppid.items() if pp == cur)
    except Exception:
        tree = [root_pid]
    for pid in tree:
        try:
            os.kill(pid, signal.SIGSTOP)
        except Exception:
            pass
    for pid in reversed(tree):
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass
    try:
        os.killpg(root_pid, signal.SIGKILL)
    except Exception:
        pass
    return tree


def _progress_replay(path, stop, mapping, job=None):
    """Replay worker progress edits through the parent's api, so
    tests with a fake api see them and the worker itself never
    touches the network. Placeholder mids map to real ones. Every
    replayed stage is noted on the shared progress job, so the
    parent heartbeat edits the same message with the honest stage
    + elapsed during long worker stages instead of going silent."""
    offset, buf = 0, ""
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                f.seek(offset)
                chunk = f.read()
                offset = f.tell()
        except Exception:
            chunk = ""
        if chunk:
            buf += chunk
            lines = buf.split("\n")
            buf = lines.pop()
            for line in lines:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                method, params = rec["method"], dict(rec["params"])
                placeholder = params.pop("_placeholder", None)
                mid = params.get("message_id")
                if mid in mapping:
                    params["message_id"] = mapping[mid]
                elif isinstance(mid, int) and mid < 0:
                    continue  # edit of a progress msg never created
                try:
                    res = api(method, timeout=5, **params)
                except Exception:
                    res = {}
                if placeholder is not None:
                    real = (res.get("result") or {}).get("message_id")
                    if real:
                        mapping[placeholder] = real
                        if method == "sendMessage" and \
                                params.get("text"):
                            _progress_note(params.get("chat_id"),
                                           real, params["text"],
                                           job=job)
                elif method == "editMessageText" and params.get("text"):
                    _progress_note(params.get("chat_id"),
                                   params.get("message_id"),
                                   params["text"], job=job)
                elif method == "deleteMessage":
                    _progress_finish(params.get("chat_id"),
                                     params.get("message_id"), job=job)
            continue
        if stop.is_set():
            return
        stop.wait(0.05)


def _run_capped(chat_id, kind, args, deadline,
                log_query=None, log_link=None):
    """Run heavy work in a worker subprocess under a hard cap.
    -> (status, payloads); status ok|timeout|error. On timeout or
    error the request is logged here (once) and payloads is the
    single honest apology; the caller sends payloads once."""
    gen = GEN.get(chat_id, 0)
    started = time.time()
    work_deadline = deadline - FINAL_RESERVE
    job = _ensure_progress_job(chat_id, started=deadline - DEADLINE)

    def apology(status):
        log_missing(log_query or log_link or kind, chat_id, status,
                    [], log_link)
        what = "اللينك" if log_link else "طلبك"
        return [{"text": "🌿 حقك عليّا، الطلب طوّل عليّا وما قدرتش "
                         "أتحقق منه بدقة كفاية، فمش هبعتلك حاجة مش "
                         f"متأكد منها.\n\nسجلت {what} وهنراجعه "
                         "ونضيف مصدره بإذن الله.",
                 "buttons": []}]

    if work_deadline - started < 10:
        blog("capped job no work time left", kind, chat_id)
        return "timeout", apology("deadline_timeout")
    tmpdir = os.path.join(BASE, "tmp")
    os.makedirs(tmpdir, exist_ok=True)
    pfd, progress_path = tempfile.mkstemp(prefix="capped-progress-",
                                          dir=tmpdir)
    os.close(pfd)
    rfd, result_path = tempfile.mkstemp(prefix="capped-result-",
                                        dir=tmpdir)
    os.close(rfd)
    os.remove(result_path)
    spec = {"kind": kind, "chat_id": chat_id, "args": args,
            "ctx": _jsonable(CTX.get(chat_id) or {}), "gen": gen,
            "progress_mid": getattr(_CAPTURE, "progress_mid", None),
            "deadline": deadline,
            "stages_seen": [0] if kind == "identify" else [],
            "progress_path": progress_path, "result_path": result_path}
    proc = subprocess.Popen(
        [sys.executable, os.path.join(BASE, "bot.py"), "--capped-job"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        start_new_session=True, cwd=BASE)
    stop = threading.Event()
    mapping = {}
    replay = threading.Thread(target=_progress_replay,
                              args=(progress_path, stop, mapping, job),
                              daemon=True)
    replay.start()
    status = "ok"
    try:
        proc.communicate(
            input=json.dumps(spec, ensure_ascii=False).encode(),
            timeout=max(0.1, work_deadline - time.time()))
    except subprocess.TimeoutExpired:
        status = "timeout"
        killed = _kill_tree(proc.pid)
        blog("capped job deadline kill", kind, chat_id,
             "tree", killed)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
    stop.set()
    replay.join(timeout=3)
    if mapping:
        _CAPTURE.progress_mid = list(mapping.values())[-1]
    result = None
    if status == "ok":
        try:
            result = json.load(open(result_path, encoding="utf-8"))
        except Exception:
            result = None
    for p in (progress_path, result_path):
        try:
            os.remove(p)
        except Exception:
            pass
    blog("capped job", kind, chat_id, status,
         round(time.time() - started, 1), "s")
    if status == "timeout":
        return "timeout", apology("deadline_timeout")
    if not result or not result.get("payloads"):
        blog("capped job error", kind, chat_id,
             (result or {}).get("error"))
        return "error", apology("identify_error")
    if GEN.get(chat_id, 0) == gen and isinstance(result.get("ctx"), dict):
        CTX[chat_id] = result["ctx"]
    return "ok", result["payloads"]


def _capped_worker_main():
    global _WORKER_MODE, _WORKER_PROGRESS
    spec = json.load(sys.stdin)
    _WORKER_MODE = True
    _WORKER_PROGRESS = spec["progress_path"]
    chat_id = spec["chat_id"]
    CTX[chat_id] = spec.get("ctx") or {}
    GEN[chat_id] = spec.get("gen", 0)
    _CAPTURE.on = True
    _CAPTURE.payloads = []
    _CAPTURE.gen = spec.get("gen", 0)
    _CAPTURE.progress_mid = spec.get("progress_mid")
    _CAPTURE.stages_seen = set(spec.get("stages_seen") or [])
    _CAPTURE.job_deadline = spec["deadline"]
    _CAPTURE.deadline_fresh = False
    _CAPTURE.missing_logged_links = set()
    error = None
    try:
        kind, args = spec["kind"], spec.get("args") or {}
        if kind == "identify":
            # started such that _identify's left() counts work time
            _identify(chat_id, args["url"], args.get("beside") or "",
                      spec["deadline"] - FINAL_RESERVE - DEADLINE)
        elif kind == "identify_file":
            _identify_file(chat_id, args["path"],
                           args.get("caption") or "",
                           spec["deadline"] - FINAL_RESERVE - DEADLINE)
        elif kind == "search":
            _reply_search_inner(chat_id, args["query"])
        elif kind == "followup":
            _handle_followup_inner(chat_id)
        else:
            error = f"unknown kind {kind}"
    except Exception as e:
        error = type(e).__name__
        blog("capped worker error", spec.get("kind"), chat_id, error, e)
    result = {"payloads": _CAPTURE.payloads,
              "ctx": _jsonable(CTX.get(chat_id) or {}), "error": error}
    tmp = spec["result_path"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    os.replace(tmp, spec["result_path"])


def reply_search(chat_id, query):
    if _WORKER_MODE:
        return _reply_search_inner(chat_id, query)
    deadline = _ensure_job_deadline()
    gen = GEN.get(chat_id, 0)
    _ensure_progress_job(chat_id, started=deadline - DEADLINE)
    _CAPTURE.missing_logged_links = set()
    _status, payloads = _run_capped(chat_id, "search",
                                    {"query": query}, deadline,
                                    log_query=query)
    _send_payloads(chat_id, payloads, gen)


def _handle_followup(chat_id):
    if _WORKER_MODE:
        return _handle_followup_inner(chat_id)
    deadline = _ensure_job_deadline()
    gen = GEN.get(chat_id, 0)
    _ensure_progress_job(chat_id, started=deadline - DEADLINE)
    _CAPTURE.missing_logged_links = set()
    link = (CTX.get(chat_id) or {}).get("link")
    _status, payloads = _run_capped(chat_id, "followup", {}, deadline,
                                    log_query=link or "followup",
                                    log_link=link)
    _send_payloads(chat_id, payloads, gen)


# ---------------- conversation handling ----------------

GREET = ("السلام عليكم", "وعليكم السلام", "اهلا", "أهلا", "هاي",
         "صباح الخير", "مساء الخير", "ازيك", "إزيك")
THANKS = ("شكرا", "شكرًا", "جزاك الله", "بارك الله فيك", "تسلم",
          "ربنا يبارك")
COMPLAINT = ("غلط", "مش ده", "مش هو", "مش دي", "مش اللي", "معرفش",
             "معرفتش", "مش عارف اختار", "معرفش اختار", "الاختيارات",
             "مبيردش", "ما بيردش", "مش شغال", "ليه بعت", "النتيجه غلط",
             "النتيجة غلط", "ده مش", "مش قصدي", "لسه مفيش", "اتاخرت",
             "مش لاقي", "ملقيتش", "ما لقيتش", "فين التلاوة", "فين الدرس", "فينه",
             "ايه ده", "إيه ده")
SEARCH_FILLER = re.compile(
    r"^(فين|عايز|عاوز|عايزه|ممكن|ابحث|دور|دوّر|هات|جيب|ابعت|"
    r"التلاوة الكاملة|تلاوة|تلاوه|سورة|سوره|الدرس الكامل|درس|محاضره|محاضرة|مقطع|عنوان|عن|ل|لي|من فضلك|"
    r"لو سمحت|بليز|\s)+", re.I)

WELCOME = ("🌿 أهلًا بيك في بوت " + BOT_NAME + "\n"
           "تلاوات " + SHEIKH_NAME + "\n\n"
           "ابعتلي لينك أي مقطع أو المقطع نفسه كفيديو قصير من تلاوات الشيخ محمد عبادة (فيسبوك، إنستجرام، "
           "تيك توك، يوتيوب، ساوند كلاود)، وأنا أجيبلك التلاوة الكاملة "
           "وأقولك المقطع بيبدأ من أي دقيقة بإذن الله.\n\n"
           "أو اكتب اسم السورة أو كلمات من عنوان التلاوة.\n\n"
           "الأوامر:\n/search — بحث بالكلمات\n/random — تلاوة مختارة\n\n"
           f"قناة الشيخ الرسمية:\n{CHANNEL}")


def classify(text):
    """-> (kind, search_query) kind: greet|thanks|complaint|search|chat"""
    t = norm(text)
    cw = textnorm.content_words(text)
    if any(norm(g) == t or t.startswith(norm(g)) for g in GREET) \
            and len(cw) <= 2:
        return "greet", ""
    if any(norm(g) in t for g in THANKS) and len(cw) <= 3:
        return "thanks", ""
    if _is_followup(text):
        return "followup", ""
    # search intent wins over question marks: «فين تلاوة سورة الكهف؟»
    stripped = SEARCH_FILLER.sub("", text.strip(" ؟?")).strip()
    if len(textnorm.content_words(stripped)) >= 1 and \
            any(w in t for w in ("تلاوة", "تلاوه", "سورة", "سوره",
                                 "آيات", "ايات", "درس", "محاضره",
                                 "مقطع", "فين", "عايز",
                                 "عاوز", "ابحث", "دور")):
        return "search", stripped
    if any(norm(c) in t for c in COMPLAINT) and len(cw) <= 6:
        return "complaint", ""
    if len(cw) >= 2:
        return "search", text.strip(" ؟?")
    if len(cw) == 1 and len(cw[0]) >= 3:
        return "search", text.strip(" ؟?")
    return "chat", ""



# ---------------- direct file upload (2026-12-30, Afifi) ----------------
# User sends the video/audio file itself (not a link): download it from
# Telegram (Bot API getFile, 20MB cap) and identify from the audio.
_MEDIA_KEYS = ("video", "audio", "voice", "video_note", "animation",
               "document")
_MEDIA_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".mp3", ".m4a",
               ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac")

def _msg_media(msg):
    """(media_dict, kind) if msg carries a video/audio file, else None."""
    for kind in _MEDIA_KEYS:
        m = msg.get(kind)
        if not isinstance(m, dict) or not m.get("file_id"):
            continue
        if kind == "document":
            mime = (m.get("mime_type") or "").lower()
            name = (m.get("file_name") or "").lower()
            if not (mime.startswith(("video/", "audio/"))
                    or name.endswith(_MEDIA_EXTS)):
                continue
        return m, kind
    return None

def _tg_file_url(file_path):
    _base = (os.environ.get("TG_BOT_API_BASE") or "https://api.telegram.org").rstrip("/")
    _tok = os.environ.get("TG_BOT_TOKEN") or ""
    if not _tok and os.path.exists(os.path.join(BASE, ".token")):
        _tok = open(os.path.join(BASE, ".token"), encoding="utf-8").read().strip()
    return f"{_base}/file/bot{_tok}/" + urllib.parse.quote(file_path)

# Local Bot API server (2026-12-30, >20MB files): inactive unless
# TG_BOT_API_BASE is set (e.g. http://127.0.0.1:8081). With a local
# server getFile has no 20MB cap and returns an absolute disk path;
# only the first minutes are extracted for fingerprinting.
def _tg_local_base():
    return (os.environ.get("TG_BOT_API_BASE") or "").rstrip("/")

def _tg_file_limit():
    return 2000 * 1024 * 1024 if _tg_local_base() else 20 * 1024 * 1024

def _tg_local_extract(fp, uniq):
    """Local-server absolute file_path -> first-240s audio in tmp."""
    tmpdir = os.path.join(BASE, "tmp"); os.makedirs(tmpdir, exist_ok=True)
    out = os.path.join(tmpdir, f"tgfile-{uniq}.mp3")
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return out
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", fp,
                        "-t", "240", "-vn", "-ac", "1", "-ar", "16000",
                        out + ".part.mp3"], timeout=180, check=True)
        os.replace(out + ".part.mp3", out)
        return out if os.path.getsize(out) > 10_000 else None
    except Exception as e:
        blog("local tg extract failed", type(e).__name__)
        return None

def _download_tg_file(media, kind):
    """-> local path in BASE/tmp or None. 20MB Bot API limit enforced
    by caller; stream-capped here too. Never logs the file URL."""
    info = api("getFile", file_id=media["file_id"], timeout=30)
    fp = ((info or {}).get("result") or {}).get("file_path") or ""
    if not fp:
        return None
    if os.path.isabs(fp) and os.path.exists(fp):
        uniq0 = re.sub(r"[^\w-]", "", media.get("file_unique_id") or "file")
        return _tg_local_extract(fp, uniq0)
    ext = os.path.splitext(fp)[1].lower()
    if ext not in _MEDIA_EXTS:
        ext = ".mp4" if kind in ("video", "video_note", "animation") \
            else ".ogg"
    tmpdir = os.path.join(BASE, "tmp")
    os.makedirs(tmpdir, exist_ok=True)
    uniq = re.sub(r"[^\w-]", "", media.get("file_unique_id") or "file")
    path = os.path.join(tmpdir, f"tgfile-{uniq}{ext}")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    req = urllib.request.Request(_tg_file_url(fp))
    total = 0
    with urllib.request.urlopen(req, timeout=120) as r, \
            open(path + ".part", "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > _tg_file_limit():
                f.close(); os.remove(path + ".part")
                return None
            f.write(chunk)
    os.replace(path + ".part", path)
    return path


def _forward_origin_link(msg):
    """Oversize forwarded channel post -> its public t.me link, so
    identification goes through the link path (embed/mirror audio +
    fingerprint) instead of title-only. None if not a public
    channel forward."""
    fo = msg.get("forward_origin") or {}
    chat = fo.get("chat") or {}
    username = chat.get("username")
    mid = fo.get("message_id")
    if not username:
        chat = msg.get("forward_from_chat") or {}
        username = chat.get("username")
        mid = msg.get("forward_from_message_id")
    if username and mid:
        return f"https://t.me/{username}/{mid}"
    return None


def _relay_channel():
    """Public relay channel username for oversize direct files
    (2026-12-30, Mohamed: fingerprint, no keys, no title, no
    apology). Config: TG_RELAY_CHANNEL env or relay-channel.txt in
    BASE. Empty = relay not set up yet."""
    ch = (os.environ.get("TG_RELAY_CHANNEL") or "").strip()
    if not ch:
        try:
            with open(os.path.join(BASE, "relay-channel.txt"),
                      encoding="utf-8") as f:
                ch = f.read().strip()
        except OSError:
            ch = ""
    ch = ch.lstrip("@").strip().strip("/")
    return ch if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", ch) else ""

_RELAY_JOURNAL = os.path.join(BASE, "relay-pending.jsonl")
_RELAY_JOURNAL_LOCK = threading.Lock()

def _relay_exposure_s(copied_at, ended_at=None):
    try:
        return round((ended_at or time.time()) - float(copied_at), 3)
    except Exception:
        return None

def _relay_journal_entries():
    entries = []
    try:
        with open(_RELAY_JOURNAL, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if isinstance(e, dict) and e.get("post"):
                    entries.append(e)
    except OSError:
        pass
    return entries

def _relay_journal_add(channel, mid, copied_at):
    """Record a live relay post BEFORE any download attempt, so a
    process death between copy and delete is recoverable by the
    startup sweep. Raises on failure: caller must fail closed."""
    entry = {"channel": channel, "post": mid, "copied_at": copied_at}
    with _RELAY_JOURNAL_LOCK:
        with open(_RELAY_JOURNAL, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())

def _relay_journal_remove(channel, mid):
    with _RELAY_JOURNAL_LOCK:
        keep = [e for e in _relay_journal_entries()
                if not (e.get("channel") == channel
                        and e.get("post") == mid)]
        tmp = _RELAY_JOURNAL + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for e in keep:
                f.write(json.dumps(e) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, _RELAY_JOURNAL)

def _relay_startup_sweep():
    """Delete relay posts left behind by a process death between
    copy and delete. Runs at startup regardless of whether the
    relay is currently configured, using the journalled channel.
    A post is dropped from the journal only when Telegram confirms
    deletion or that it no longer exists; failures stay journalled
    for the next startup."""
    for e in _relay_journal_entries():
        ch = str(e.get("channel") or "").lstrip("@").strip().strip("/")
        mid = e.get("post")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", ch) or not mid:
            blog("relay startup sweep skipped invalid journal entry", e)
            continue
        try:
            d = api("deleteMessage", chat_id="@" + ch, message_id=mid,
                    timeout=20)
        except Exception as exc:
            blog("relay startup sweep delete failed", "post", mid,
                 "channel", ch, "exposure_s",
                 _relay_exposure_s(e.get("copied_at")),
                 "error", type(exc).__name__)
            continue
        ok = bool((d or {}).get("ok"))
        desc = str((d or {}).get("description") or "")
        blog("relay startup sweep deleted", ok, "post", mid,
             "channel", ch, "exposure_s",
             _relay_exposure_s(e.get("copied_at")),
             "description", desc if not ok else "")
        if ok or "message to delete not found" in desc.lower():
            try:
                _relay_journal_remove(ch, mid)
            except Exception as exc:
                blog("relay journal remove failed", "post", mid,
                     "error", type(exc).__name__)
        else:
            blog("relay journal retained for next startup", "post", mid)


def _relay_download(chat_id, msg, media):
    """Oversize direct file with no channel origin -> audio bytes
    without api keys: copyMessage (by file_id, no size limit) into
    our obscure public relay channel where this bot is admin, fetch
    the post media through the public RSS mirror (exact guid), then
    delete the relay post immediately (also on failure). The file is
    briefly public in that channel; caption is stripped. -> path
    or None."""
    ch = _relay_channel()
    if not ch or not msg.get("message_id"):
        return None
    try:
        _stage(chat_id, 2)
    except Exception:
        try:
            _stage(chat_id, 2)
        except Exception:
            pass
    copy_started = time.time()
    res = api("copyMessage", chat_id="@" + ch, from_chat_id=chat_id,
              message_id=msg["message_id"], caption="", timeout=30)
    mid = ((res or {}).get("result") or {}).get("message_id")
    if not mid:
        blog("relay copy failed", (res or {}).get("description"))
        return None
    blog("relay copied oversize", media.get("file_size"), "post", mid)
    try:
        _relay_journal_add(ch, mid, copy_started)
    except Exception as exc:
        # No journal = no startup-sweep recovery: fail closed and
        # delete the post now rather than download from it.
        blog("relay journal add failed, deleting post", "post", mid,
             "error", type(exc).__name__)
        try:
            d = api("deleteMessage", chat_id="@" + ch, message_id=mid,
                    timeout=20)
            blog("relay post deleted", bool((d or {}).get("ok")),
                 "post", mid, "exposure_s",
                 _relay_exposure_s(copy_started))
        except Exception as exc2:
            blog("relay post delete failed", "post", mid,
                 "exposure_s", _relay_exposure_s(copy_started),
                 "error", type(exc2).__name__)
        return None
    path = None
    try:
        tmpdir = os.path.join(BASE, "tmp", f"relay-{mid}")
        os.makedirs(tmpdir, exist_ok=True)
        for wait in (0, 3, 6, 12, 25, 45):
            if wait:
                time.sleep(wait)
            import identify as _idm
            got = _idm._telegram_mirror_download(ch, str(mid),
                                                     tmpdir)
            if got and os.path.getsize(got) > 10_000:
                uniq = re.sub(r"[^\w-]", "",
                              media.get("file_unique_id") or "file")
                ext = os.path.splitext(got)[1] or ".mp4"
                path = os.path.join(BASE, "tmp",
                                    f"tgfile-{uniq}{ext}")
                os.replace(got, path)
                blog("relay downloaded", os.path.getsize(path))
                break
        return path
    finally:
        try:
            d = api("deleteMessage", chat_id="@" + ch, message_id=mid,
                    timeout=20)
            ok = bool((d or {}).get("ok"))
            blog("relay post deleted", ok, "post", mid,
                 "exposure_s", _relay_exposure_s(copy_started))
            if ok:
                try:
                    _relay_journal_remove(ch, mid)
                except Exception as exc:
                    blog("relay journal remove failed", "post", mid,
                         "error", type(exc).__name__)
            else:
                blog("relay journal retained for startup sweep",
                     "post", mid,
                     "description", (d or {}).get("description"))
        except Exception as exc:
            blog("relay post delete failed", "post", mid,
                 "exposure_s", _relay_exposure_s(copy_started),
                 "error", type(exc).__name__)

def handle_file(chat_id, msg):
    """Direct video/audio file -> same identification as a link."""
    found = _msg_media(msg)
    if not found:
        return False
    media, kind = found
    caption = (msg.get("caption") or "").strip()
    oversize_relay = False
    if (media.get("file_size") or 0) > _tg_file_limit():
        _fo = _forward_origin_link(msg)
        if _fo:
            blog("oversize forwarded post -> link", _fo)
            handle_link(chat_id, _fo, caption)
            return True
        blog("oversize direct file", media.get("file_size"), kind)
        if not _relay_channel():
            send(chat_id, "🌿 وصلني الملف، بس حجمه أكبر من اللي تيليجرام "
                          "بيسمحلي أنزّله (٢٠ ميجا). ابعته مضغوط بجودة أقل "
                          "لحد ما يبقى تحت ٢٠ ميجا، أو ابعت لينكه، وأنا "
                          "أجيبلك الكاملة والدقيقة بإذن الله.")
            return True
        oversize_relay = True
    key = "tgfile-relay1:" + (media.get("file_unique_id") or media["file_id"])
    if not caption:
        hit = scalekit.cache_get(key)
        if hit and (not hasattr(scalekit, "proof_servable")
                    or scalekit.proof_servable(hit)):
            for p in hit.get("payloads") or [hit]:
                send(chat_id, p["text"],
                     [tuple(b) for b in p.get("buttons") or []])
            return True
    if not scalekit.allow(chat_id, "heavy"):
        send(chat_id, "🌿 وصلتني طلبات كتير منك في وقت قصير، استنى "
                      "دقيقة وابعت تاني، عشان الدقة والعدل بين الكل.")
        return True
    leader, ev, holder = scalekit.coalesce_begin(key)
    if not leader:
        ev.wait(timeout=DEADLINE)
        payload = holder.get("payload") or scalekit.cache_get(key)
        if payload:
            for p in payload.get("payloads") or [payload]:
                send(chat_id, p["text"],
                     [tuple(b) for b in p.get("buttons") or []])
        return True
    payload = None
    path = None
    try:
        if not IDENTIFY_Q.acquire(chat_id, timeout=180):
            send(chat_id, "🌿 فيه ضغط كبير دلوقتي، ابعت الملف تاني "
                          "بعد دقايق.")
            return True
        try:
            try:
                path = (_relay_download(chat_id, msg, media)
                        if oversize_relay else
                        _download_tg_file(media, kind))
            except Exception as e:
                blog("tg file download failed", type(e).__name__)
                path = None
            if not path:
                send(chat_id, "🌿 وصلني الملف بس ما قدرتش أنزّله من "
                              "تيليجرام. جرّب تبعته تاني أو ابعت لينكه.")
                return True
            blog("direct file", kind, os.path.getsize(path),
                 "caption", caption[:60])
            payload = _identify_file_job(chat_id, path, caption)
        finally:
            IDENTIFY_Q.release()
        if payload and not caption:
            neg = any(w in p["text"] for p in payload.get("payloads") or []
                      for w in ("مش متأكد", "ما قدرتش", "برجح",
                                "حقك عليّا", "مش عندي في الفهرس"))
            if not neg and payload.get("proof_method"):
                scalekit.cache_put(key, payload, ttl=30 * 86400)
    finally:
        scalekit.coalesce_finish(key, payload)
        if path:
            try:
                os.remove(path)
            except Exception:
                pass
    return True


def _identify_file(chat_id, path, caption, started):
    """Identify a directly-sent file: fingerprint first (audio proof),
    then transcript phrase proof; gate for lesson bots; honest
    choices/apology otherwise. -> proof_method or None."""
    def left():
        return DEADLINE - (time.time() - started)
    _stage(chat_id, 3)
    clip_feats = None
    matches = []
    try:
        clip_feats = _clip_feats(path)
        matches = fingerprint_match_feats(clip_feats)
    except Exception as e:
        blog("file fingerprint failed:", type(e).__name__)
    if matches:
        blog("file fingerprint top", round(matches[0][0], 3),
             matches[0][2]["id"], "offset", round(matches[0][3]))
    def evaluate(fingerprint=(), transcript="", phrase_sources=()):
        return evidence.score_clip(
            BY_ID, clip_title=caption, beside=caption,
            fingerprint=fingerprint, phrase_sources=phrase_sources,
            transcript=transcript)
    ranked = evaluate(fingerprint=matches)
    kind, picked = evidence.decide(ranked)
    if kind == "assert" and picked[0].offset is not None:
        c = picked[0]
        blog("file fingerprint assert", c.item["id"], round(c.score),
             round(c.offset))
        send(chat_id, item_text(c.item, offset=c.offset),
             item_buttons(c.item, offset=c.offset))
        return "fingerprint"
    transcript = ""
    if left() > 70:
        tr = run_stage(["transcribe", path],
                       timeout=max(45, min(300, left() - 60))) or {}
        transcript = tr.get("text") or ""
    phrase_sources = []
    if transcript:
        phrase_sources.append(
            ("transcript", catalog_index.phrase_match(transcript)))
    if caption and len(textnorm.words(caption)) >= 3:
        phrase_sources.append(
            ("title", catalog_index.phrase_match(caption)))

    ranked = evaluate(fingerprint=matches, transcript=transcript,
                      phrase_sources=phrase_sources)
    kind, picked = evidence.decide(ranked)
    blog("file evidence", kind,
         [(c.item["id"], round(c.score), c.reasons) for c in ranked[:3]])
    if kind == "assert":
        c = picked[0]
        if c.offset is None:
            c.offset = _offset_for(c.item["id"], matches,
                                   phrase_sources, transcript)
        if c.offset is None and clip_feats is not None:
            proved = _prove_item(c.item, [], "", transcript,
                                 clip_feats, left, require_audio_identity=True)
            if proved:
                c.offset = proved["offset"]
        send(chat_id, item_text(c.item, offset=c.offset),
             item_buttons(c.item, offset=c.offset))
        return "fingerprint" if matches and matches[0][2]["id"] == c.item["id"] and matches[0][0] >= 0.60 else "transcript"
    if kind == "choices":
        reply_choices(chat_id, picked)
        return None
    reply_missing(chat_id, caption or "مقطع مرسل كملف", link=None,
                  allow_external=bool(caption),
                  clip_feats=clip_feats, clip_path=path,
                  transcript=transcript)
    return None

def _identify_file_job(chat_id, path, caption):
    deadline = _ensure_job_deadline()
    gen = GEN.get(chat_id, 0)
    _ensure_progress_job(chat_id, started=deadline - DEADLINE)
    _CAPTURE.missing_logged_links = set()
    _CAPTURE.final_sent = False
    _status, payloads = _run_capped(
        chat_id, "identify_file", {"path": path, "caption": caption},
        deadline, log_query=caption or "direct file")
    _send_payloads(chat_id, payloads, gen)
    return {"payloads": payloads, "proof_method": "fingerprint"}

def _stats_text():
    """Aggregate-only usage for /stats (Afifi request 2026-12-30).
    Reads the clean counter (hashed ids, no content, Mohamed/tests
    excluded at record time); never exposes any id. Counts start
    when the counter started, stated honestly in the reply."""
    log = os.path.join(BASE, "usage.jsonl")
    today = datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()
    users, today_users, reqs, today_reqs, since = set(), set(), 0, 0, None
    try:
        with open(log, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("b") != "ebada":
                    continue
                users.add(r.get("u")); reqs += 1
                since = r.get("d") if since is None else min(since, r.get("d"))
                if r.get("d") == today:
                    today_users.add(r.get("u")); today_reqs += 1
    except OSError:
        pass
    # 22 = old bot's own user count before the move (owner's /stats
    # screenshot 2026-12-30; his users.json snapshot sent to us had
    # only 5, the live old hosting kept counting). The clean counter
    # only started 2026-12-30 and excludes Mohamed/tests, and its
    # users may overlap the old 22, so the two numbers are shown
    # separately and never summed into a fake total.
    return ("📊 إحصائيات بوت عبادة القلب\n"
            "👥 مستخدمين البوت قبل النقل: ٢٢\n"
            f"🌿 من بداية العدّ الجديد ({since or today}): "
            f"{len(users)} مستخدم، {reqs} طلب\n"
            f"📨 النهاردة: {len(today_users)} مستخدم، "
            f"{today_reqs} طلب")


def handle(msg):
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if _msg_media(msg):
        GEN[chat_id] = GEN.get(chat_id, 0) + 1
        handle_file(chat_id, msg)
        return
    if text and not scalekit.allow(chat_id, "light"):
        return
    GEN[chat_id] = GEN.get(chat_id, 0) + 1
    if not text:
        send(chat_id, "ابعتلي لينك المقطع أو كلمات منه 🌿")
        return
    low = text.lower()
    if low.startswith("/stats") or low == "stats":
        send(chat_id, _stats_text())
        return
    if low.startswith("/start") or low.startswith("/help"):
        send(chat_id, WELCOME, [("🌿 قناة الشيخ الرسمية", CHANNEL)])
        return
    if low.startswith("/search"):
        q = text[len("/search"):].strip()
        if q:
            reply_search(chat_id, q)
        else:
            send(chat_id, "اكتب كلمات من التلاوة بعد الأمر، أو اكتبها على طول.")
        return
    if low.startswith("/random"):
        item = CATALOG[int(time.time()) % len(CATALOG)]
        send(chat_id, item_text(item, "🌿 تلاوة مختارة لك", clip=False),
             item_buttons(item))
        return
    urls = re.findall(r"https?://\S+", text)
    if urls:
        beside = re.sub(r"https?://\S+", " ", text).strip()
        handle_link(chat_id, urls[0].rstrip(").،"), beside)
        return
    kind, query = classify(text)
    ctx = CTX.setdefault(chat_id, {})
    if kind == "greet":
        send(chat_id, "🌿 وعليكم السلام ورحمة الله وبركاته، أهلًا بيك.\n"
                      "ابعت لينك أي مقطع للشيخ محمد عبادة وأجيبلك "
                      "التلاوة الكاملة بإذن الله.")
    elif kind == "thanks":
        send(chat_id, "🌿 جزاك الله خيرًا، وبارك فيك. لو احتجت تلاوة "
                      "تاني ابعت لينكه أو كلمات منه.")
    elif kind == "complaint":
        if ctx.get("link") and not ctx.get("retried"):
            ctx["retried"] = True
            send(chat_id, "🌿 حقك عليّا، هراجع نفس اللينك من الأول "
                          "وأسمعه وأدوّر بعنوانه وكلماته بنفسي.")
            handle_link(chat_id, ctx["link"], "", force=True)
        elif ctx.get("candidates"):
            cands = []
            for c in ctx["candidates"][:3]:
                cand = evidence.Candidate(BY_ID[c["id"]])
                cand.offset = c.get("offset")
                cands.append(cand)
            send(chat_id, "🌿 أنا راجعت تاني، ودي أقرب حاجة عندي — "
                          "الأول هو اللي أنا برجحه:")
            reply_choices(chat_id, cands)
        elif ctx.get("link"):
            send(chat_id, "🌿 أنا راجعت اللينك ولسه مش متأكد، ومش "
                          "هبعتلك حاجة غلط. سجلته وهنراجعه.")
        else:
            send(chat_id, "🌿 ابعتلي لينك المقطع "
                          "فيه، وأنا أجيب لك التلاوة الكاملة بإذن الله.")
    elif kind == "followup":
        _handle_followup(chat_id)
    elif kind == "search":
        ctx["last_query"] = query
        reply_search(chat_id, query)
    else:
        send(chat_id, "🌿 ابعتلي لينك المقطع أو اسم التلاوة أو أول "
                      "كلمات سمعتها، وأنا أجيب لك التلاوة الكاملة "
                      "بإذن الله.")


def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    data = cb.get("data") or ""
    try:
        api("answerCallbackQuery", callback_query_id=cb["id"], timeout=10)
    except Exception:
        pass
    if data.startswith("pick:"):
        item = BY_ID.get(data[5:])
        if item:
            offset = None
            for c in (CTX.get(chat_id) or {}).get("candidates", []):
                if c["id"] == item["id"]:
                    offset = c.get("offset")
            send(chat_id, item_text(item, offset=offset),
                 item_buttons(item, offset=offset))


def setup_profile():
    calls = [
        ("setMyName", {"name": BOT_NAME}),
        ("setMyDescription", {"description":
            "ابعت أي لينك مقطع قصير من تلاوات الشيخ محمد عبادة "
            "(فيسبوك - إنستجرام - تيك توك - يوتيوب) والبوت يجيبلك "
            "التلاوة الكاملة ويقولك المقطع من أي دقيقة بإذن الله 🌿"}),
        ("setMyShortDescription", {"short_description":
            "ابعت لينك أي مقطع للشيخ محمد عبادة، وخد التلاوة الكاملة 🌿"}),
        ("setMyCommands", {"commands": [
            {"command": "start", "description": "ابدأ"},
            {"command": "search", "description": "بحث بالكلمات"},
            {"command": "random", "description": "تلاوة مختارة"},
            {"command": "help", "description": "مساعدة"},
        ]}),
    ]
    for method, params in calls:
        try:
            print(method, api(method, **params).get("ok"), flush=True)
        except Exception as e:
            print(method, "failed:", type(e).__name__, flush=True)
    try:
        me = api("getMe").get("result", {})
        print("getMe", me.get("username"), me.get("first_name"), flush=True)
    except Exception as e:
        print("getMe failed:", type(e).__name__, flush=True)
    # profile photo (multipart); profile.jpg to be supplied for Ebada
    try:
        import uuid
        boundary = uuid.uuid4().hex
        photo = open(os.path.join(BASE, "profile.jpg"), "rb").read()
        meta = json.dumps({"type": "static", "photo": "attach://file"})
        body = b""
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"\r\n\r\n{meta}\r\n".encode()
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"profile.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n".encode() + photo + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            _tg_url("setMyProfilePhoto"), data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            print("setMyProfilePhoto", json.load(r).get("ok"), flush=True)
    except Exception as e:
        print("setMyProfilePhoto failed:", type(e).__name__, flush=True)


EXECUTOR = ThreadPoolExecutor(max_workers=16, thread_name_prefix="ebadabot")
INFLIGHT = set()
INFLIGHT_LOCK = threading.Lock()


def submit(key, fn, *args, update_id=None, chat_id=None,
           progress_mid=None, started=None):
    with INFLIGHT_LOCK:
        if key in INFLIGHT:
            return False
        INFLIGHT.add(key)
    done = threading.Event()
    # started is the ack time (on restart replay: the ORIGINAL ack
    # time), so the DEADLINE cap and the elapsed heartbeat text both
    # count executor-queue and pre-restart waiting, not just work.
    started = started or time.time()
    job = _ProgressJob(chat_id, progress_mid, started) \
        if chat_id else None
    _progress_job_register(job)
    _progress_heartbeat_start(job)  # covers the executor queue too

    def run():
        _CAPTURE.progress_job = job
        _CAPTURE.progress_mid = progress_mid
        _CAPTURE.job_deadline = started + DEADLINE
        _CAPTURE.deadline_fresh = True
        _CAPTURE.on = False
        _CAPTURE.final_sent = False
        _CAPTURE.missing_logged_links = set()
        try:
            fn(*args)
        except Exception as e:
            print("job error:", type(e).__name__, e, flush=True)
            if chat_id and not getattr(_CAPTURE, "final_sent", False):
                _progress_clear(chat_id)
                try:
                    api("sendMessage", chat_id=chat_id,
                        text="🌿 حصلت مشكلة وأنا بدوّر، جرّب تبعت "
                             "اللينك تاني بإذن الله.",
                        disable_web_page_preview=True)
                except Exception:
                    pass
        finally:
            done.final_sent = getattr(_CAPTURE, "final_sent", False)
            done.set()
            _progress_finish_job(job)
            with INFLIGHT_LOCK:
                INFLIGHT.discard(key)
            _pending_done(update_id)
    EXECUTOR.submit(run)
    return True

# ---- durable pending queue: an update is saved to disk before it is
# handled and removed only when its job finishes, so a restart or
# crash mid-job replays it instead of silently losing the request.
PENDING = os.path.join(BASE, "pending-updates.json")
_PENDING_LOCK = threading.Lock()


def _pending_load():
    try:
        return json.load(open(PENDING))
    except Exception:
        return []


def _pending_save(items):
    tmp = PENDING + ".tmp"
    with open(tmp, "w") as f:
        json.dump(items, f)
    os.replace(tmp, PENDING)


def _pending_add(upd):
    with _PENDING_LOCK:
        items = [u for u in _pending_load()
                 if u.get("update_id") != upd.get("update_id")]
        items.append(upd)
        _pending_save(items[-200:])


def _pending_done(update_id):
    if update_id is None:
        return
    with _PENDING_LOCK:
        _pending_save([u for u in _pending_load()
                       if u.get("update_id") != update_id])


def _dispatch(upd, replay=False):
    """Immediate ack (links/searches) + queue the job durably."""
    if not replay:
        _pending_add(upd)
    uid = upd.get("update_id")
    if "message" in upd:
        msg = upd["message"]
        _txt0 = (msg.get("text") or "").strip().lower()
        if not replay and usage_counter is not None \
                and not _txt0.startswith("/stats"):
            usage_counter.record("ebada", msg)
        text = (msg.get("text") or "").strip()
        _media = _msg_media(msg)
        if _media:
            text = text or (msg.get("caption") or "").strip() or "ملف"
        _ack_mid = upd.get("_progress_mid")
        if text and not text.startswith(("/start", "/help", "/random", "/stats")):
            # replay after restart reuses the SAME progress message
            # (edited, never a fresh one) and a request older than
            # the deadline is apologised once, not reprocessed for
            # another 10 minutes (rhxtMj9LxBQ, 2026-12-28)
            _age = time.time() - (upd.get("_started") or time.time())
            if replay and _age > DEADLINE:
                if _ack_mid:
                    _progress_clear(msg["chat"]["id"], _ack_mid)
                try:
                    api("sendMessage", chat_id=msg["chat"]["id"],
                        text="🌿 حقك عليّا، الطلب طوّل عليّا ومش "
                             "هبعتلك حاجة مش متأكد منها. ابعت "
                             "اللينك تاني وهكمل عليه على طول "
                             "بإذن الله.",
                        disable_web_page_preview=True)
                except Exception:
                    pass
                _pending_done(uid)
                return True
            try:
                if _ack_mid:
                    api("editMessageText", chat_id=msg["chat"]["id"],
                        message_id=_ack_mid, text=ACK_TEXT,
                        disable_web_page_preview=True)
                else:
                    _ack = api("sendMessage",
                               chat_id=msg["chat"]["id"],
                               text=ACK_TEXT,
                               disable_web_page_preview=True)
                    _ack_mid = (_ack.get("result") or {}).get(
                        "message_id")
                    upd["_progress_mid"] = _ack_mid
                    upd["_started"] = time.time()
                    _pending_add(upd)
                _progress_push(msg["chat"]["id"], _ack_mid)
            except Exception as e:
                print("ack failed:", e, flush=True)
                _ack_mid = None
        key = (msg["chat"]["id"],
               ("tgfile:" + (_media[0].get("file_unique_id") or ""))
               if _media else text[:200])
        if not submit(key, handle, msg, update_id=uid,
                      chat_id=(msg["chat"]["id"] if text and not text.startswith(("/start", "/help", "/random", "/stats")) else None),
                      progress_mid=_ack_mid,
                      started=(upd.get("_started") if replay
                               else None)):
            _pending_done(uid)
            return False
        return True
    if "callback_query" in upd:
        if not submit(("cb", upd["callback_query"]["id"]),
                      handle_callback, upd["callback_query"],
                      update_id=uid):
            _pending_done(uid)
            return False
        return True
    _pending_done(uid)
    return True




def sd_notify(msg):
    path = os.environ.get("NOTIFY_SOCKET")
    if not path:
        return
    try:
        if path.startswith("@"):
            path = "\0" + path[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(path)
            s.sendall(msg.encode())
    except Exception:
        pass


def main():
    if "--capped-job" in sys.argv:
        _capped_worker_main()
        return
    print("catalog:", len(CATALOG), flush=True)
    if "--setup" in sys.argv:
        setup_profile()
        return
    _relay_startup_sweep()
    offset = 0
    try:
        offset = json.load(open(STATE)).get("offset", 0)
    except Exception:
        pass
    for _upd in _pending_load():  # queue recovery after restart
        _dispatch(_upd, replay=True)
    sd_notify("READY=1")
    while True:
        try:
            sd_notify("WATCHDOG=1")
            with open(HEALTH, "w") as f:
                f.write(str(int(time.time())))
        except Exception:
            pass
        try:
            data = urllib.parse.urlencode({
                "offset": offset, "timeout": 50,
                "allowed_updates": json.dumps(["message", "callback_query"])
            }).encode()
            req = urllib.request.Request(_tg_url("getUpdates"), data=data)
            with urllib.request.urlopen(req, timeout=65) as r:
                res = json.load(r)
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                json.dump({"offset": offset}, open(STATE, "w"))
                _dispatch(upd)
        except Exception as e:
            print("poll error:", type(e).__name__, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
