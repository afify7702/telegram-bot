import os
import re
import requests
from bs4 import BeautifulSoup
import yt_dlp
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
SHEIKH = "محمد عبادة"

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

# ============ أدوات مساعدة ============

def get_surah_from_text(text):
    if not text:
        return None
    for s in SURAHS:
        if s in text:
            return s
    return None

def get_title_from_url(url):
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        soup = BeautifulSoup(r.text, "html.parser")
        return soup.title.string if soup.title else ""
    except:
        return ""

def transcribe_audio(path):
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("tiny", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(path, language="ar", beam_size=1)
        text = " ".join([seg.text for seg in segments])
        return text.strip()
    except Exception as e:
        print("transcribe error:", e)
        return ""

def format_duration(sec):
    if not sec:
        return "؟"
    m = int(sec // 60)
    s = int(sec % 60)
    return f"{m}:{s:02d}"

def search_youtube(query_text, surah=None):
    # بندور بالآيات / اسم السورة + اسم الشيخ، مش بالعنوان بتاع الموقع
    if surah:
        query = f"سورة {surah} {SHEIKH}"
    else:
        # لو معرفناش السورة، ندور بأول كلمات من الآيات
        words = query_text.split()[:8]
        query = " ".join(words) + f" {SHEIKH}"
    
    ydl_opts = {"quiet": True, "noplaylist": True, "extract_flat": False, "skip_download": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"ytsearch5:{query}", download=False)
        results = []
        if info and info.get("entries"):
            for v in info["entries"]:
                title = v.get("title", "")
                if "عبادة" in title:
                    link = f"https://www.youtube.com/watch?v={v['id']}"
                    dur = format_duration(v.get("duration"))
                    results.append(f"🎧 {title}\n⏱️ المدة: {dur}\n🔗 {link}")
        return results

def download_audio_from_link(url, out="temp_link.mp3"):
    # بننزل أول دقيقة بس عشان نسمعها ونطلع الآيات
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out,
        "quiet": True,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}],
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        return out
    except:
        try:
            r = requests.get(url, timeout=15)
            open(out, "wb").write(r.content)
            return out
        except:
            return None

# ============ الهاندلرز ============

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلا بيك 🎧\n\n"
        "أنا مخصص للشيخ محمد عبادة بس\n\n"
        "ابعتلي بأي طريقة:\n"
        "1️⃣ Forward لأي مقطع من واتس / فيس / تيك توك / انستا / تليجرام\n"
        "2️⃣ لينك من أي موقع / يوتيوب\n"
        "3️⃣ مقطع صوت / فيديو على طول\n\n"
        "وهجيبلك نفس التلاوة بالظبط من اليوتيوب لمحمد عبادة"
    )

async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # ده اللي بيستقبل Forward: فويس / صوت / فيديو / ملف
    msg = update.message
    await msg.reply_text("وصلني المقطع ✅\nبسمعه دلوقتي... 🎧⏳")

    file = None
    ext = "mp3"
    if msg.voice:
        file = await msg.voice.get_file()
        ext = "ogg"
    elif msg.audio:
        file = await msg.audio.get_file()
        ext = "mp3"
    elif msg.video:
        file = await msg.video.get_file()
        ext = "mp4"
    elif msg.video_note:
        file = await msg.video_note.get_file()
        ext = "mp4"
    elif msg.document:
        file = await msg.document.get_file()
        ext = "mp4"

    if not file:
        await msg.reply_text("ابعت المقطع كصوت أو فيديو")
        return

    path = f"temp_{msg.message_id}.{ext}"
    await file.download_to_drive(path)

    # نسمع الآيات اللي في المقطع
    verses = transcribe_audio(path)
    if os.path.exists(path):
        os.remove(path)

    if not verses:
        await msg.reply_text("معرفتش أسمع المقطع، ابعت مقطع أوضح وأطول من 10 ثواني")
        return

    surah = get_surah_from_text(verses)
    await msg.reply_text(f"سمعت الآيات دي:\n{verses[:200]}...\n\nبدور على نفس التلاوة لمحمد عبادة...")

    results = search_youtube(verses, surah)
    if results:
        reply = f"لقيتها ✅\n\n"
        if surah:
            reply += f"📖 سورة {surah}\n🎙️ الشيخ محمد عبادة\n\n"
        reply += "\n\n---\n\n".join(results[:3])
        reply += "\n\nاختار اللي مدته شبه مقطعك، دي كل تلاوات نفس السورة لمحمد عبادة"
        await msg.reply_text(reply)
    else:
        await msg.reply_text("ملقيتش نفس الآيات دي لمحمد عبادة على اليوتيوب 😢")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # ده اللي بيستقبل اللينكات + لو كتبت اسم السورة
    text = update.message.text.strip()
    urls = re.findall(r"https?://\S+", text)

    # لو مفيش لينك، بس كاتب اسم سورة
    if not urls:
        surah = get_surah_from_text(text)
        if surah:
            await update.message.reply_text(f"بدور على سورة {surah} لمحمد عبادة... ⏳")
            results = search_youtube(text, surah)
            if results:
                await update.message.reply_text(f"لقيتها ✅\n\n📖 سورة {surah}\n🎙️ محمد عبادة\n\n" + "\n\n---\n\n".join(results[:3]))
            else:
                await update.message.reply_text("ملقيتهاش")
            return
        await update.message.reply_text("ابعت لينك أو Forward لمقطع أو اسم السورة")
        return

    url = urls[0]
    await update.message.reply_text("تمام، وصلني اللينك...\nمش هعتمد على العنوان، هسمع الصوت نفسه 🎧⏳")

    # 1. نحاول نجيب اسم السورة من العنوان كمحاولة سريعة
    title = get_title_from_url(url)
    surah = get_surah_from_text(title) or get_surah_from_text(text)

    # 2. لو العنوان مش واضح أو مختلف عن اليوتيوب، نسمع أول دقيقة من اللينك
    verses = ""
    if not surah or "youtube.com" in url or "youtu.be" in url:
        audio_path = download_audio_from_link(url)
        if audio_path and os.path.exists(audio_path):
            verses = transcribe_audio(audio_path)
            os.remove(audio_path)
            if verses:
                surah_from_audio = get_surah_from_text(verses)
                if surah_from_audio:
                    surah = surah_from_audio

    if not surah and not verses:
        await update.message.reply_text("معرفتش أطلع اسم السورة من اللينك ده 😢\nلو اللينك من فيس / انستا / تيك توك، اعمله Download وابعتهولي Forward أحسن، لأن اللينك بيكون مقفول")
        return

    # 3. ندور على اليوتيوب
    search_text = verses if verses else (title or text)
    results = search_youtube(search_text, surah)

    if results:
        reply = f"هي دي بالظبط ✅\n\n"
        if surah:
            reply += f"📖 سورة {surah}\n🎙️ الشيخ محمد عبادة\n"
        if verses:
            reply += f"\nسمعت الآيات دي: {verses[:120]}...\n"
        reply += "\n" + "\n\n---\n\n".join(results[:3])
        reply += "\n\nاختار اللي مدته شبه اللينك الأصلي، لأن الشيخ عنده كذا تلاوة لنفس السورة"
        await update.message.reply_text(reply)
    else:
        await update.message.reply_text(f"ملقيتش سورة {surah or ''} لمحمد عبادة")

if __name__ == "__main__":
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.VIDEO | filters.VIDEO_NOTE | filters.Document.ALL, handle_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot is running...")
    app.run_polling()
