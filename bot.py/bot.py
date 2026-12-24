import os
import re
import json
import glob
import html
import shutil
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
    GLOBAL_MEAN = _sum / _count
    GLOBAL_STD = np.sqrt(np.maximum(_sumsq / _count - GLOBAL_MEAN ** 2, 0)) + 1e-9
    del _sum, _sumsq
else:
    GLOBAL_MEAN = None
    GLOBAL_STD = None

SR = 22050
CHUNK = SR * 10
STEP = SR * 5

def download_telegram_video(url, out_path):
    clean = url.split("?")[0].rstrip("/")
    embed_url = clean + "?embed=1"
    req = urllib.request.Request(embed_url, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    patterns = [
        r'property="og:video" content="([^"]+)"',
        r'<video[^>]+src="([^"]+)"',
        r'"video_url":"([^"]+)"',
    ]
    video_url = None
    for pat in patterns:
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

def get_fingerprints(audio_path, max_chunks=12):
    proc = subprocess.Popen(
        [FFMPEG, "-v", "quiet", "-i", audio_path,
         "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
        stdout=subprocess.PIPE,
    )
    fingerprints = []
    buf = np.empty(0, dtype=np.float32)
    while len(fingerprints) < max_chunks:
        raw = proc.stdout.read(STEP * 2)
        if not raw:
            break
        piece = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        buf = np.concatenate([buf, piece])
        while len(buf) >= CHUNK and len(fingerprints) < max_chunks:
            mfcc = librosa.feature.mfcc(y=buf[:CHUNK], sr=SR)
            fingerprints.append(np.mean(mfcc, axis=1))
            buf = buf[STEP:]
        if len(piece) < STEP:
            break
    proc.kill()
    if not fingerprints:
        raise Exception("الملف اللي نزل مش صوت حقيقي")
    return fingerprints

def _norm(mat):
    mat = np.array(mat, dtype=np.float32)[:, 1:]
    mat = (mat - GLOBAL_MEAN.astype(np.float32)) / GLOBAL_STD.astype(np.float32)
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(n, 1e-9)

DB_NORM = []
for item in DB:
    if item.get("fingerprints"):
        DB_NORM.append((_norm(item["fingerprints"]), item["youtube_link"], item.get("title", "")))
del DB

def find_match(new_fps):
    new = _norm(new_fps)
    results = []
    for old, link, title in DB_NORM:
        if len(old) < len(new):
            continue
        scores = np.zeros(len(old) - len(new) + 1, dtype=np.float32)
        for k in range(len(new)):
            scores += old[k:k + len(scores)] @ new[k]
        scores /= len(new)
        results.append((float(scores.max()), link, title))
    if not results:
        return None, "", 0
    results.sort(reverse=True)
    best = results[0]
    second = results[1][0] if len(results) > 1 else 0
    print(f"best={best[0]:.4f} second={second:.4f} title={best[2]}", flush=True)
    return best[1], best[2], best[0]

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ابعتلي لينك ريلز او لينك تيليجرام للشيخ محمد عبادة، وانا هجيبلك نفس التلاوة على يوتيوب 👌")

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    chat_type = update.effective_chat.type

    if chat_type != "private":
        mention = f"@{context.bot.username}".lower()
        replied_to_bot = (
            update.message.reply_to_message
            and update.message.reply_to_message.from_user
            and update.message.reply_to_message.from_user.id == context.bot.id
        )
        if mention not in text.lower() and not replied_to_bot:
            return

    m = re.search(r"https?://\S+", text)
    if not m:
        await update.message.reply_text("ابعت لينك ريلز او لينك تيليجرام")
        return
    text = m.group(0)

    if not DB_NORM:
        await update.message.reply_text("قاعدة البيانات لسه متبنتش، شغل build_db.py الاول")
        return

    msg = await update.message.reply_text("جاري البحث بالبصمة...")
    audio_file = None
    try:
        for old in glob.glob("reel_audio.*"):
            os.remove(old)
        if "t.me/" in text or "telegram.me/" in text:
            audio_file = download_telegram_video(text, "reel_audio.mp4")
        else:
            ydl_opts = {
                'format': 'bestaudio/best',
                'outtmpl': 'reel_audio.%(ext)s',
                'quiet': True,
                'noplaylist': True,
                'ffmpeg_location': FFMPEG,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(text, download=True)
                audio_file = ydl.prepare_filename(info)
            if not os.path.exists(audio_file):
                files = glob.glob("reel_audio.*")
                if not files:
                    raise Exception("الملف منزلش")
                audio_file = files[0]
        new_fps = get_fingerprints(audio_file, max_chunks=12)
    except Exception as e:
        await msg.edit_text(f"مقدرتش احمل الريلز او اطلع البصمة: {e}")
        return
    finally:
        if audio_file and os.path.exists(audio_file):
            os.remove(audio_file)

    link, title, score = find_match(new_fps)
    if link and score > 0.5:
        await msg.edit_text(f"لقيتها 👌\n{title}\nنسبة التطابق: {score*100:.2f}%\n{link}")
    else:
        await msg.edit_text(f"ملقيتش نفس التلاوة دي عند الشيخ على يوتيوب. اقرب حاجة كانت {score*100:.2f}%")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
