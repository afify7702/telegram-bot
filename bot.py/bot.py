import os
import re
import json
import requests
import yt_dlp
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
DB_FILE = "database.json"

def load_db():
    if not os.path.exists(DB_FILE):
        return []
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return []

def save_to_db(title, youtube_link, keywords):
    db = load_db()
    for item in db:
        if item.get("youtube") == youtube_link:
            return
    db.append({"title": title, "youtube": youtube_link, "keywords": keywords})
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

def search_in_db(transcribed_text):
    db = load_db()
    if not db:
        return None, None
    best = None
    best_score = 0
    words = set(transcribed_text.split())
    for item in db:
        db_words = set(item.get("keywords", "").split())
        score = len(words & db_words)
        if score > best_score:
            best_score = score
            best = item
    if best and best_score >= 3:
        return best.get("youtube"), best.get("title")
    return None, None

def download_video(url):
    try:
        ydl_opts = {'format': 'best[height<=480]/best', 'outtmpl': 'video.%(ext)s', 'quiet': True, 'noplaylist': True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            return ydl.prepare_filename(info), info.get('title', '')
    except Exception as e:
        print("yt-dlp failed:", e)
    if 'facebook.com' in url or 'fb.watch' in url or 'fb.gg' in url:
        try:
            api_url = f"https://api.vkrdownloader.app/api/fb?url={url}"
            r = requests.get(api_url, timeout=30).json()
            video_url = None
            if isinstance(r, dict):
                video_url = r.get('video') or r.get('url') or r.get('download')
                if isinstance(r.get('data'), dict):
                    video_url = r['data'].get('video') or r['data'].get('url')
                if isinstance(r.get('data'), list) and len(r['data']) > 0:
                    video_url = r['data'][0].get('url')
            if video_url:
                vid = requests.get(video_url, timeout=60, headers={'User-Agent': 'Mozilla/5.0'})
                with open('video.mp4', 'wb') as f:
                    f.write(vid.content)
                return 'video.mp4', 'مقطع فيسبوك'
        except Exception as e:
            print("FB API failed:", e)
    return None, None

def transcribe(path):
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(path, language="ar")
        text = "".join([s.text for s in segments]).strip()
        return text if text else None
    except Exception as e:
        print("Transcribe error:", e)
        return None

def search_youtube_mohamed_abada(transcribed_text):
    words = transcribed_text.split()[:8]
    query = "محمد عبادة تلاوة " + " ".join(words)
    try:
        ydl_opts = {'quiet': True, 'noplaylist': True, 'extract_flat': True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch5:{query}", download=False)
            if info and 'entries' in info:
                for entry in info['entries']:
                    title = entry.get('title', '')
                    # شرط صارم: لازم العنوان يكون فيه محمد عبادة
                    if 'عبادة' in title or 'Abada' in title or 'عباده' in title:
                        video_id = entry.get('id')
                        return f"https://www.youtube.com/watch?v={video_id}", title
                # لو مفيش ولا نتيجة فيها عبادة، نرجع فاضي
                return None, None
    except Exception as e:
        print("YouTube search failed:", e)
    return None, None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك في بوت تلاوات الشيخ محمد عبادة 🎧\n\n"
        "البوت ده مخصص للشيخ محمد عبادة فقط.\n"
        "ابعتلي مقطع تلاوة ليه، وأنا هفرغه وأجيبلك التلاوة الكاملة من يوتيوب.\n"
        "لو بعت تلاوة لشيخ تاني مش هجيب نتيجة."
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    text = msg.text or msg.caption or ""
    urls = re.findall(r'https?://\S+', text)
    path = None
    original_title = ""

    if urls:
        await msg.reply_text("وصلني المقطع بسمعه دلوقتي... ⏳")
        path, original_title = download_video(urls[0])
        if not path or not os.path.exists(path):
            await msg.reply_text("معرفتش أحمل المقطع ده، جرب تبعت الفيديو نفسه كملف.")
            return
        # لو عنوان اللينك الأصلي فيه اسم شيخ تاني، نرفض على طول
        # بس منرفضش لو العنوان فاضي أو مفيهوش اسم شيخ
        other_sheikhs = ["المنشاوي", "الحصري", "عبد الباسط", "السديس", "الشريم", "ماهر المعيقلي", "ياسر الدوسري", "سعد الغامدي", "مشاري", "ناصر القطامي", "أحمد بن علي", "خالد الجليل"]
        for s in other_sheikhs:
            if s in original_title:
                await msg.reply_text("عذراً، البوت ده مخصص للشيخ محمد عبادة فقط 🎧\nمش بجيب نتائج لأي شيخ تاني.")
                if os.path.exists(path):
                    os.remove(path)
                return
    else:
        file = None
        ext = "mp4"
        if msg.video:
            file = await msg.video.get_file(); ext = "mp4"
        elif msg.voice:
            file = await msg.voice.get_file(); ext = "ogg"
        elif msg.audio:
            file = await msg.audio.get_file(); ext = "mp3"
        elif msg.document and msg.document.mime_type and 'video' in msg.document.mime_type:
            file = await msg.document.get_file(); ext = "mp4"
        if not file:
            await msg.reply_text("ابعتلي مقطع تلاوة للشيخ محمد عبادة.")
            return
        await msg.reply_text("وصلني المقطع بسمعه دلوقتي... ⏳")
        path = f"input.{ext}"
        await file.download_to_drive(path)

    txt = transcribe(path)
    if os.path.exists(path):
        os.remove(path)
    if not txt:
        await msg.reply_text("معرفتش أسمع المقطع، ابعت مقطع أوضح وأطول من 10 ثواني.")
        return

    yt_link, yt_title = search_in_db(txt)
    source = "من قاعدة البيانات المحفوظة ✅"
    if not yt_link:
        yt_link, yt_title = search_youtube_mohamed_abada(txt)
        source = "من يوتيوب 🔍"
        if yt_link:
            save_to_db(yt_title, yt_link, " ".join(txt.split()[:20]))

    reply = f"📝 التفريغ:\n\n{txt}\n\n"
    if yt_link:
        reply += f"🎧 التلاوة الكاملة - الشيخ محمد عبادة:\n{yt_title}\n{yt_link}\n\n({source})"
    else:
        reply += "⚠️ ملقيتش تلاوة مطابقة للشيخ محمد عبادة.\nالبوت ده مخصص للشيخ محمد عبادة فقط، ومش بيجيب نتائج لأي شيخ تاني."
    await msg.reply_text(reply)

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT | filters.VIDEO | filters.VOICE | filters.AUDIO | filters.Document.ALL, handle_message))
    print("Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
