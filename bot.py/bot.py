import os, yt_dlp, requests
from groq import Groq
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

TOKEN = os.getenv("TELEGRAM_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

groq = Groq(api_key=GROQ_KEY)

def download_audio(url):
    opts = {'format':'bestaudio/best','outtmpl':'audio.%(ext)s',
    'postprocessors':[{'key':'FFmpegExtractAudio','preferredcodec':'mp3'}],'quiet':True}
    with yt_dlp.YoutubeDL(opts) as ydl: ydl.download([url])
    return "audio.mp3"

def transcribe(path):
    with open(path,"rb") as f:
        return groq.audio.transcriptions.create(model="whisper-large-v3-turbo", file=f, language="ar", response_format="text")

def identify_ayah(text):
    # بيستخدم Gemini عشان يجيب السورة والآية
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}"
    prompt = f"هذا تفريغ تلاوة قرآن، ممكن يكون فيه أخطاء تشكيل. حدد السورة ورقم الآية فقط، وارجع بصيغة: السورة - الآية. التفريغ: {text}"
    r = requests.post(url, json={"contents":[{"parts":[{"text":prompt}]}]}).json()
    try: return r['candidates'][0]['content']['parts'][0]['text']
    except: return text[:200]

def youtube_search(query):
    opts={'quiet':True,'extract_flat':True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query} محمد عبادة تلاوة", download=False)
        return "https://www.youtube.com/watch?v="+info['entries'][0]['id'] if info['entries'] else None

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    await msg.reply_text("سمعته، بفرغه بأحدث موديل... ⏳")
    try:
        if msg.text and "http" in msg.text:
            path = download_audio(msg.text)
        elif msg.voice or msg.video or msg.audio:
            f = await (msg.voice or msg.video or msg.audio).get_file()
            await f.download_to_drive("audio.mp3"); path="audio.mp3"
        else: return
        text = transcribe(path)
        ayah = identify_ayah(text)
        link = youtube_search(ayah)
        await msg.reply_text(f"🎧 سمعت:\n{text}\n\n📖 الآية: {ayah}\n\n🔗 التلاوة الكاملة:\n{link}")
    except Exception as e:
        await msg.reply_text(f"حصل مشكلة: {e}")

app = Application.builder().token(TOKEN).build()
app.add_handler(MessageHandler(filters.TEXT | filters.VOICE | filters.VIDEO | filters.AUDIO, handle))
print("Bot is running...")
app.run_polling()
