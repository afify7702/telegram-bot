import os
import json
import yt_dlp
import numpy as np
import librosa
from scipy.spatial.distance import cosine
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# حط التوكن الجديد هنا، او سيبه كده لو حاطه في FadeHost كـ Env
TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_الجديد_هنا")

# تحميل قاعدة البصمات لو موجودة
try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print(f"Loaded {len(DB)} fingerprints")
except:
    DB = []
    print("No fingerprints.json yet")

def get_fingerprint(audio_path):
    y, sr = librosa.load(audio_path, sr=22050, duration=30)
    fp = np.mean(librosa.feature.mfcc(y=y, sr=sr, n_mfcc=13), axis=1)
    return fp

def find_match(new_fp):
    best_link = None
    best_title = ""
    best_score = 0
    for item in DB:
        old_fp = np.array(item["fingerprint"])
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

    # 1. نزل 30 ثانية صوت بس من الريلز
    try:
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': 'reel_audio.%(ext)s',
            'quiet': True,
            'noplaylist': True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(text, download=True)
            audio_file = ydl.prepare_filename(info)
    except Exception as e:
        await msg.edit_text(f"مقدرتش احمل الريلز: {e}")
        return

    # 2. طلع البصمة
    try:
        new_fp = get_fingerprint(audio_file)
    except Exception as e:
        await msg.edit_text(f"مقدرتش اطلع البصمة: {e}")
        return
    finally:
        if os.path.exists(audio_file):
            os.remove(audio_file)

    # 3. قارن
    link, title, score = find_match(new_fp)

    if link and score > 0.85:
        await msg.edit_text(f"لقيتها 👌\n{title}\nنسبة التطابق: {int(score*100)}%\n{link}")
    else:
        await msg.edit_text(f"ملقيتش نفس التلاوة دي عند الشيخ على يوتيوب. اقرب حاجة كانت {int(score*100)}%")

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    print("Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
