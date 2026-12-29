import os
import re
import gc
import json
import time
import math
import base64
import shutil
import asyncio
import tempfile
import subprocess
import urllib.request

import yt_dlp
import numpy as np
import librosa
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SESSION_CACHE = {"value": TG_SESSION}
SR = 22050
CHUNK = SR * 10
STEP = SR * 5
USERS_FILE = "/data/users.json" if os.path.isdir("/data") else "users.json"
CACHE_FILE = "/data/cache.json" if os.path.isdir("/data") else "cache.json"
try:
    with open(USERS_FILE, encoding="utf-8") as f:
        USERS = set(json.load(f))
except Exception:
    USERS = set()
try:
    with open(CACHE_FILE, encoding="utf-8") as f:
        CACHE = json.load(f)
except Exception:
    CACHE = {}

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def clean_ar(t):
    t = re.sub(r"[ًٌٍَُِّْٰـ]", "", t or "")
    t = re.sub(r"[أإآ]", "ا", t)
    return t.replace("ة", "ه").replace("ى", "ي")

def surah_of(text):
    ct = clean_ar(text)
    found = ""
    for name in SURAHS:
        if clean_ar(name) in ct and len(name) > len(found):
            found = name
    return found

def detect_surah(wav):
    if not GEMINI_KEY or not wav:
        print("Verse check skipped: no GEMINI_API_KEY", flush=True)
        return ""
    try:
        clip = os.path.join(os.path.dirname(wav), "verse.mp3")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", wav, "-t", "30", "-ac", "1", "-ar", "16000", "-b:a", "32k", clip], check=True, timeout=60)
        with open(clip, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        body = json.dumps({"contents": [{"parts": [
            {"text": "اسمع التلاوة وحدد اسم السورة فقط، كلمة أو كلمتين، من غير أي شرح. لو مش متأكد اكتب: مش عارف"},
            {"inline_data": {"mime_type": "audio/mp3", "data": b64}},
        ]}]}).encode()
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=" + GEMINI_KEY,
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read().decode())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        surah = surah_of(text)
        print("Verse check:", text.strip(), "->", surah, flush=True)
        return surah
    except Exception as e:
        print("Verse check failed:", e, flush=True)
        return ""

def remember(update):
    if update.effective_user:
        uid = update.effective_user.id
        if uid not in USERS:
            USERS.add(uid)
            try:
                with open(USERS_FILE, "w", encoding="utf-8") as f:
                    json.dump(sorted(USERS), f)
            except Exception as e:
                print("Users save failed:", e, flush=True)

def cache_put(key, result):
    if not key or not result[0]:
        return
    CACHE[key] = list(result)
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(CACHE, f, ensure_ascii=False)
    except Exception as e:
        print("Cache save failed:", e, flush=True)

try:
    if os.path.exists("fingerprints.json"):
        with open("fingerprints.json", encoding="utf-8") as f:
            DB = json.load(f)
    else:
        import zipfile
        with zipfile.ZipFile("fingerprints.zip") as z:
            name = [n for n in z.namelist() if n.endswith(".json")][0]
            DB = json.loads(z.read(name).decode("utf-8"))
    print("Loaded", len(DB), flush=True)
except Exception as e:
    DB = []
    print("No DB:", e, flush=True)

if DB:
    count = 0
    total = None
    total_sq = None
    for item in DB:
        fps = item.get("fingerprints")
        if not fps:
            continue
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
            item["youtube_link"],
            item.get("title", ""),
            item.get("channel", ""),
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
    part_size = math.ceil(total / parts / req) * req
    ranges = []
    start = 0
    while start < total:
        ranges.append((start, min(total, start + part_size)))
        start += part_size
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

def download(url, folder):
    if "t.me/" in url:
        out = os.path.join(folder, "input.mp4")
        return tg_download(url, out)
    import glob, stat, zipfile
    bun_path = os.path.abspath("bun-linux-x64-baseline/bun")
    if not os.path.exists(bun_path):
        print("بنزل Bun...", flush=True)
        urllib.request.urlretrieve("https://github.com/oven-sh/bun/releases/download/bun-v1.3.14/bun-linux-x64-baseline.zip", "bun.zip")
        with zipfile.ZipFile("bun.zip") as z:
            z.extractall(".")
        os.chmod(bun_path, os.stat(bun_path).st_mode | stat.S_IEXEC)
        print("Bun جاهز", flush=True)
    cookie_path = None
    ck = os.getenv("YT_COOKIES", "").replace("\\n", "\n").strip()
    if ck:
        pattern = r"(#HttpOnly_)?(\.?[\w.-]+\.[a-z]{2,})\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)"
        lines = []
        for m in re.finditer(pattern, ck):
            prefix = m.group(1) or ""
            lines.append(prefix + "\t".join(m.groups()[1:]))
        cookie_path = os.path.join(folder, "cookies.txt")
        with open(cookie_path, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")
        print("الكوكيز جاهزة:", len(lines), flush=True)
    base = os.path.join(folder, "input")
    opts = {"js_runtimes": {"bun": {"path": bun_path}}, "ffmpeg_location": FFMPEG, "format": "249/139/250/140/bestaudio", "outtmpl": base + ".%(ext)s", "quiet": True, "noprogress": True, "noplaylist": True, "concurrent_fragment_downloads": 8}
    if cookie_path:
        opts["cookiefile"] = cookie_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = [p for p in glob.glob(base + ".*") if os.path.getsize(p) > 10000]
    if not files:
        raise Exception("الملف منزلش")
    print("نزل الشورتس تمام", flush=True)
    return max(files, key=os.path.getsize)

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
    keep = len(new) if len(new) <= 4 else max(1, int(len(new) * 0.7))
    indexes = candidates if candidates is not None else range(len(DB_NORM))
    for idx in indexes:
        entry = DB_NORM[idx]
        old = entry[0].astype(np.float32)
        if len(old) < len(new):
            continue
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

CHANNEL_RANK = {
    "https://www.youtube.com/@mohoobada/videos": 0,
    "https://www.youtube.com/@telawaatmoobada/videos": 1,
    "https://www.youtube.com/@shiekh_muhammad_obada/videos": 2,
}

def channel_rank(idx):
    return CHANNEL_RANK.get(DB_NORM[idx][4], 99)

def find_match(sets, wav=None):
    pre = score_all(sets[len(sets) // 2])
    candidates = [idx for idx, _ in sorted(pre.items(), key=lambda x: x[1][0], reverse=True)[:30]]
    print("candidates:", len(candidates), flush=True)
    best = {}
    for fps in sets:
        for idx, (s, pos) in score_all(fps, candidates).items():
            if idx not in best or s > best[idx]:
                best[idx] = s
    ranked = sorted(best.items(), key=lambda x: x[1], reverse=True)
    if not ranked:
        return None, "", 0, 0
    top_idx, top_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    print("full", round(top_score, 4), "second", round(second_score, 4), DB_NORM[top_idx][3], flush=True)
    if top_score >= 0.75:
        close = [idx for idx, s in ranked if s >= top_score - 0.01]
        official = min(close, key=lambda idx: (channel_rank(idx), -best[idx]))
        if channel_rank(official) < channel_rank(top_idx):
            print("prefer official:", DB_NORM[official][3], flush=True)
            return DB_NORM[official][2], DB_NORM[official][3], best[official], second_score
    if top_score >= 0.75 and top_score - second_score >= 0.02:
        return DB_NORM[top_idx][2], DB_NORM[top_idx][3], top_score, second_score
    if top_score > 0.55 and top_score - second_score >= 0.03:
        return DB_NORM[top_idx][2], DB_NORM[top_idx][3], top_score, second_score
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
        return None, "", 0, 0
    win_idx, win_points = vote[0]
    second_points = vote[1][1] if len(vote) > 1 else 0
    ratio = win_points / max(second_points, 0.01)
    close_vote = [
        idx for idx, p in vote
        if p >= win_points / 1.02 and best.get(idx, 0) >= best.get(win_idx, 0) - 0.01
    ]
    if close_vote:
        win_idx = min(close_vote, key=lambda idx: (channel_rank(idx), -per_video[idx]))
    verse_ok = False
    detected = detect_surah(wav)
    if detected:
        same = [(idx, p) for idx, p in vote if surah_of(DB_NORM[idx][3]) == detected]
        if same:
            if surah_of(DB_NORM[win_idx][3]) != detected:
                print("Verse override:", DB_NORM[win_idx][3], "->", DB_NORM[same[0][0]][3], flush=True)
                win_idx, win_points = same[0]
            verse_ok = True
        else:
            print("No", detected, "in top 30, expanding...", flush=True)
            pool = [i for i in range(len(DB_NORM)) if surah_of(DB_NORM[i][3]) == detected]
            scored = score_all(sets[len(sets) // 2], pool)
            if scored:
                idx, (s, pos) = max(scored.items(), key=lambda x: x[1][0])
                print("Expanded best", round(s, 4), DB_NORM[idx][3], flush=True)
                if s >= 0.30:
                    return DB_NORM[idx][2], DB_NORM[idx][3], max(s, 0.62), max(s, 0.62) - 0.05
            return None, "", 0, 0
    link, title = DB_NORM[win_idx][2], DB_NORM[win_idx][3]
    full = best.get(win_idx, 0)
    print("winner", title, "ratio", round(ratio, 3), "full", round(full, 4), flush=True)
    if verse_ok and win_points >= 3:
        score = max(full, 0.62)
        return link, title, score, score - 0.05
    if full >= 0.75 or (ratio >= 1.20 and full >= 0.35):
        score = max(full, 0.62 + min(0.30, ratio - 1.20))
        return link, title, score, score - 0.05
    print("Not in DB", flush=True)
    return None, "", full, full

def shown_score(score, second):
    gap = score - second
    if score >= 0.55 and gap >= 0.03:
        return min(99.99, 98 + (score - 0.55) * 4 + gap * 10)
    return min(96.99, 95 + max(0, score - 0.30) * 6 + max(0, gap) * 10)

def process_file(src, folder):
    t0 = time.time()
    wav = to_wav(src, folder)
    sets = fp_sets(wav)
    print("Time fingerprint:", round(time.time() - t0, 1), flush=True)
    t0 = time.time()
    best = find_match(sets, wav)
    print("Time match:", round(time.time() - t0, 1), flush=True)
    if best[0] and best[2] >= 0.65:
        return best
    print("Trying echo filter...", flush=True)
    try:
        filtered = to_wav(src, folder, "filtered.wav", "highpass=f=90,lowpass=f=7000,afftdn=nf=-30:tn=1,acompressor=threshold=-18dB:ratio=4:attack=5:release=100")
        result = find_match(fp_sets(filtered), filtered)
    except Exception as e:
        print("Echo filter failed:", e, flush=True)
        return best
    print("Echo filter score:", round(result[2], 4), flush=True)
    return result if result[2] > best[2] else best

def process(url):
    with tempfile.TemporaryDirectory() as folder:
        t0 = time.time()
        src = download(url, folder)
        print("Time download:", round(time.time() - t0, 1), flush=True)
        return process_file(src, folder)

async def reply_result(update, result):
    msg = update.effective_message
    if not msg:
        return
    link, title, score, second = result
    if link:
        await msg.reply_text(f"لقيتها ✅\n{title}\nنسبة التطابق: {shown_score(score, second):.2f}%\n{link}")
    else:
        await msg.reply_text("لم أجد هذه التلاوة في قناة الشيخ ❌")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg:
        return
    await msg.reply_text("أهلاً بك في بوت الشيخ محمد عبادة\nابعت لينك يوتيوب أو تيليجرام، أو ابعت الفيديو نفسه، وأنا أجيبلك لينكه الأصلي على يوتيوب.")

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    if not update.effective_user or update.effective_user.id != ADMIN_ID:
        return
    msg = update.effective_message
    if not msg:
        return
    await msg.reply_text(f"عدد المستخدمين: {len(USERS)}")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg or not msg.text:
        return
    text = msg.text.strip()
    m = re.search(r"https?://\S+", text)
    if not m:
        await msg.reply_text("ابعت لينك أو فيديو.")
        return
    url = m.group(0)
    cache_key = "v2:" + url
    if cache_key in CACHE and CACHE[cache_key][2] >= 0.75:
        print("Cache hit:", url, flush=True)
        await reply_result(update, CACHE[cache_key])
        return
    await msg.reply_text("جاري البحث... 🔍")
    try:
        result = await asyncio.to_thread(process, url)
        cache_put(cache_key, result)
        await reply_result(update, result)
    except Exception as e:
        print("Error:", e, flush=True)
        await msg.reply_text("حصلت مشكلة: " + str(e))

async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg:
        return
    media = msg.video or msg.document or msg.audio or msg.voice or msg.video_note
    if not media:
        return
    key = getattr(media, "file_unique_id", None)
    if key and key in CACHE and CACHE[key][2] >= 0.75:
        print("Cache hit:", key, flush=True)
        await reply_result(update, CACHE[key])
        return
    size = getattr(media, "file_size", 0) or 0
    print("Received media MB:", round(size / 1000000, 1), flush=True)
    await msg.reply_text("جاري البحث... 🔍")
    try:
        with tempfile.TemporaryDirectory() as folder:
            src = os.path.join(folder, "input.mp4")
            t0 = time.time()
            await asyncio.to_thread(tg_download_message, msg.chat_id, msg.message_id, src)
            print("Time download:", round(time.time() - t0, 1), flush=True)
            result = await asyncio.to_thread(process_file, src, folder)
        cache_put(key, result)
        await reply_result(update, result)
    except Exception as e:
        print("Error:", e, flush=True)
        await msg.reply_text("حصلت مشكلة: " + str(e))

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO | filters.AUDIO | filters.VOICE | filters.VIDEO_NOTE, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
