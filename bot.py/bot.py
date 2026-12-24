import os
import json
import glob
import shutil
import subprocess

import yt_dlp
import numpy as np
import librosa
from scipy.spatial.distance import cosine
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

SR = 22050
CHUNK = SR * 10
STEP = SR * 5

def get_fingerprints(audio_path, max_chunks=6):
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

def find_match(new_fps):
    best_link, best_title, best_score = None, "", -1
    for item in DB:
        for old in item.get("fingerprints", []):
            old_fp = np.array(old)
            for new_fp in new_fps:
                if len(old_fp) != len(new_fp):
                    continue
                score = 1 - cosine(new_fp, old_fp)
                if score > best_score:
                    best_score = score
                    best_link = item["youtube_link"]
                    best_title = item.get("title", "")
    return best_link, best_title, best_score

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ابعتلي لينك ريلز للشيخ محمد عبادة، وانا هجيبلك نفس التلاوة على يوتيوب 👌")

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if "http" not in text:
        await update.message.reply_text("ابعت لينك ريلز")
        return
    if not DB:
        await update.message.reply_text("قاعدة البيانات لسه متبنتش، شغل build_db.py الاول")
        return

    msg = await update.message.reply_text("جاري البحث بالبصمة...")
    audio_file = None
    try:
        for old in glob.glob("reel_audio.*"):
            os.remove(old)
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
        new_fps = get_fingerprints(audio_file)
    except Exception as e:
        await msg.edit_text(f"مقدرتش احمل الريلز او اطلع البصمة: {e}")
        return
    finally:
        if audio_file and os.path.exists(audio_file):
            os.remove(audio_file)

    link, title, score = find_match(new_fps)
    if link and score > 0.85:
        await msg.edit_text(f"لقيتها 👌\n{title}\nنسبة التطابق: {int(score*100)}%\n{link}")
    else:
        await msg.edit_text(f"ملقيتش نفس التلاوة دي عند الشيخ على يوتيوب. اقرب حاجة كانت {int(score*100)}%")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
