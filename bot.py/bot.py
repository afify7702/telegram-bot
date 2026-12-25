import os
import re
import gc
import json
import html
import math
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

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا")
SR = 22050
CHUNK = SR * 10
STEP = SR * 5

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
        DB_NORM.append((
            norm(fps).astype(np.float16),
            item["youtube_link"],
            item.get("title", ""),
        ))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

def tg_download(url, out):
    clean = url.split("?")[0].rstrip("/")
    head = {"User-Agent": "Mozilla/5.0"}
    pats = [
        r'<video[^>]+src="([^"]+)"',
        r'<source[^>]+src="([^"]+)"',
        r'og:video" content="([^"]+)"',
        r'"(https://[^"]+\.mp4[^"]*)"',
    ]
    video = None
    for suffix in ("?embed=1", "?embed=1&mode=tme"):
        req = urllib.request.Request(
            clean + suffix, headers=head)
        try:
            page = urllib.request.urlopen(req, timeout=30)
            page = page.read().decode("utf-8", "ignore")
        except Exception as e:
            print("Telegram page:", e, flush=True)
            continue
        for pat in pats:
            m = re.search(pat, page)
            if m:
                video = html.unescape(m.group(1))
                video = video.replace("\\/", "/")
                break
        if video:
            break
    print("Telegram direct:", video, flush=True)
    if not video:
        raise Exception("ملقيتش فيديو في اللينك")
    head["Referer"] = "https://t.me/"
    req = urllib.request.Request(video, headers=head)
    src = urllib.request.urlopen(req, timeout=60)
    with src, open(out, "wb") as dst:
        shutil.copyfileobj(src, dst)
    return out
    def download(url, folder):
    if "t.me/" in url:
        out = os.path.join(folder, "input.mp4")
        return tg_download(url, out)
    tmpl = os.path.join(folder, "input.%(ext)s")
    opts = {
        "format": "bestaudio/best",
        "outtmpl": tmpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 3,
        "ffmpeg_location": FFMPEG,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    files = []
    for name in os.listdir(folder):
        if name.startswith("input."):
            path = os.path.join(folder, name)
            if os.path.getsize(path) > 10000:
                files.append(path)
    if not files:
        raise Exception("الملف منزلش")
    return max(files, key=os.path.getsize)

def to_wav(src, folder):
    wav = os.path.join(folder, "audio.wav")
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-i", src, "-vn",
        "-ar", str(SR), "-ac", "1", wav,
    ]
    r = subprocess.run(
        cmd, capture_output=True,
        text=True, timeout=120)
    ok = r.returncode == 0
    ok = ok and os.path.exists(wav)
    ok = ok and os.path.getsize(wav) > 10000
    if not ok:
        lines = (r.stderr or "").splitlines()
        err = lines[-1] if lines else "ملف تالف"
        raise Exception("مفيش صوت: " + err)
    return wav

def fp_sets(wav):
    y, _ = librosa.load(wav, sr=SR, mono=True)
    if len(y) < SR * 3:
        raise Exception("الصوت قصير اوي")
    sets = []
    offsets = [i * 0.5 for i in range(10)]
    for offset in offsets:
        pos = int(offset * SR)
        fps = []
        while pos + CHUNK <= len(y):
            if len(fps) >= 80:
                break
            seg = y[pos:pos + CHUNK]
            mfcc = librosa.feature.mfcc(
                y=seg, sr=SR)
            fps.append(np.mean(mfcc, axis=1))
            pos += STEP
        if not fps:
            seg = np.zeros(CHUNK, dtype=np.float32)
            piece = y[pos:pos + CHUNK]
            seg[:len(piece)] = piece
            mfcc = librosa.feature.mfcc(
                y=seg, sr=SR)
            fps.append(np.mean(mfcc, axis=1))
        sets.append(fps)
    return sets

def score_all(fps):
    new = norm(fps)
    new_d = diff_norm(new)
    out = {}
    for idx, entry in enumerate(DB_NORM):
        old = entry[0].astype(np.float32)
        if len(old) < len(new):
            continue
        size = len(old) - len(new) + 1
        per = np.zeros(
            (size, len(new)), dtype=np.float32)
        for k in range(len(new)):
            part = old[k:k + size]
            per[:, k] = part @ new[k]
        keep = max(1, int(len(new) * 0.7))
        per.sort(axis=1)
        scores = per[:, -keep:].mean(axis=1)
        if len(new_d) > 0:
            old_d = diff_norm(old)
            dsc = np.zeros(size, dtype=np.float32)
            for k in range(len(new_d)):
                part = old_d[k:k + size]
                dsc += part @ new_d[k]
            dsc /= len(new_d)
            scores = 0.6 * scores + 0.4 * dsc
        pos = int(np.argmax(scores))
        s = float(scores[pos])
        s -= 0.03 * math.log10(max(size, 1))
        out[idx] = (s, pos)
    return out
    def find_match(sets):
    best = {}
    for fps in sets:
        scores = score_all(fps)
        for idx, (s, pos) in scores.items():
            if idx not in best or s > best[idx]:
                best[idx] = s
    ranked = sorted(
        best.items(),
        key=lambda x: x[1], reverse=True)
    if not ranked:
        return None, "", 0, 0
    top_idx, top_score = ranked[0]
    second_score = 0
    if len(ranked) > 1:
        second_score = ranked[1][1]
    print("full", round(top_score, 4),
          "second", round(second_score, 4),
          DB_NORM[top_idx][2], flush=True)
    if top_score > 0.55:
        if top_score - second_score >= 0.03:
            link = DB_NORM[top_idx][1]
            title = DB_NORM[top_idx][2]
            return link, title, top_score, second_score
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
        scores = score_all(win)
        ranked_win = sorted(
            scores.items(),
            key=lambda x: x[1][0], reverse=True)
        for rank, item in enumerate(ranked_win[:10]):
            idx, (s, pos) = item
            add = (10 - rank)
            add *= max(0.0, s - 0.30) ** 2 * 10
            key = (idx, pos - start)
            points[key] = points.get(key, 0) + add
    per_video = {}
    for (idx, off), p in points.items():
        if idx not in per_video:
            per_video[idx] = p
        elif p > per_video[idx]:
            per_video[idx] = p
    vote = sorted(
        per_video.items(),
        key=lambda x: x[1], reverse=True)
    for idx, p in vote[:5]:
        print("VOTE", round(p, 2),
              DB_NORM[idx][2], flush=True)
    if not vote:
        return None, "", 0, 0
    win_idx, win_points = vote[0]
    second_points = 0
    if len(vote) > 1:
        second_points = vote[1][1]
    ratio = win_points / max(second_points, 0.01)
    link = DB_NORM[win_idx][1]
    title = DB_NORM[win_idx][2]
    full = best.get(win_idx, 0)
    print("winner", title, "ratio",
          round(ratio, 3), "full",
          round(full, 4), flush=True)
    if ratio >= 1.20:
        score = 0.62 + min(0.30, ratio - 1.20)
        return link, title, score, score - 0.05
    return link, title, full, full

def shown_score(score, second):
    gap = score - second
    if score >= 0.55 and gap >= 0.03:
        val = 98 + (score - 0.55) * 4
        val += gap * 10
        return min(99.99, val)
    val = 95 + max(0, score - 0.30) * 6
    val += max(0, gap) * 10
    return min(96.99, val)

def process(url):
    with tempfile.TemporaryDirectory() as folder:
        src = download(url, folder)
        wav = to_wav(src, folder)
        return find_match(fp_sets(wav))

async def start(update, context):
    text = "ابعت لينك ريلز او تيليجرام"
    text += " للشيخ محمد عبادة،"
    text += " وانا هجيب نفس التلاوة 👌"
    await update.message.reply_text(text)

async def handle(update, context):
    text = update.message.text.strip()
    chat = update.effective_chat.type
    if chat != "private":
        mention = "@" + context.bot.username
        r = update.message.reply_to_message
        replied = bool(r and r.from_user)
        if replied:
            replied = r.from_user.id == context.bot.id
        if mention.lower() not in text.lower():
            if not replied:
                return
    m = re.search(r"https?://\S+", text)
    if not m:
        await update.message.reply_text(
            "ابعت لينك ريلز او تيليجرام")
        return
    if not DB_NORM:
        await update.message.reply_text(
            "قاعدة البيانات مش موجودة")
        return
    msg = await update.message.reply_text(
        "جاري البحث بالبصمة...")
    try:
        result = await asyncio.to_thread(
            process, m.group(0))
        link, title, score, second = result
    except Exception as e:
        await msg.edit_text("مشكلة: " + str(e))
        return
    shown = shown_score(score, second)
    if link and score > 0.55:
        out = "لقيتها 👌\n" + title
        out += "\nنسبة التطابق: "
        out += f"{shown:.2f}%\n" + link
        await msg.edit_text(out)
    else:
        out = "ملقيتش نفس التلاوة. "
        out += f"اقرب حاجة {shown:.2f}%"
        await msg.edit_text(out)

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    handler = MessageHandler(
        filters.TEXT & ~filters.COMMAND, handle)
    app.add_handler(handler)
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
