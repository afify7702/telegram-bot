import os, re, gc, json, math, time, base64, shutil, asyncio, tempfile, subprocess, urllib.request, zipfile, glob
import yt_dlp
from yt_dlp.utils import download_range_func
import librosa
import numpy as np
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
SESSION_CACHE = {"value": TG_SESSION}
SURE_SCORE = 0.75
SR = 22050
BASE = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = "/data/users.json" if os.path.isdir("/data") else "users.json"
CACHE_FILE = "/data/cache.json" if os.path.isdir("/data") else "cache.json"
LAST_RANKED = []
CHANNEL_URL = "https://www.youtube.com/@mohoobada"

try:
    with open(USERS_FILE, encoding="utf-8") as f: USERS = set(json.load(f))
except Exception: USERS = set()
try:
    with open(CACHE_FILE, encoding="utf-8") as f:
        CACHE = {k: v for k, v in json.load(f).items() if k.startswith("v3:")}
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

def tier_of(title):
    t = clean_ar(title)
    if "full version" in t or "المصحف" in t or "ختمه" in t:
        return 2
    if "القران" in t and "كامل" in t:
        return 2
    if "جزء" in t:
        return 1
    return 0

def shown_score(score, second):
    gap = score - second
    if score >= 0.55 and gap >= 0.03:
        return min(99.99, 98 + (score - 0.55) * 4 + gap * 10)
    return min(96.99, 95 + max(0, score - 0.30) * 6 + max(0, gap) * 10)

def timed_link(link, start):
    start = int(start or 0)
    if start <= 0 or "youtu" not in link:
        return link
    return link + ("&" if "?" in link else "?") + "t=%ds" % start

def format_result(result):
    title, link = result[0], result[1]
    start = int(result[3]) if len(result) > 3 and result[3] else 0
    text = "✅ لقيتها:\n\n%s\n" % title
    if start > 0:
        text += "\n⏱️ المقطع بيبدأ عند %d:%02d من التلاوة الكاملة\n" % (start // 60, start % 60)
    text += "\n🔗 رابط التلاوة:\n%s\n\n📺 قناة الشيخ الرسمية:\n%s" % (
        timed_link(link, start), CHANNEL_URL)
    return text

def result_markup(result):
    start = int(result[3]) if len(result) > 3 and result[3] else 0
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ التلاوة الكاملة", url=timed_link(result[1], start)),
        InlineKeyboardButton("📺 قناة الشيخ الرسمية", url=CHANNEL_URL),
    ]])

def cache_key_for_url(url):
    u = url.strip()
    m = re.search(r"t\.me/([A-Za-z0-9_]+)/(\d+)", u)
    if m: return "tg:%s/%s" % (m.group(1).lower(), m.group(2))
    m = re.search(r"(?:youtube\.com/(?:watch\?[^#]*v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})", u)
    if m: return "yt:" + m.group(1)
    m = re.search(r"tiktok\.com/.*?/video/(\d+)", u)
    if m: return "tt:" + m.group(1)
    m = re.search(r"instagram\.com/(?:reel|reels|p|tv)/([\w-]+)", u)
    if m: return "ig:" + m.group(1)
    m = re.search(r"(?:facebook\.com|fb\.watch)/.*?(?:videos/|watch/?\?v=|reel/|share/r/)(\d+)", u)
    if m: return "fb:" + m.group(1)
    m = re.search(r"(?:twitter\.com|x\.com)/\w+/status/(\d+)", u)
    if m: return "x:" + m.group(1)
    u = re.sub(r"[?&](utm_\w+|si|feature|igsh|_t|_r|fbclid|gclid)=[^&]*", "", u)
    return u.rstrip("/?&").lower()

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

def load_db():
    roots = [os.getcwd(), BASE, os.path.dirname(BASE)]
    for root in roots:
        p = os.path.join(root, "fingerprints.json")
        if os.path.exists(p):
            print("Loading fingerprints from", p, flush=True)
            with open(p, encoding="utf-8") as f: return json.load(f)
    for root in roots:
        for p in sorted(glob.glob(os.path.join(root, "fingerprints*.zip"))):
            with zipfile.ZipFile(p) as z:
                names = [n for n in z.namelist() if n.endswith(".json")]
                if names:
                    print("Loading fingerprints from", p, names[0], flush=True)
                    return json.loads(z.read(names[0]).decode("utf-8"))
    return []

DB = load_db()
print("Loaded", len(DB), flush=True)

if DB:
    count = 0
    total = None
    total_sq = None
    for item in DB:
        fps = item.get("fingerprints")
        if not fps: continue
        arr = np.array(fps, dtype=np.float64)[:, 1:]
        if total is None:
            total = np.zeros(arr.shape[1])
            total_sq = np.zeros((arr.shape[1], arr.shape[1]))
        count += len(arr)
        total += arr.sum(axis=0)
        total_sq += arr.T @ arr
    mean64 = total / count
    cov = total_sq / count - np.outer(mean64, mean64)
    vals, vecs = np.linalg.eigh(cov)
    floor = np.median(vals) * 0.05
    vals = np.maximum(vals, floor)
    W = vecs @ np.diag(1.0 / np.sqrt(vals)) @ vecs.T
    MEAN = mean64.astype(np.float32)
    W = W.astype(np.float32)
    del total, total_sq, mean64, cov, vals, vecs
else:
    MEAN = None
    W = None

def norm(mat):
    mat = np.array(mat, dtype=np.float32)
    mat = mat[:, 1:]
    mat = (mat - MEAN) @ W
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(n, 1e-9)

def diff_norm(mat):
    d = np.diff(mat, axis=0)
    n = np.linalg.norm(d, axis=1, keepdims=True)
    return d / np.maximum(n, 1e-9)

DB_NORM = []
for item in DB:
    fps = item.get("fingerprints")
    if fps:
        arr = norm(fps)
        DB_NORM.append((
            arr.astype(np.float16),
            diff_norm(arr).astype(np.float16),
            item.get("youtube_link", ""),
            item.get("title", ""),
        ))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

async def tg_client():
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    client = TelegramClient(StringSession(SESSION_CACHE["value"] or None), API_ID, API_HASH)
    await client.connect()
    if not await client.is_user_authorized():
        await client.sign_in(bot_token=TOKEN)
        SESSION_CACHE["value"] = client.session.save()
        print("Session cached", flush=True)
    return client

async def tg_parallel(get_msg, out):
    client = await tg_client()
    try:
        msg = await get_msg(client)
        total = msg.file.size if msg.file else 0
        print("Size MB:", round(total / 1000000, 1), flush=True)
    finally:
        await client.disconnect()
    req = 524288
    parts = 8 if total > 8000000 else 1
    bounds = [0] + [((total * i // parts) // req) * req for i in range(1, parts)] + [total]
    ranges = [(bounds[i], bounds[i + 1]) for i in range(parts) if bounds[i + 1] > bounds[i]]
    print("Parts:", len(ranges), flush=True)
    async def download_part(index, start, end):
        c = await tg_client()
        try:
            part_msg = await get_msg(c)
            part_path = out + ".part" + str(index)
            need = end - start
            got = 0
            with open(part_path, "wb") as f:
                async for chunk in c.iter_download(part_msg.media, offset=start, request_size=req):
                    if got + len(chunk) > need:
                        chunk = chunk[:need - got]
                    f.write(chunk)
                    got += len(chunk)
                    if got >= need:
                        break
            return part_path
        finally:
            await c.disconnect()
    part_paths = await asyncio.gather(*[download_part(i, s, e) for i, (s, e) in enumerate(ranges)])
    with open(out, "wb") as dst:
        for part_path in part_paths:
            with open(part_path, "rb") as f:
                shutil.copyfileobj(f, dst)
            os.remove(part_path)
    print("Downloaded MB:", round(os.path.getsize(out) / 1000000, 1), flush=True)
    return out

def tg_download(url, out):
    m = re.search(r"t\.me/([A-Za-z0-9_]+)/(\d+)", url)
    if not m:
        raise Exception("لينك تيليجرام مش مفهوم")
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    channel = m.group(1)
    msg_id = int(m.group(2))
    print("Telegram:", channel, msg_id, flush=True)
    async def get_msg(client):
        entity = await client.get_entity(channel)
        msg = await client.get_messages(entity, ids=msg_id)
        if not msg or not msg.media:
            raise Exception("ملقيتش فيديو في اللينك")
        return msg
    path = asyncio.run(tg_parallel(get_msg, out))
    if not path or not os.path.exists(out):
        raise Exception("الفيديو منزلش")
    return out

def tg_download_message(chat_id, message_id, out):
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    print("Telegram message:", chat_id, message_id, flush=True)
    async def get_msg(client):
        entity = await client.get_entity(chat_id)
        msg = await client.get_messages(entity, ids=message_id)
        if not msg or not msg.media:
            raise Exception("ملقيتش الفيديو في الرسالة")
        return msg
    return asyncio.run(tg_parallel(get_msg, out))

def to_wav(src, folder, name="audio.wav", audio_filter=None):
    wav = os.path.join(folder, name)
    cmd = [FFMPEG, "-y", "-v", "error", "-i", src, "-vn", "-t", "90"]
    if audio_filter:
        cmd += ["-af", audio_filter]
    cmd += ["-ar", str(SR), "-ac", "1", wav]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    ok = r.returncode == 0 and os.path.exists(wav) and os.path.getsize(wav) > 10000
    if not ok:
        lines = (r.stderr or "").splitlines()
        err = lines[-1] if lines else "ملف تالف"
        raise Exception("مفيش صوت: " + err)
    return wav

def fp_sets(wav):
    y, _ = librosa.load(wav, sr=SR, mono=True)
    if len(y) < SR * 3:
        raise Exception("الصوت قصير اوي")
    print("Audio sec:", round(len(y) / SR, 1), flush=True)
    mfcc = librosa.feature.mfcc(y=y, sr=SR)
    hop = 512
    chunk_frames = int(10 * SR / hop)
    step_frames = int(5 * SR / hop)
    csum = np.zeros((mfcc.shape[0], mfcc.shape[1] + 1), dtype=np.float64)
    np.cumsum(mfcc, axis=1, out=csum[:, 1:])
    sets = []
    for offset in [0, 0.5, 1.0, 1.5, 2.0]:
        pos = int(offset * SR / hop)
        fps = []
        while pos + chunk_frames <= mfcc.shape[1] and len(fps) < 80:
            seg_mean = (csum[:, pos + chunk_frames] - csum[:, pos]) / chunk_frames
            fps.append(seg_mean)
            pos += step_frames
        if not fps:
            fps.append(np.mean(mfcc, axis=1))
        sets.append(fps)
    return sets

def window_scores(old, new):
    windows = np.lib.stride_tricks.sliding_window_view(old, (len(new), old.shape[1]))[:, 0]
    return np.einsum("snd,nd->sn", windows, new, optimize=True)

def score_all(fps, candidates=None):
    new = norm(fps)
    new_d = diff_norm(new)
    out = {}
    keep = max(1, int(len(new) * 0.7))
    indices = candidates if candidates is not None else range(len(DB_NORM))
    for idx in indices:
        entry = DB_NORM[idx]
        old = entry[0].astype(np.float32)
        if len(old) < len(new): continue
        per = window_scores(old, new)
        per.sort(axis=1)
        scores = per[:, -keep:].mean(axis=1)
        if len(new_d) > 0:
            old_d = entry[1].astype(np.float32)
            if len(old_d) >= len(new_d):
                dper = window_scores(old_d, new_d)
                scores = 0.5 * scores + 0.5 * dper.mean(axis=1)[:len(scores)]
        pos = int(np.argmax(scores))
        s = float(scores[pos]) - 0.03 * math.log10(max(len(scores), 1))
        out[idx] = (s, pos)
    return out

def find_match(sets):
    global LAST_RANKED
    if not DB_NORM:
        return None, "", 0, 0, 0
    coarse = score_all(sets[len(sets) // 2])
    candidates = [idx for idx, _ in
                  sorted(coarse.items(), key=lambda x: x[1][0], reverse=True)[:20]]
    print("Candidates:", len(candidates), flush=True)
    best = {}
    for i, fps in enumerate(sets):
        offset = [0, 0.5, 1.0, 1.5, 2.0][i]
        for idx, (s, pos) in score_all(fps, candidates).items():
            if idx not in best or s > best[idx][0]:
                best[idx] = (s, max(0, int(pos * 5 - offset)))
    ranked = sorted(best.items(),
                    key=lambda x: x[1][0] - 0.03 * tier_of(DB_NORM[x[0]][3]),
                    reverse=True)
    LAST_RANKED = [(DB_NORM[idx][2], DB_NORM[idx][3], s, start)
                   for idx, (s, start) in ranked]
    for link, title, s, start in LAST_RANKED[:5]:
        print("RANK", round(s, 4), "at", start, "tier", tier_of(title), title, flush=True)
    if not ranked:
        return None, "", 0, 0, 0
    top_idx, (top_score, top_start) = ranked[0]
    second_score = ranked[1][1][0] if len(ranked) > 1 else 0
    print("full", round(top_score, 4), "second", round(second_score, 4), DB_NORM[top_idx][3], flush=True)
    if top_score >= 0.75:
        close = [idx for idx, (s, _) in ranked if s >= top_score - 0.03]
        chosen = min(close, key=lambda i: (tier_of(DB_NORM[i][3]), i))
        print("chosen:", chosen, DB_NORM[chosen][3], flush=True)
        return DB_NORM[chosen][2], DB_NORM[chosen][3], top_score, second_score, best[chosen][1]
    if top_score > 0.55 and top_score - second_score >= 0.03:
        return DB_NORM[top_idx][2], DB_NORM[top_idx][3], top_score, second_score, top_start
    print("doubt, voting...", flush=True)
    windows = []
    for fps in sets[::2]:
        if len(fps) <= 6:
            windows.append((fps, 0))
        else:
            starts = list(range(0, len(fps) - 5, 3))
            if starts[-1] != len(fps) - 6:
                starts.append(len(fps) - 6)
            for st in starts:
                windows.append((fps[st:st + 6], st))
    points = {}
    for win, start in windows:
        ranked_win = sorted(score_all(win, candidates).items(), key=lambda x: x[1][0], reverse=True)
        for rank, (idx, (s, pos)) in enumerate(ranked_win[:10]):
            add = (10 - rank) * max(0.0, s - 0.30) ** 2 * 10
            key = (idx, pos - start)
            points[key] = points.get(key, 0) + add
    per_video = {}
    for (idx, off), p in points.items():
        per_video[idx] = max(per_video.get(idx, 0), p)
    vote = sorted(per_video.items(), key=lambda x: x[1], reverse=True)
    for idx, p in vote[:5]:
        print("VOTE", round(p, 2), DB_NORM[idx][3], flush=True)
    if not vote:
        return None, "", 0, 0, 0
    win_idx, win_points = vote[0]
    second_points = vote[1][1] if len(vote) > 1 else 0
    ratio = win_points / max(second_points, 0.01)
    close = [idx for idx, p in vote if p >= win_points / 1.10
             and best.get(idx, (0, 0))[0] >= best.get(win_idx, (0, 0))[0] - 0.03]
    if close:
        win_idx = min(close, key=lambda i: (tier_of(DB_NORM[i][3]), i))
    link, title = DB_NORM[win_idx][2], DB_NORM[win_idx][3]
    full, start_sec = best.get(win_idx, (0, 0))
    print("winner", title, "ratio", round(ratio, 3), "full", round(full, 4), "at", start_sec, flush=True)
    if full >= 0.75 or (ratio >= 1.20 and full >= 0.35):
        score = max(full, 0.62 + min(0.30, ratio - 1.20))
        return link, title, score, score - 0.05, start_sec
    print("Not in DB", flush=True)
    return None, "", full, full, 0

def match_engine(src):
    with tempfile.TemporaryDirectory() as folder:
        t0 = time.time()
        wav = to_wav(src, folder)
        sets = fp_sets(wav)
        print("Time fingerprint:", round(time.time() - t0, 1), flush=True)
        t0 = time.time()
        best = find_match(sets)
        print("Time match:", round(time.time() - t0, 1), flush=True)
        if best[0] and best[2] >= 0.75:
            return best
        print("Trying echo filter...", flush=True)
        try:
            filtered = to_wav(src, folder, "filtered.wav",
                              "highpass=f=90,lowpass=f=7000,afftdn=nf=-30:tn=1,acompressor=threshold=-18dB:ratio=4:attack=5:release=100")
            result = find_match(fp_sets(filtered))
        except Exception as e:
            print("Echo filter failed:", e, flush=True)
            return best
        print("Echo filter score:", round(result[2], 4), flush=True)
        return result if result[2] > best[2] else best

def cookies_path():
    for p in ("cookies.txt", os.path.join(BASE, "cookies.txt")):
        if os.path.exists(p): return p
    raw = os.getenv("YT_COOKIES", "").replace("\\n", "\n").strip()
    if raw:
        p = os.path.join(tempfile.gettempdir(), "cookies.txt")
        with open(p, "w", encoding="utf-8") as f: f.write(raw)
        return p
    return None

def ydl_opts(extra=None):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 30, "retries": 3, "ffmpeg_location": FFMPEG}
    c = cookies_path()
    if c: opts["cookiefile"] = c
    if extra: opts.update(extra)
    return opts

def download_link(url, folder):
    if "t.me/" in url:
        out = os.path.join(folder, "link.mp4")
        return tg_download(url, out)
    base = {"format": "worst[height<=360]/worstvideo[height<=360]+worstaudio/worst",
            "outtmpl": os.path.join(folder, "link.%(ext)s")}
    try:
        opts = ydl_opts(dict(base, download_ranges=download_range_func(None, [(0, 60)]),
                             force_keyframes_at_cuts=False))
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as e:
        print("Partial download failed, retrying full:", e, flush=True)
        for f in glob.glob(os.path.join(folder, "link.*")): os.remove(f)
        with yt_dlp.YoutubeDL(ydl_opts(base)) as ydl:
            ydl.download([url])
    files = glob.glob(os.path.join(folder, "link.*"))
    if not files: raise RuntimeError("no file downloaded from link")
    return files[0]

def identify(path, cache_key=""):
    key = "v3:" + cache_key if cache_key else ""
    if key and key in CACHE:
        print("Cache hit", flush=True); return tuple(CACHE[key])
    found = None
    try: found = match_engine(path)
    except Exception as e: print("Match failed:", e, flush=True)
    result = (found[1], found[0], shown_score(found[2], found[3]), found[4]) if found and found[0] else None
    score = found[2] if found else 0
    if result:
        surah = detect_surah(path)
        if surah and clean_ar(surah) not in clean_ar(result[0]) and tier_of(result[0]) == 0:
            print("Surah mismatch, title=%s heard=%s" % (result[0][:60], surah), flush=True)
            alt = None
            for link, title, s, start in LAST_RANKED:
                if clean_ar(surah) in clean_ar(title) and s >= 0.35 and s >= score - 0.20:
                    alt = (title, link, shown_score(s, s - 0.05), start)
                    print("Surah alternative:", round(s, 4), title, flush=True)
                    break
            if not alt:
                return None
            result = alt
        cache_put(key, result)
    return result

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    await update.message.reply_text(
        "أهلاً بيك في بوت الشيخ محمد عبادة\n\n"
        "ابعت المقطع الصوتي نفسه أو لينك التلاوة وأنا أدوّر عليه 🔍"
    )

async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    if ADMIN_ID and update.effective_user.id != ADMIN_ID:
        return
    await update.message.reply_text("عدد المستخدمين كلهم: %d" % len(USERS))

async def handle_media(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.message
    media = msg.audio or msg.voice or msg.video or msg.video_note or msg.document
    if not media: return
    key = getattr(media, "file_unique_id", "") or ""
    if key and "v3:" + key in CACHE:
        await msg.reply_text(format_result(CACHE["v3:" + key]),
                             reply_markup=result_markup(CACHE["v3:" + key]))
        return
    size = getattr(media, "file_size", 0) or 0
    print("Received media MB:", round(size / 1000000, 1), flush=True)
    status = await msg.reply_text("جاري البحث... 🔍")
    try:
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "in.bin")
            if size > 8000000 and API_ID and API_HASH:
                await asyncio.to_thread(tg_download_message, msg.chat_id, msg.message_id, path)
            elif size > 20 * 1024 * 1024:
                await status.edit_text("⚠️ الملف أكبر من 20 ميجا، ابعت لينكه بدل الملف.")
                return
            else:
                tg_file = await ctx.bot.get_file(media.file_id)
                await tg_file.download_to_drive(path)
            result = await asyncio.to_thread(identify, path, key)
        if result:
            await status.edit_text(format_result(result),
                                   reply_markup=result_markup(result))
        else:
            await status.edit_text("لم أجد هذه التلاوة في قناة الشيخ")
    except Exception as e:
        print("Handle failed:", e, flush=True)
        await status.edit_text("⚠️ حصلت مشكلة وأنا بدوّر. جرّب تاني.")

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.message
    m = re.search(r"https?://\S+", msg.text or "")
    if not m:
        await msg.reply_text("ابعت المقطع الصوتي نفسه أو لينك التلاوة وأنا أدوّر عليه 🔍")
        return
    url = m.group(0).rstrip(").,")
    key = cache_key_for_url(url)
    if key and "v3:" + key in CACHE:
        await msg.reply_text(format_result(CACHE["v3:" + key]),
                             reply_markup=result_markup(CACHE["v3:" + key]))
        return
    status = await msg.reply_text("جاري البحث... 🔍")
    try:
        with tempfile.TemporaryDirectory() as td:
            path = await asyncio.to_thread(download_link, url, td)
            result = await asyncio.to_thread(identify, path, key)
        if result:
            await status.edit_text(format_result(result),
                                   reply_markup=result_markup(result))
        else:
            await status.edit_text("لم أجد هذه التلاوة في قناة الشيخ")
    except Exception as e:
        print("Link failed:", url, e, flush=True)
        await status.edit_text("⚠️ معرفتش أنزّل من اللينك ده. اتأكد إنه شغال وجرّب تاني.")

def main():
    if not TOKEN: raise SystemExit("BOT_TOKEN missing")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(MessageHandler(filters.AUDIO | filters.VOICE | filters.VIDEO | filters.VIDEO_NOTE | filters.Document.ALL, handle_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot running", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
