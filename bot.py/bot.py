import os, re, json, time, math, base64, shutil, asyncio, tempfile, subprocess, urllib.request, argparse, sys, glob
from collections import namedtuple
import yt_dlp
import numpy as np
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFMPEG_BIN = FFMPEG

TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SESSION_CACHE = {"value": TG_SESSION}
QUERY_SECONDS = 30
INDEX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.npz")
USERS_FILE = "/data/users.json" if os.path.isdir("/data") else "users.json"
CACHE_FILE = "/data/cache.json" if os.path.isdir("/data") else "cache.json"

try:
    with open(USERS_FILE, encoding="utf-8") as f: USERS = set(json.load(f))
except Exception: USERS = set()
try:
    with open(CACHE_FILE, encoding="utf-8") as f: CACHE = json.load(f)
except Exception: CACHE = {}

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def clean_ar(t):
    t = re.sub(r"[ًٌٍَُِّْٰـ]", "", t or "")
    return re.sub(r"[أإآ]", "ا", t).replace("ة", "ه").replace("ى", "ي")

def surah_of(text):
    ct, found = clean_ar(text), ""
    for name in SURAHS:
        if clean_ar(name) in ct and len(name) > len(found): found = name
    return found

def detect_surah(src):
    if not GEMINI_KEY or not src:
        print("Verse check skipped: no GEMINI_API_KEY", flush=True); return ""
    try:
        clip = os.path.join(os.path.dirname(src), "verse.mp3")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", src, "-t", "20", "-ac", "1",
                        "-ar", "16000", "-b:a", "32k", clip], check=True, timeout=40)
        with open(clip, "rb") as f: b64 = base64.b64encode(f.read()).decode()
        body = json.dumps({"contents": [{"parts": [
            {"text": "اسمع التلاوة وحدد اسم السورة فقط، كلمة أو كلمتين، من غير أي شرح. لو مش متأكد اكتب: مش عارف"},
            {"inline_data": {"mime_type": "audio/mp3", "data": b64}}]}]}).encode()
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
            % (GEMINI_MODEL, GEMINI_KEY), data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        surah = surah_of(text)
        print("Verse check:", text.strip(), "->", surah, flush=True)
        return surah
    except Exception as e:
        print("Verse check failed:", e, flush=True); return ""

def remember(update):
    if update.effective_user and update.effective_user.id not in USERS:
        USERS.add(update.effective_user.id)
        try:
            with open(USERS_FILE, "w", encoding="utf-8") as f: json.dump(sorted(USERS), f)
        except Exception as e: print("Users save failed:", e, flush=True)

def cache_put(key, result):
    if not key or not result: return
    CACHE[key] = list(result)
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f: json.dump(CACHE, f, ensure_ascii=False)
    except Exception as e: print("Cache save failed:", e, flush=True)

ACCEPT_MIN_ALIGNED = 30
ACCEPT_MIN_MARGIN = 3.0
SAMPLE_RATE, N_FFT, HOP = 16000, 1024, 256
PEAK_TIME_RADIUS, PEAK_FREQ_RADIUS = 16, 8
PEAK_BAND_COUNT, PEAK_BAND_DB, PEAK_MIN_DB = 6, 22.0, -80.0
MAX_PEAKS_PER_SEC = 45
FAN_OUT, MIN_DT, MAX_DT, FREQ_ZONE_BINS = 8, 1, 60, 96
INDEX_VERSION = 1
_KEY_BITS = 21
_KEY_SPAN = 1 << _KEY_BITS
_KEY_OFFSET = 1 << (_KEY_BITS - 1)

def load_audio(path, max_seconds=None, start_seconds=0.0, sr=SAMPLE_RATE):
    cmd = [FFMPEG_BIN, "-nostdin", "-loglevel", "error", "-threads", "1"]
    if start_seconds: cmd += ["-ss", "%.3f" % float(start_seconds)]
    cmd += ["-i", str(path)]
    if max_seconds: cmd += ["-t", "%.3f" % float(max_seconds)]
    cmd += ["-vn", "-ac", "1", "-ar", str(int(sr)), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed on %s: %s" % (path, proc.stderr.decode("utf-8", "replace")[-800:]))
    return np.ascontiguousarray(np.frombuffer(proc.stdout, dtype="<f4"), dtype=np.float32)

def spectrogram_db(y, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    y = np.asarray(y, dtype=np.float32)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 0: y = y / peak
    if y.shape[0] < n_fft: y = np.pad(y, (0, n_fft - y.shape[0]))
    n_frames = 1 + (y.shape[0] - n_fft) // hop
    frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop][:n_frames]
    spec = np.abs(np.fft.rfft(frames * np.hanning(n_fft).astype(np.float32), axis=1))
    return np.ascontiguousarray((20.0 * np.log10(spec + 1e-10)).T.astype(np.float32))

def _max_filter_axis(a, radius, axis):
    if radius <= 0: return a
    n = a.shape[axis]
    pad = [(0, 0)] * a.ndim; pad[axis] = (radius, radius)
    p = np.pad(a, pad, mode="constant", constant_values=-np.inf)
    out = a.copy()
    for r in range(1, radius + 1):
        s1 = [slice(None)] * a.ndim; s2 = [slice(None)] * a.ndim
        s1[axis] = slice(radius - r, radius - r + n)
        s2[axis] = slice(radius + r, radius + r + n)
        out = np.maximum(out, np.maximum(p[tuple(s1)], p[tuple(s2)]))
    return out

def find_peaks(db, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    if db.shape[1] == 0: return np.zeros(0, np.int32), np.zeros(0, np.int32)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)[:db.shape[0]]
    edges = np.geomspace(100.0, min(7800.0, sr / 2.0 * 0.98), PEAK_BAND_COUNT + 1)
    band = np.clip(np.searchsorted(edges, freqs, side="right") - 1, 0, PEAK_BAND_COUNT - 1)
    thr = np.full(db.shape[0], -np.inf, dtype=np.float32)
    for b in range(PEAK_BAND_COUNT):
        m = band == b
        if m.any(): thr[m] = float(db[m].max()) - PEAK_BAND_DB
    local_max = _max_filter_axis(_max_filter_axis(db, PEAK_FREQ_RADIUS, 0), PEAK_TIME_RADIUS, 1)
    f_idx, t_idx = np.nonzero((db >= local_max) & (db > thr[:, None]) & (db > PEAK_MIN_DB))
    if f_idx.size == 0: return np.zeros(0, np.int32), np.zeros(0, np.int32)
    mags = db[f_idx, t_idx]
    limit = max(1, int(MAX_PEAKS_PER_SEC * max(db.shape[1] * hop / float(sr), 1e-6)))
    keep = np.zeros(f_idx.shape[0], dtype=bool); fb = band[f_idx]
    for b in range(PEAK_BAND_COUNT):
        idx = np.nonzero(fb == b)[0]
        if idx.size > limit: idx = idx[np.argsort(-mags[idx], kind="stable")[:limit]]
        keep[idx] = True
    f_idx, t_idx = f_idx[keep].astype(np.int32), t_idx[keep].astype(np.int32)
    order = np.argsort(t_idx, kind="stable")
    return f_idx[order], t_idx[order]

def hashes_from_peaks(f_idx, t_idx, fan_out=FAN_OUT, min_dt=MIN_DT, max_dt=MAX_DT, freq_zone=FREQ_ZONE_BINS):
    if t_idx.shape[0] < 2: return np.zeros(0, np.uint64), np.zeros(0, np.uint32)
    t_idx, f_idx = t_idx.astype(np.int64), f_idx.astype(np.int64)
    out_h, out_t = [], []
    for i in range(t_idx.shape[0]):
        lo = int(np.searchsorted(t_idx, t_idx[i] + min_dt, side="left"))
        hi = int(np.searchsorted(t_idx, t_idx[i] + max_dt, side="right"))
        if hi <= lo: continue
        ok = np.abs(f_idx[lo:hi] - f_idx[i]) <= freq_zone
        if not ok.any(): continue
        pos = np.nonzero(ok)[0][:fan_out] + lo
        dt = t_idx[pos] - t_idx[i]
        out_h.append(((f_idx[i] & 1023) | ((f_idx[pos] & 1023) << 10) | ((dt & 63) << 20)).astype(np.uint64))
        out_t.append(np.full(pos.shape[0], t_idx[i], dtype=np.uint32))
    if not out_h: return np.zeros(0, np.uint64), np.zeros(0, np.uint32)
    return np.concatenate(out_h), np.concatenate(out_t)

def fingerprint(audio, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    f_idx, t_idx = find_peaks(spectrogram_db(audio, sr=sr, n_fft=n_fft, hop=hop), sr=sr, n_fft=n_fft, hop=hop)
    return hashes_from_peaks(f_idx, t_idx, fan_out=FAN_OUT)

Candidate = namedtuple("Candidate", ["video_id", "aligned_count", "offset", "margin_over_second"])

class FingerprintIndex:
    def __init__(self, hashes=None, video_ids=None, times=None, video_keys=None, titles=None,
                 sr=SAMPLE_RATE, hop=HOP, n_fft=N_FFT):
        self.hashes = np.asarray(hashes if hashes is not None else [], dtype=np.uint64)
        self.video_ids = np.asarray(video_ids if video_ids is not None else [], dtype=np.uint32)
        self.times = np.asarray(times if times is not None else [], dtype=np.uint32)
        self.video_keys = list(video_keys) if video_keys is not None else []
        self.titles = list(titles) if titles is not None else []
        self.sr, self.hop, self.n_fft = int(sr), int(hop), int(n_fft)
        self._sorted = bool(self.hashes.size == 0 or np.all(self.hashes[1:] >= self.hashes[:-1]))
        self._checked_size = -1

    def add_hashes(self, hashes, times, video_key, title=""):
        h, t = np.asarray(hashes, dtype=np.uint64), np.asarray(times, dtype=np.uint32)
        if h.size == 0: return 0
        if video_key in self.video_keys: vid = self.video_keys.index(video_key)
        else:
            vid = len(self.video_keys)
            self.video_keys.append(str(video_key)); self.titles.append(str(title or ""))
        self.hashes = np.concatenate([self.hashes, h])
        self.video_ids = np.concatenate([self.video_ids, np.full(h.size, vid, dtype=np.uint32)])
        self.times = np.concatenate([self.times, t])
        self._sorted, self._checked_size = False, -1
        return int(h.size)

    def finalize(self):
        if not self._sorted:
            order = np.argsort(self.hashes, kind="stable")
            self.hashes, self.video_ids, self.times = self.hashes[order], self.video_ids[order], self.times[order]
            self._sorted = True
        self._checked_size = self.hashes.size
        return self

    def _ensure_sorted(self):
        if self._sorted and self._checked_size == self.hashes.size: return self
        if self.hashes.size > 1 and not np.all(self.hashes[1:] >= self.hashes[:-1]): self._sorted = False
        if not self._sorted: self.finalize()
        self._checked_size = self.hashes.size
        return self

    def save(self, path):
        self._ensure_sorted()
        meta = json.dumps({"version": INDEX_VERSION, "sr": self.sr, "hop": self.hop, "n_fft": self.n_fft})
        np.savez(path, hashes=self.hashes.astype(np.uint64), video_ids=self.video_ids.astype(np.uint32),
                 times=self.times.astype(np.uint32), video_keys=np.array(self.video_keys, dtype="<U512"),
                 titles=np.array(self.titles, dtype="<U512"), meta=np.array([meta]))
        return path

    @classmethod
    def load(cls, path):
        d = np.load(path, allow_pickle=False)
        meta = json.loads(str(d["meta"][0]))
        return cls(hashes=d["hashes"], video_ids=d["video_ids"], times=d["times"],
                   video_keys=[str(x) for x in d["video_keys"]],
                   titles=[str(x) for x in d["titles"]] if "titles" in d.files else [],
                   sr=meta.get("sr", SAMPLE_RATE), hop=meta.get("hop", HOP), n_fft=meta.get("n_fft", N_FFT))

    def __len__(self): return int(self.hashes.size)

    @property
    def n_videos(self): return len(self.video_keys)

    def title_of(self, video_key):
        try: i = self.video_keys.index(video_key)
        except ValueError: return ""
        return self.titles[i] if i < len(self.titles) else ""

    def query(self, audio, top_k=3, sr=None):
        sr = self.sr if sr is None else sr
        if self.hashes.size == 0 or audio is None or len(audio) < self.n_fft: return []
        self._ensure_sorted()
        q_h, q_t = fingerprint(audio, sr=sr, n_fft=self.n_fft, hop=self.hop)
        if q_h.size == 0: return []
        left = np.searchsorted(self.hashes, q_h, side="left")
        counts = np.searchsorted(self.hashes, q_h, side="right") - left
        total = int(counts.sum())
        if total == 0: return []
        q_idx = np.repeat(np.arange(q_h.shape[0], dtype=np.int64), counts)
        rows = np.repeat(left.astype(np.int64), counts) + np.arange(total, dtype=np.int64) \
            - np.repeat(np.cumsum(counts) - counts, counts)
        vid = self.video_ids[rows].astype(np.int64)
        delta = q_t[q_idx].astype(np.int64) - self.times[rows].astype(np.int64)
        keep = (delta > -_KEY_OFFSET) & (delta < _KEY_OFFSET)
        if not keep.all():
            vid, delta = vid[keep], delta[keep]
            if vid.size == 0: return []
        uniq, cnt = np.unique(vid * _KEY_SPAN + (delta + _KEY_OFFSET), return_counts=True)
        bins_vid, bins_delta = uniq >> _KEY_BITS, (uniq & (_KEY_SPAN - 1)) - _KEY_OFFSET
        order = np.lexsort((-cnt, bins_vid)); sv = bins_vid[order]
        first = np.ones(sv.shape[0], dtype=bool); first[1:] = sv[1:] != sv[:-1]
        best = order[first]; best = best[np.argsort(-cnt[best], kind="stable")]
        out = []
        for rank, b in enumerate(best[:max(1, int(top_k))]):
            second = int(cnt[best[1]]) if rank == 0 and best.shape[0] > 1 else \
                int(cnt[best[0]]) if rank else 0
            vid_id = int(bins_vid[b])
            out.append(Candidate(
                video_id=self.video_keys[vid_id] if vid_id < len(self.video_keys) else str(vid_id),
                aligned_count=int(cnt[b]),
                offset=round(float(-bins_delta[b]) * self.hop / float(sr), 3),
                margin_over_second=round(float(cnt[b]) / float(max(second, 1)), 3)))
        return out

DENSITIES = {"low": (22, 3, 22.0), "medium": (32, 5, 20.0), "high": (45, 8, 18.0)}

def apply_density(name):
    global MAX_PEAKS_PER_SEC, FAN_OUT, PEAK_BAND_DB
    MAX_PEAKS_PER_SEC, FAN_OUT, PEAK_BAND_DB = DENSITIES[name]

def cookies_path():
    for p in ("cookies.txt", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")):
        if os.path.exists(p): return p
    raw = os.getenv("YT_COOKIES", "").strip()
    if raw:
        p = os.path.join(tempfile.gettempdir(), "cookies.txt")
        with open(p, "w", encoding="utf-8") as f: f.write(raw)
        return p
    return None

def ydl_opts(extra=None):
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 30, "retries": 3}
    c = cookies_path()
    if c: o["cookiefile"] = c
    if extra: o.update(extra)
    return o

def load_db(path):
    with open(path, encoding="utf-8") as f: data = json.load(f)
    items = data if isinstance(data, list) else data.get("videos", [])
    out = []
    for v in items:
        vid = v.get("video_id") or v.get("id") or ""
        if vid: out.append({"video_id": vid, "title": v.get("title", "")})
    return out

def fingerprint_file(path, full):
    if not full:
        return fingerprint(load_audio(path, max_seconds=QUERY_SECONDS))
    hs, ts, start = [], [], 0.0
    while True:
        audio = load_audio(path, max_seconds=60, start_seconds=start)
        if audio.size < SAMPLE_RATE: break
        h, t = fingerprint(audio)
        if h.size:
            hs.append(h); ts.append(t + int(start * SAMPLE_RATE / HOP))
        if audio.size < 60 * SAMPLE_RATE: break
        start += 60
    if not hs: return np.zeros(0, np.uint64), np.zeros(0, np.uint32)
    return np.concatenate(hs), np.concatenate(ts)

def build_index(db_path, out_path, full=False, limit=0):
    videos = load_db(db_path)
    if limit: videos = videos[:limit]
    idx = FingerprintIndex.load(out_path) if os.path.exists(out_path) else FingerprintIndex()
    done = set(idx.video_keys)
    print("Index has %d videos, %d hashes. Building %d videos, full=%s"
          % (idx.n_videos, len(idx), len(videos), full), flush=True)
    ok = fail = skip = 0
    for i, v in enumerate(videos, 1):
        vid, title = v["video_id"], v["title"]
        if vid in done:
            skip += 1; continue
        print("[%d/%d] %s %s" % (i, len(videos), vid, title[:60]), flush=True)
        try:
            with tempfile.TemporaryDirectory() as td:
                opts = ydl_opts({"format": "bestaudio/best", "outtmpl": os.path.join(td, "a.%(ext)s")})
                if not full: opts["download_ranges"] = lambda info, ydl: [{"start_time": 0, "end_time": QUERY_SECONDS}]
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download(["https://www.youtube.com/watch?v=" + vid])
                files = glob.glob(os.path.join(td, "a.*"))
                if not files: raise RuntimeError("no audio downloaded")
                h, t = fingerprint_file(files[0], full)
                n = idx.add_hashes(h, t, vid, title)
                print("  -> %d hashes" % n, flush=True)
                ok += 1
        except Exception as e:
            fail += 1
            print("  FAILED:", str(e)[:300], flush=True)
        if ok and ok % 10 == 0:
            idx.save(out_path); print("  saved checkpoint", flush=True)
    idx.save(out_path)
    print("Done. ok=%d failed=%d skipped=%d videos=%d hashes=%d -> %s"
          % (ok, fail, skip, idx.n_videos, len(idx), out_path), flush=True)

_INDEX = None
def get_index():
    global _INDEX
    if _INDEX is None:
        _INDEX = FingerprintIndex.load(INDEX_PATH) if os.path.exists(INDEX_PATH) else FingerprintIndex()
        print("Index loaded: %d videos, %d hashes" % (_INDEX.n_videos, len(_INDEX)), flush=True)
    return _INDEX

def tier_of(title):
    t = clean_ar(title)
    if "القران كامل" in t or "المصحف كامل" in t or "ختمه" in t: return 2
    if "جزء" in t and "كامل" in t: return 1
    return 0

def match_audio(path):
    idx = get_index()
    if len(idx) == 0: return None
    audio = load_audio(path, max_seconds=QUERY_SECONDS)
    cands = idx.query(audio, top_k=10)
    ok = [c for c in cands if c.aligned_count >= ACCEPT_MIN_ALIGNED]
    if ok:
        cands = sorted(ok, key=lambda c: (tier_of(idx.title_of(c.video_id)), -c.aligned_count)) \
            + [c for c in cands if c not in ok]
    for c in cands[:5]:
        print("Candidate %s aligned=%d offset=%.1f margin=%.2f tier=%d title=%s"
              % (c.video_id, c.aligned_count, c.offset, c.margin_over_second,
                 tier_of(idx.title_of(c.video_id)), idx.title_of(c.video_id)[:60]), flush=True)
    if not cands: return None
    best = cands[0]
    if best.aligned_count < ACCEPT_MIN_ALIGNED: return None
    title = idx.title_of(best.video_id)
    return title or best.video_id, "https://www.youtube.com/watch?v=" + best.video_id

def yt_search(query):
    try:
        with yt_dlp.YoutubeDL(ydl_opts({"extract_flat": True})) as ydl:
            info = ydl.extract_info("ytsearch5:" + query, download=False)
        for e in info.get("entries", []):
            if e and e.get("id"):
                return e.get("title", query), "https://www.youtube.com/watch?v=" + e["id"]
    except Exception as e:
        print("Search failed:", e, flush=True)
    return None

def identify(path, cache_key=""):
    if cache_key and cache_key in CACHE:
        print("Cache hit", flush=True); return tuple(CACHE[cache_key])
    result = None
    try: result = match_audio(path)
    except Exception as e: print("Match failed:", e, flush=True)
    surah = detect_surah(path)
    if result and surah and clean_ar(surah) not in clean_ar(result[0]) and tier_of(result[0]) == 0:
        print("Surah mismatch, title=%s heard=%s" % (result[0][:60], surah), flush=True)
        result = None
    if not result and surah:
        result = yt_search("سورة " + surah + " تلاوة")
    if result: cache_put(cache_key, result)
    return result

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    await update.message.reply_text("ابعت مقطع صوتي أو فيديو من تلاوة، وأنا أجيبلك التلاوة كاملة.")

async def handle_media(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.message
    media = msg.audio or msg.voice or msg.video or msg.document
    if not media: return
    key = getattr(media, "file_unique_id", "") or ""
    await msg.reply_text("بدوّر على التلاوة...")
    try:
        tg_file = await ctx.bot.get_file(media.file_id)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "in.bin")
            await tg_file.download_to_drive(path)
            result = await asyncio.to_thread(identify, path, key)
        if result:
            await msg.reply_text("%s\n%s" % result)
        else:
            await msg.reply_text("معرفتش أوصل للتلاوة دي. جرّب مقطع أطول شوية أو أوضح.")
    except Exception as e:
        print("Handle failed:", e, flush=True)
        await msg.reply_text("حصلت مشكلة وأنا بدوّر. جرّب تاني.")

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    await update.message.reply_text("ابعت المقطع الصوتي نفسه وأنا أدوّر عليه.")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--density", default="low", choices=list(DENSITIES))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--db", default="fingerprints.json")
    ap.add_argument("--out", default=INDEX_PATH)
    args = ap.parse_args()
    apply_density(args.density)
    if args.build:
        build_index(args.db, args.out, full=args.full, limit=args.limit)
        return
    if not TOKEN: raise SystemExit("BOT_TOKEN missing")
    get_index()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.AUDIO | filters.VOICE | filters.VIDEO | filters.Document.ALL, handle_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot running", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
