import os
import re
import gc
import json
import time
import math
import shutil
import asyncio
import tempfile
import subprocess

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
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
SESSION_CACHE = {"value": TG_SESSION}
ENTITY_CACHE = {}
SR = 22050

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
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
        title = item.get("title", "")
        is_full = "القرآن الكريم كامل" in title or "full version" in title.lower()
        arr = norm(fps)
        DB_NORM.append((
            arr.astype(np.float16),
            diff_norm(arr).astype(np.float16),
            item["youtube_link"],
            title,
            is_full,
        ))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

def tg_info(url):
    m = re.search(r"t\.me/([A-Za-z0-9_]+)/(\d+)", url)
    if not m:
        raise Exception("لينك تيليجرام مش مفهوم")
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    channel = m.group(1)
    msg_id = int(m.group(2))
    print("Telegram:", channel, msg_id, flush=True)

    async def run():
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        from telethon.tl.types import InputPeerChannel
        client = TelegramClient(StringSession(SESSION_CACHE["value"] or None), API_ID, API_HASH)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                await client.sign_in(bot_token=TOKEN)
                SESSION_CACHE["value"] = client.session.save()
                print("Session cached", flush=True)
            if channel in ENTITY_CACHE:
                entity = ENTITY_CACHE[channel]
            else:
                found = await client.get_entity(channel)
                if hasattr(found, "access_hash"):
                    entity = InputPeerChannel(found.id, found.access_hash)
                else:
                    entity = found
                ENTITY_CACHE[channel] = entity
            msg = await client.get_messages(entity, ids=msg_id)
            if not msg or not msg.media:
                raise Exception("ملقيتش فيديو في اللينك")
            size = msg.file.size if msg.file else 0
            duration = msg.file.duration if msg.file else 0
            print("Size MB:", round(size / 1000000, 1), "Duration:", duration, flush=True)
            return msg.media, size, duration
        finally:
            await client.disconnect()

    return asyncio.run(run())

def tg_range(media, out, start, end):
    if end <= start:
        return
    async def run():
        req = 524288
        total = end - start
        parts = 4 if total > 2000000 else 1
        part_size = math.ceil(total / parts / req) * req
        ranges = []
        s = start
        while s < end:
            ranges.append((s, min(end, s + part_size)))
            s += part_size
        print("Range MB:", round(total / 1000000, 2), "Parts:", len(ranges), flush=True)

        async def download_part(index, s, e):
            from telethon import TelegramClient
            from telethon.sessions import StringSession
            c = TelegramClient(StringSession(SESSION_CACHE["value"]), API_ID, API_HASH)
            await c.connect()
            try:
                if not await c.is_user_authorized():
                    await c.sign_in(bot_token=TOKEN)
                part_path = out + ".part" + str(index)
                need = e - s
                got = 0
                with open(part_path, "wb") as f:
                    async for chunk in c.iter_download(media, offset=s, request_size=req):
                        if got + len(chunk) > need:
                            chunk = chunk[:need - got]
                        f.write(chunk)
                        got += len(chunk)
                        if got >= need:
                            break
                return part_path
            finally:
                await c.disconnect()

        part_paths = await asyncio.gather(*[
            download_part(i, s, e) for i, (s, e) in enumerate(ranges)
        ])
        with open(out, "ab") as dst:
            for part_path in part_paths:
                with open(part_path, "rb") as src:
                    shutil.copyfileobj(src, dst)
                os.remove(part_path)

    asyncio.run(run())
    print("Downloaded MB:", round(os.path.getsize(out) / 1000000, 2), flush=True)

def download_youtube(url, folder, seconds):
    import glob, stat, urllib.request, zipfile
    bun_path = os.path.abspath("bun-linux-x64-baseline/bun")
    if not os.path.exists(bun_path):
        print("بنزل Bun...", flush=True)
        urllib.request.urlretrieve(
            "https://github.com/oven-sh/bun/releases/download/bun-v1.3.14/bun-linux-x64-baseline.zip",
            "bun.zip"
        )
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

    base = os.path.join(folder, "input" + str(seconds))
    opts = {
        "js_runtimes": {"bun": {"path": bun_path}},
        "ffmpeg_location": FFMPEG,
        "format": "249/139/250/140/bestaudio",
        "outtmpl": base + ".%(ext)s",
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "concurrent_fragment_downloads": 8,
        "download_sections": [{"start_time": 0, "end_time": seconds}],
    }
    if cookie_path:
        opts["cookiefile"] = cookie_path

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    files = [p for p in glob.glob(base + ".*") if os.path.getsize(p) > 10000]
    if not files:
        raise Exception("الملف منزلش")
    print("نزل", seconds, "ثانية تمام", flush=True)
    return max(files, key=os.path.getsize)

def to_wav(src, folder):
    wav = os.path.join(folder, "audio.wav")
    cmd = [FFMPEG, "-y", "-v", "error", "-i", src, "-vn", "-t", "180", "-ar", str(SR), "-ac", "1", wav]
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

def score_all(fps):
    new = norm(fps)
    new_d = diff_norm(new)
    out = {}
    keep = max(1, int(len(new) * 0.7))
    for idx, entry in enumerate(DB_NORM):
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
                scores = 0.6 * scores + 0.4 * dper.mean(axis=1)[:len(scores)]
        pos = int(np.argmax(scores))
        s = float(scores[pos]) - 0.03 * math.log10(max(len(scores), 1))
        out[idx] = (s, pos)
    return out

def find_match(sets):
    best = {}
    for fps in sets:
        for idx, (s, pos) in score_all(fps).items():
            if idx not in best or s > best[idx]:
                best[idx] = s
        ranked_all = sorted(best.items(), key=lambda x: x[1], reverse=True)
        ranked = [(idx, s) for idx, s in ranked_all if not DB_NORM[idx][4]]
        if not ranked:
            continue
        top_idx, top_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0
        print("full", round(top_score, 4), "second", round(second_score, 4), DB_NORM[top_idx][3], flush=True)
        if top_score >= 0.75:
            close = [idx for idx, s in ranked if s >= top_score - 0.03]
            chosen = min(close)
            print("chosen first channel:", chosen, DB_NORM[chosen][3], flush=True)
            return DB_NORM[chosen][2], DB_NORM[chosen][3], top_score, second_score

    ranked_all = sorted(best.items(), key=lambda x: x[1], reverse=True)
    ranked = [(idx, s) for idx, s in ranked_all if not DB_NORM[idx][4]]
    ranked_full = [(idx, s) for idx, s in ranked_all if DB_NORM[idx][4]]
    if ranked:
        top_idx, top_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0
        if top_score > 0.55 and top_score - second_score >= 0.03:
            return DB_NORM[top_idx][2], DB_NORM[top_idx][3], top_score, second_score
    else:
        top_score = 0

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
        ranked_win = [(idx, v) for idx, v in sorted(score_all(win).items(), key=lambda x: x[1][0], reverse=True) if not DB_NORM[idx][4]]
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
    if vote:
        win_idx, win_points = vote[0]
        second_points = vote[1][1] if len(vote) > 1 else 0
        ratio = win_points / max(second_points, 0.01)
        close = [idx for idx, p in vote if p >= win_points / 1.10 and best.get(idx, 0) >= best.get(win_idx, 0) - 0.03]
        if close:
            win_idx = min(close)
        link, title = DB_NORM[win_idx][2], DB_NORM[win_idx][3]
        full = best.get(win_idx, 0)
        print("winner", title, "ratio", round(ratio, 3), "full", round(full, 4), flush=True)
        if full >= 0.75 or (ratio >= 1.20 and full >= 0.35):
            score = max(full, 0.62 + min(0.30, ratio - 1.20))
            return link, title, score, score - 0.05

    if ranked_full and ranked_full[0][1] >= 0.75:
        idx, s = ranked_full[0]
        print("fallback full mushaf:", DB_NORM[idx][3], round(s, 4), flush=True)
        return DB_NORM[idx][2], DB_NORM[idx][3], s, s - 0.05

    print("Not in DB", flush=True)
    return None, "", top_score, top_score

def shown_score(score, second):
    gap = score - second
    if score >= 0.55 and gap >= 0.03:
        return min(99.99, 98 + (score - 0.55) * 4 + gap * 10)
    return min(96.99, 95 + max(0, score - 0.30) * 6 + max(0, gap) * 10)

def try_match(src, folder):
    wav = to_wav(src, folder)
    sets = fp_sets(wav)
    return find_match(sets)

def process(url):
    stages = [35, 70, 120, 180]
    with tempfile.TemporaryDirectory() as folder:
        result = (None, "", 0, 0)
        if "t.me/" in url:
            media, size, duration = tg_info(url)
            if not duration or duration <= 40:
                stages = [180]
            src = os.path.join(folder, "input.mp4")
            open(src, "wb").close()
            downloaded = 0
            for seconds in stages:
                if duration and seconds >= duration:
                    target = size
                elif duration:
                    target = min(size, int(size * seconds / duration))
                else:
                    target = size
                if target <= downloaded and downloaded > 0:
                    break
                t0 = time.time()
                tg_range(media, src, downloaded, target)
                downloaded = target
                print("Stage", seconds, "Time download:", round(time.time() - t0, 1), flush=True)
                try:
                    t0 = time.time()
                    result = try_match(src, folder)
                    print("Stage", seconds, "Time match:", round(time.time() - t0, 1), flush=True)
                except Exception as e:
                    print("Stage", seconds, "failed:", e, flush=True)
                    if downloaded >= size:
                        raise
                    continue
                if result[0] and result[2] >= 0.75:
                    print("Confident at", seconds, "sec", flush=True)
                    return result
                if downloaded >= size:
                    break
                print("Not confident, downloading more...", flush=True)
            return result
        else:
            last_size = 0
            for seconds in stages:
                t0 = time.time()
                src = download_youtube(url, folder, seconds)
                print("Stage", seconds, "Time download:", round(time.time() - t0, 1), flush=True)
                size = os.path.getsize(src)
                t0 = time.time()
                result = try_match(src, folder)
                print("Stage", seconds, "Time match:", round(time.time() - t0, 1), flush=True)
                if result[0] and result[2] >= 0.75:
                    print("Confident at", seconds, "sec", flush=True)
                    return result
                if size == last_size:
                    break
                last_size = size
                print("Not confident, downloading more...", flush=True)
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
    shown = shown_score(score, second)
    if link and score > 0.55:
        await msg.edit_text(f"لقيتها 👌\n{title}\nنسبة التطابق: {shown:.2f}%\n{link}")
    else:
        await msg.edit_text("ملقيتهاش، التلاوة دي مش موجودة في قاعدة البيانات")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
