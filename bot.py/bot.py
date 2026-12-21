import os, uuid, yt_dlp, requests
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

TOKEN = os.getenv("TELEGRAM_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

def download_audio(url):
    # امسح اي ملف قديم عشان ميسمعش نفس التلاوة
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
    prompt = f"هذا تفريغ تلاوة قرآن، ممكن يكون فيه أخطاء تشكيل. حدد السورة ورقم الآية فقط، وارجع بصيغة: السورة
