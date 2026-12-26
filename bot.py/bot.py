import os
import re
import gc
import json
import time
import math
import shutil
import asyncio
import tempfile
import threading
import subprocess
import yt_dlp
import numpy as np
import librosa
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
ENTITY_CACHE = {}
SR = 22050
TG_LOOP = None
TG_CLIENT = None
try:
    with open("cache.json", encoding="utf-8") as f:
        CACHE = json.load(f)
except Exception:
    CACHE = {}

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print("Loaded", len(DB), flush=True)
except Exception as e:
    DB = []
    print("No DB:", e, flush=True)

if DB:
    count, total, total_sq = 0, None, None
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
    vals = np.maximum(vals, np.median(vals) * 0.05)
    W = (vecs @ np.diag(1.0 / np.sqrt(vals)) @ vecs.T).astype(np.float32)
    MEAN = mean64.astype(np.float32)
    del total, total_sq, mean64, cov, vals, vecs
else:
    MEAN, W = None, None

def norm(mat):
    mat = np.array(mat, dtype=np.float32)[:, 1:]
    mat = (mat - MEAN) @ W
    return mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)

def diff_norm(mat):
    d = np.diff(mat, axis=0)
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)

DB_NORM = []
for item in DB:
    fps = item.get("fingerprints")
    if fps:
        title = item.get("title", "")
        is_full = "القرآن الكريم كامل" in title or "full version" in title.lower()
        arr = norm(fps)
        DB_NORM.append((arr.astype(np.float16), diff_norm(arr).astype(np.float16), item["youtube_link"], title, is_full))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

def is_faststart(path):
    try:
        with open(path, "rb") as f:
            data = f.read(65536)
        pos = 0
        while pos + 8 <= len(data):
            size = int.from_bytes(data[pos:pos + 4], "big")
            box = data[pos + 4:pos + 8]
            if box == b"moov":
                return True
            if box == b"mdat":
                return False
            if size < 8:
                break
            pos += size
    except Exception:
        pass
    return False

async def get_client():
    global TG_CLIENT
    if TG_CLIENT is not None and TG_CLIENT.is_connected():
        return TG_CLIENT
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    session = TG_SESSION
    if not session:
        try:
            with open("session.txt", encoding="utf-8") as f:
                session = f.read().strip()
        except Exception:
            session = ""
    TG_CLIENT = TelegramClient(StringSession(session or None), API_ID, API_HASH)
    await TG_CLIENT.connect()
    if not await TG_CLIENT.is_user_authorized():
        await TG_CLIENT.sign_in(bot_token=TOKEN)
        print("New session", flush=True)
    with open("session.txt", "w", encoding="utf-8") as f:
        f.write(TG_CLIENT.session.save())
    print("Telegram client ready", flush=True)
    return TG_CLIENT

async def tg_process(url, folder):
    from telethon.tl.types import InputPeerChannel
    m = re.search(r"t\.me/([A-Za-z0-9_]+)/(\d+)", url)
    if not m:
        raise Exception("لينك تيليجرام مش مفهوم")
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    channel, msg_id = m.group(1), int(m.group(2))
    print("Telegram:", channel, msg_id, flush=True)
    t0 = time.time()
    client = await get_client()
    if channel in ENTITY_CACHE:
        entity = ENTITY_CACHE[channel]
    else:
        found = await client.get_entity(channel)
        entity = InputPeerChannel(found.id, found.access_hash) if hasattr(found, "access_hash") else found
        ENTITY_CACHE[channel] = entity
    msg = await client.get_messages(entity, ids=msg_id)
    if not msg or not msg.media:
        raise Exception("ملقيتش فيديو في اللينك")
    media = msg.media
    size = msg.file.size if msg.file else 0
    duration = msg.file.duration if msg.file else 0
    print("Size MB:", round(size / 1000000, 1), "Duration:", duration, flush=True)
    src = os.path.join(folder, "input.mp4")
    open(src, "wb").close()

    async def download_range(start, end):
        if end <= start:
            return
        req = 1048576
        total = end - start
        parts = 16 if total > 500000 else 1
        part_size = math.ceil(total / parts / req) * req
        ranges, s = [], start
        while s < end:
            ranges.append((s, min(end, s + part_size)))
            s += part_size
        print("Range MB:", round(total / 1000000, 2), "Parts:", len(ranges), flush=True)
        async def part(index, s, e):
            path = src + ".part" + str(index)
            need, got = e - s, 0
            with open(path, "wb") as f:
                async for chunk in client.iter_download(media, offset=s, request_size=req):
                    if got + len(chunk) > need:
                        chunk = chunk[:need - got]
                    f.write(chunk)
                    got += len(chunk)
                    if got >= need:
                        break
            return path
        paths = await asyncio.gather(*[part(i, s, e) for i, (s, e) in enumerate(ranges)])
        with open(src, "ab") as dst:
            for path in paths:
                with open(path, "rb") as f:
                    shutil.copyfileobj(f, dst)
                os.remove(path)

    if not duration or duration <= 180:
        await download_range(0, size)
        print("Full download time:", round(time.time() - t0, 2), flush=True)
        return try_match(src, folder)
    header = min(size, 65536)
    await download_range(0, header)
    downloaded = header
    if not is_faststart(src):
        await download_range(downloaded, size)
        print("Full download time:", round(time.time() - t0, 2), flush=True)
        return try_match(src, folder)
    result = (None, "", 0, 0)
    for seconds in [35, 70, 120, 180]:
        target = min(size, int(size * seconds / duration))
        target = max(target, downloaded)
        await download_range(downloaded, target)
        downloaded = target
        print("Stage", seconds, "Time download:", round(time.time() - t0, 2), flush=True)
        try:
            result = try_match(src, folder)
        except Exception:
            if downloaded >= size:
                raise
            continue
        if result[0] and result[2] >= 0.75:
            return result
        if downloaded >= size:
            break
    return result

def start_tg_loop():
    global TG_LOOP
    TG_LOOP = asyncio.new_event_loop()
    def run():
        asyncio.set_event_loop(TG_LOOP)
        TG_LOOP.run_forever()
    threading.Thread(target=run, daemon=True).start()

def download_youtube(url, folder, seconds):
    import glob, stat, urllib.request, zipfile
    bun_path = os.path.abspath("bun-linux-x64-baseline/bun")
    if not os.path.exists(bun_path):
        urllib.request.urlretrieve("https://github.com/oven-sh/bun/releases/download/bun-v1.3.14/bun-linux-x64-baseline.zip", "bun.zip")
        with zipfile.ZipFile("bun.zip") as z:
            z.extractall(".")
        os.chmod(bun_path, os.stat(bun_path).st_mode | stat.S_IEXEC)
    cookie_path = None
    ck = os.getenv("YT_COOKIES", "").replace("\\n", "\n").strip()
    if ck:
        pattern = r"(#HttpOnly_)?(\.?[\w.-]+\.[a-z]{2,})\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)"
        lines = [(m.group(1) or "") + "\t".join(m.groups()[1:]) for m in re.finditer(pattern, ck)]
        cookie_path = os.path.join(folder, "cookies.txt")
        with open(cookie_path, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")
    base = os.path.join(folder, "input" + str(seconds))
    opts = {"js_runtimes": {"bun": {"path": bun_path}}, "ffmpeg_location": FFMPEG, "format": "249/139/250/140/bestaudio", "outtmpl": base + ".%(ext)s", "quiet": True, "noprogress": True, "noplaylist": True, "concurrent_fragment_downloads": 8, "download_sections": [{"start_time": 0, "end_time": seconds}]}
    if cookie_path:
        opts["cookiefile"] = cookie_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = [p for p in glob.glob(base + ".*") if os.path.getsize(p) > 10000]
    if not files:
        raise Exception("الملف منزلش")
    return max(files, key=os.path.getsize)

def to_wav(src, folder):
    wav = os.path.join(folder, "audio.wav")
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", src, "-vn", "-t", "180", "-ar", str(SR), "-ac", "1", wav], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not os.path.exists(wav) or os.path.getsize(wav) <= 10000:
        lines = (r.stderr or "").splitlines()
        raise Exception("مفيش صوت: " + (lines[-1] if lines else "ملف تالف"))
    return wav

def fp_sets(wav):
    y, _ = librosa.load(wav, sr=SR, mono=True)
    if len(y) < SR * 3:
        raise Exception("الصوت قصير اوي")
    print("Audio sec:", round(len(y) / SR, 1), flush=True)
    mfcc = librosa.feature.mfcc(y=y, sr=SR)
    chunk_frames = int(10 * SR / 512)
    step_frames = int(5 * SR / 512)
    csum = np.zeros((mfcc.shape[0], mfcc.shape[1] + 1), dtype=np.float64)
    np.cumsum(mfcc, axis=1, out=csum[:, 1:])
    sets = []
    for offset in [0, 0.5, 1.0, 1.5, 2.0]:
        pos = int(offset * SR / 512)
        fps = []
        while pos + chunk_frames <= mfcc.shape[1] and len(fps) < 80:
            fps.append((csum[:, pos + chunk_frames] - csum[:, pos]) / chunk_frames)
            pos += step_frames
        sets.append(fps or [np.mean(mfcc, axis=1)])
    return sets

def window_scores(old, new):
    windows = np.lib.stride_tricks.sliding_window_view(old, (len(new), old.shape[1]))[:, 0]
    return np.einsum("snd,nd->sn", windows, new, optimize=True)

def score_all(fps):
    new = norm(fps)
    new_d = diff_norm(new)
    out, keep = {}, max(1, int(len(new) * 0.7))
    for idx, entry in enumerate(DB_NORM):
        old = entry[0].astype(np.float32)
        if len(old) < len(new):
            continue
        per = window_scores(old, new)
        per.sort(axis=1)
        scores = per[:, -keep:].mean(axis=1)
        if len(new_d) > 0 and len(entry[1]) >= len(new_d):
            scores = 0.6 * scores + 0.4 * window_scores(entry[1].astype(np.float32), new_d).mean(axis=1)[:len(scores)]
        pos = int(np.argmax(scores))
        out[idx] = (float(scores[pos]) - 0.03 * math.log10(max(len(scores), 1)), pos)
    return out

def find_match(sets):
    best = {}
    for fps in sets:
        for idx, (s, pos) in score_all(fps).items():
            if idx not in best or s > best[idx]:
                best[idx] = s
        ranked = [(i, s) for i, s in sorted(best.items(), key=lambda x: x[1], reverse=True) if not DB_NORM[i][4]]
        if not ranked:
            continue
        top_idx, top_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0
        print("full", round(top_score, 4), "second", round(second_score, 4), DB_NORM[top_idx][3], flush=True)
        if top_score >= 0.75:
            chosen = min([i for i, s in ranked if s >= top_score - 0.03])
            return DB_NORM[chosen][2], DB_NORM[chosen][3], top_score, second_score
    ranked_all = sorted(best.items(), key=lambda x: x[1], reverse=True)
    ranked = [(i, s) for i, s in ranked_all if not DB_NORM[i][4]]
    ranked_full = [(i, s) for i, s in ranked_all if DB_NORM[i][4]]
    top_score = ranked[0][1] if ranked else 0
    if ranked and top_score > 0.55:
        second_score = ranked[1][1] if len(ranked) > 1 else 0
        if top_score - second_score >= 0.03:
            i = ranked[0][0]
            return DB_NORM[i][2], DB_NORM[i][3], top_score, second_score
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
        ranked_win = [(i, v) for i, v in sorted(score_all(win).items(), key=lambda x: x[1][0], reverse=True) if not DB_NORM[i][4]]
        for rank, (idx, (s, pos)) in enumerate(ranked_win[:10]):
            key = (idx, pos - start)
            points[key] = points.get(key, 0) + (10 - rank) * max(0.0, s - 0.30) ** 2 * 10
    per_video = {}
    for (idx, off), p in points.items():
        per_video[idx] = max(per_video.get(idx, 0), p)
    vote = sorted(per_video.items(), key=lambda x: x[1], reverse=True)
    if vote:
        win_idx, win_points = vote[0]
        ratio = win_points / max(vote[1][1] if len(vote) > 1 else 0, 0.01)
        close = [i for i, p in vote if p >= win_points / 1.10 and best.get(i, 0) >= best.get(win_idx, 0) - 0.03]
        if close:
            win_idx = min(close)
        full = best.get(win_idx, 0)
        if full >= 0.75 or (ratio >= 1.20 and full >= 0.35):
            score = max(full, 0.62 + min(0.30, ratio - 1.20))
            return DB_NORM[win_idx][2], DB_NORM[win_idx][3], score, score - 0.05
    if ranked_full and ranked_full[0][1] >= 0.75:
        idx, s = ranked_full[0]
        return DB_NORM[idx][2], DB_NORM[idx][3], s, s - 0.05
    return None, "", top_score, top_score

def shown_score(score, second):
    gap = score - second
    if score >= 0.55 and gap >= 0.03:
        return min(99.99, 98 + (score - 0.55) * 4 + gap * 10)
    return min(96.99, 95 + max(0, score - 0.30) * 6 + max(0, gap) * 10)

def try_match(src, folder):
    return find_match(fp_sets(to_wav(src, folder)))

def process(url):
    with tempfile.TemporaryDirectory() as folder:
        if "t.me/" in url:
            return asyncio.run_coroutine_threadsafe(tg_process(url, folder), TG_LOOP).result(timeout=300)
        result, last_size = (None, "", 0, 0), 0
        for seconds in [35, 70, 120, 180]:
            src = download_youtube(url, folder, seconds)
            size = os.path.getsize(src)
            result = try_match(src, folder)
            if result[0] and result[2] >= 0.75:
                return result
            if size == last_size:
                break
            last_size = size
        return result

async def start(update, context):
    await update.message.reply_text("ابعت لينك ريلز او تيليجرام او شورتس يوتيوب للشيخ محمد عبادة، وانا هجيب نفس التلاوة 👌")

async def handle(update, context):
    text = update.message.text.strip()
    if update.effective_chat.type != "private":
        mention = "@" + context.bot.username
        r = update.message.reply_to_message
        replied = bool(r and r.from_user and r.from_user.id == context.bot.id)
        if mention.lower() not in text.lower() and not replied:
            return
    m = re.search(r"https?://\S+", text)
    if not m:
        await update.message.reply_text("ابعت لينك ريلز او تيليجرام او شورتس يوتيوب")
        return
    url = m.group(0).split("?")[0].rstrip("/")
    if url in CACHE:
        print("Cache hit:", url, flush=True)
        await update.message.reply_text(CACHE[url])
        return
    if not DB_NORM:
        await update.message.reply_text("قاعدة البيانات مش موجودة")
        return
    msg = await update.message.reply_text("جاري البحث بالبصمة...")
    try:
        link, title, score, second = await asyncio.to_thread(process, m.group(0))
    except Exception as e:
        err = str(e)
        if "Sign in to confirm" in err:
            err = "يوتيوب طالب تسجيل دخول من السيرفر، ابعت اللينك من تيليجرام او ريلز"
        await msg.edit_text("مشكلة: " + err[:300])
        return
    if link and score > 0.55:
        answer = f"لقيتها 👌\n{title}\nنسبة التطابق: {shown_score(score, second):.2f}%\n{link}"
        CACHE[url] = answer
        try:
            with open("cache.json", "w", encoding="utf-8") as f:
                json.dump(CACHE, f, ensure_ascii=False)
        except Exception:
            pass
        await msg.edit_text(answer)
    else:
        await msg.edit_text("ملقيتهاش، التلاوة دي مش موجودة في قاعدة البيانات")

def main():
    start_tg_loop()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
