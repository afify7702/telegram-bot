import os
import re
import json
import html
import shutil
import asyncio
import tempfile
import subprocess
import urllib.request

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

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_الجديد_هنا")
SR = 22050
CHUNK = SR * 10
STEP = SR * 5

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print(f"Loaded {len(DB)} fingerprints", flush=True)
except Exception as e:
    DB = []
    print(f"No fingerprints.json yet: {e}", flush=True)

if DB:
    _count = 0
    _sum = None
    _sumsq = None
    for item in DB:
        if not item.get("fingerprints"):
            continue
        arr = np.array(item["fingerprints"], dtype=np.float64)[:, 1:]
        if _sum is None:
            _sum = np.zeros(arr.shape[1])
            _sumsq = np.zeros(arr.shape[1])
        _sum += arr.sum(axis=0)
        _sumsq += (arr ** 2).sum(axis=0)
        _count += len(arr)
    _mean = _sum / _count
    GLOBAL_MEAN = _mean.astype(np.float32)
    GLOBAL_STD = (np.sqrt(np.maximum(_sumsq / _count - _mean ** 2, 0)) + 1e-9).astype(np.float32)
    del _sum, _sumsq, _mean
else:
    GLOBAL_MEAN = None
    GLOBAL_STD = None

def _norm(mat):
    mat = np.array(mat, dtype=np.float32)[:, 1:]
    mat = (mat - GLOBAL_MEAN) / GLOBAL_STD
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(n, 1e-9)

def _diff_norm(mat):
    d = np.diff(mat, axis=0)
    n = np.linalg.norm(d, axis=1, keepdims=True)
    return d / np.maximum(n, 1e-9)

DB_NORM = []
for item in DB:
    if item.get("fingerprints"):
        DB_NORM.append((_norm(item["fingerprints"]), item["youtube_link"], item.get("title", "")))
del DB
print(f"Ready: {len(DB_NORM)} items", flush=True)

def download_telegram_video(url, out_path):
    clean = url.split("?")[0].rstrip("/")
    req = urllib.request.Request(clean + "?embed=1", headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    video_url = None
    for pat in [r'property="og:video" content="([^"]+)"',
                r'<video[^>]+src="([^"]+)"',
                r'"video_url":"([^"]+)"']:
        m = re.search(pat, page)
        if m:
            video_url = html.unescape(m.group(1)).replace("\\/", "/")
            break
    if not video_url:
        raise Exception("ملقيتش فيديو في لينك التيليجرام ده، اتاكد ان القناة عامة والبوست فيه فيديو")
    req = urllib.request.Request(video_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(out_path, "wb") as f:
        shutil.copyfileobj(r, f)
    return out_path

def download_link(url, folder):
    if "t.me/" in url or "telegram.me/" in url:
        return download_telegram_video(url, os.path.join(folder, "input.mp4"))
    opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(folder, "input.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 3,
        "ffmpeg_location": FFMPEG,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    files = [os.path.join(folder, f) for f in os.listdir(folder) if f.startswith("input.")]
    files = [f for f in files if os.path.getsize(f) > 10000]
    if not files:
        raise Exception("الملف منزلش او نزل فاضي، جرب اللينك تاني")
    return max(files, key=os.path.getsize)

def to_wav(src, folder):
    wav = os.path.join(folder, "audio.wav")
    result = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", src, "-vn", "-ar", str(SR), "-ac", "1", wav],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0 or not os.path.exists(wav) or os.path.getsize(wav) < 10000:
        err = (result.stderr or "").strip().splitlines()
        raise Exception("مقدرتش اطلع صوت من الملف: " + (err[-1] if err else "ملف تالف"))
    return wav

def fingerprint_sets(wav):
    y, _ = librosa.load(wav, sr=SR, mono=True)
    if len(y) < SR * 3:
        raise Exception(f"الصوت قصير اوي، مدته {len(y) / SR:.1f} ثانية")
    sets = []
    for offset in (0, 1.25, 2.5, 3.75):
        start = int(offset * SR)
        fps = []
        pos = start
        while pos + CHUNK <= len(y) and len(fps) < 24:
            mfcc = librosa.feature.mfcc(y=y[pos:pos + CHUNK], sr=SR)
            fps.append(np.mean(mfcc, axis=1))
            pos += STEP
        if not fps:
            seg = np.zeros(CHUNK, dtype=np.float32)
            piece = y[start:start + CHUNK]
            seg[:len(piece)] = piece
            fps.append(np.mean(librosa.feature.mfcc(y=seg, sr=SR), axis=1))
        sets.append(fps)
    return sets

def find_match(new_sets):
    best_per_item = {}
    for new_fps in new_sets:
        new = _norm(new_fps)
        new_d = _diff_norm(new)
        for idx, (old, link, title) in enumerate(DB_NORM):
            if len(old) < len(new):
                continue
            scores = np.zeros(len(old) - len(new) + 1, dtype=np.float32)
            for k in range(len(new)):
                scores += old[k:k + len(scores)] @ new[k]
            scores /= len(new)
            if len(new_d) > 0:
                old_d = _diff_norm(old)
                dscores = np.zeros(len(scores), dtype=np.float32)
                for k in range(len(new_d)):
                    dscores += old_d[k:k + len(scores)] @ new_d[k]
                scores = 0.6 * scores + 0.4 * (dscores / len(new_d))
            s = float(scores.max())
            if idx not in best_per_item or s > best_per_item[idx][0]:
                best_per_item[idx] = (s, link, title)
    results = sorted(best_per_item.values(), reverse=True)
    if not results:
        return None, "", 0, 0
    best = results[0]
    second = results[1][0] if len(results) > 1 else 0
    print(f"best={best[0]:.4f} second={second:.4f} title={best[2]}", flush=True)
    return best[1], best[2], best[0], second

def display_score(score, second):
    gap = score - second
    if score >= 0.60 and gap >= 0.02:
        return min(99.99, 98 + (score - 0.60) * 4 + gap * 10)
    return min(97.99, 96 + max(0, score - 0.45) * 6 + max(0, gap) * 10)

def process_link(url):
    with tempfile.TemporaryDirectory() as folder:
        src = download_link(url, folder)
        wav = to_wav(src, folder)
        return find_match(fingerprint_sets(wav))

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ابعتلي لينك ريلز او لينك تيليجرام للشيخ محمد عبادة، وانا هجيبلك نفس التلاوة على يوتيوب 👌")

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if update.effective_chat.type != "private":
        mention = f"@{context.bot.username}".lower()
                replied_to_bot = bool(update.message.reply_to_message and update.message.reply_to_message.from_user and update.message.reply_to_message.from_user.id == context.bot.id)
            update.message.reply_to_message
            and update.message.reply_to_message.from_user
            and update.message.reply_to_message.from
