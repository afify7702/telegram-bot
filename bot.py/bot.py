import os, uuid, yt_dlp, requests
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

TOKEN = os.getenv("TELEGRAM_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

def download_audio(url):
    for f in os.listdir("."):
        if f.startswith("audio_") and f.endswith(".mp3"):
            try: os.remove(f)
            except: pass
    name = f"audio_{uuid.uuid4().hex[:8]}"
    opts = {'format':'bestaudio/best','outtmpl':f'{name}.%(ext)s',
    'postprocessors':[{'key':'FFmpegExtractAudio','preferredcodec':'mp3'}],
    'quiet':True, 'overwrites': True}
    with yt_dlp.YoutubeDL(opts) as ydl: ydl.download([url])
    return f"{name}.mp3"

def transcribe(path):
    with open(path,"rb") as f:
        r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
        headers={"Authorization": f"Bearer {GROQ_KEY}"},
        files={"file": f},
        data={"model":"whisper-large-v3-turbo","language":"ar"})
        return r.json().get("text","")

def identify_ayah(text):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
    prompt = "هذا تفريغ تلاوة قران، حدد السورة ورقم الاية فقط. التفريغ: " + text
    r = requests.post(url, json={"contents":[{"parts":[{"text":prompt}]}]}).json()
    try:
        return r['candidates'][0]['content']['parts'][0]['text']
    except:
        return text[:200]

def get_youtube_link(surah_name):
    query = f"سورة {surah_name} محمد عبادة تلاوة"
    opts = {'quiet': True, 'extract_flat': True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
            if info['entries']:
                return "https://www.youtube.com/watch?v=" + info['entries'][0]['id']
    except:
        pass
    return "https://www.youtube.com/@mohoobada"

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    await msg.reply_text("سمعته، بفرغه بأحدث موديل... ⏳")
    try:
        if msg.text and "http" in msg.text:
            path = download_audio(msg.text)
        elif msg.voice or msg.video or msg.audio:
            f = await (msg.voice or msg.video or msg.audio).get_file()
            path = f"audio_{uuid.uuid4().hex[:8]}.mp3"
            await f.download_to_drive(path)
        else:
            return
        text = transcribe(path)
        ayah = identify_ayah(text)
        link = get_youtube_link(ayah)
        await msg.reply_text(f"سمعت: {text}\n\nالاية: {ayah}\n\nالتلاوة الكاملة: {link}")
        try: os.remove(path)
        except: pass
    except Exception as e:
        await msg.reply_text(f"حصل مشكلة: {e}")

app = Application.builder().token(TOKEN).build()
app.add_handler(MessageHandler(filters.TEXT | filters.VOICE | filters.VIDEO | filters.AUDIO, handle))
print("Bot is running...")
app.run_polling()
