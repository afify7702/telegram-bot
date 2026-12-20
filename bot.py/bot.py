import os
import json
import re
import subprocess
import sys
import telebot
from urllib.parse import quote

try:
    import yt_dlp
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)

def normalize(text):
    text = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', text)
    text = text.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ٱ', 'ا')
    text = text.replace('ة', 'ه').replace('ى', 'ي')
    text = re.sub(r'[^a-zA-Z0-9\u0600-\u06FF ]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

VERSES = {
    "لا اله الا انت سبحانك اني كنت من الظالمين": "سورة الأنبياء",
    "اني كنت من الظالمين": "سورة الأنبياء",
    "الله لا اله الا هو الحي القيوم": "سورة البقرة",
    "قل هو الله احد": "سورة الإخلاص",
    "قل اعوذ برب الفلق": "سورة الفلق",
    "قل اعوذ برب الناس": "سورة الناس",
    "انا اعطيناك الكوثر": "سورة الكوثر",
    "تبارك الذي بيده الملك": "سورة الملك",
    "الكهف": "سورة الكهف",
    "يوسف": "سورة يوسف",
    "مريم": "سورة مريم",
    "طه": "سورة طه",
    "الفاتحه": "سورة الفاتحة",
    "الواقعه": "سورة الواقعة",
    "يس": "سورة يس",
    "الرحمن": "سورة الرحمن",
}

def get_surah_from_audio(audio_text):
    norm = normalize(audio_text)
    for v, s in VERSES.items():
        if normalize(v) in norm:
            return s
    return ""

def transcribe_mp3(mp3_path):
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("tiny", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(mp3_path, language="ar")
        text = " ".join([s.text for s in segments])
        print("TRANSCRIBED:", text)
        return text
    except Exception as e:
        print("WHISPER FAIL:", e)
        return ""

def search_in_obada_channel(query):
    try:
        r = subprocess.run(["yt-dlp", "--dump-json", "--no-warnings", "ytsearch3:" + query + " محمد عبادة"], capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split("\n"):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                ch = (data.get("channel", "") + " " + data.get("uploader", "")).lower()
                if "obada" in ch or "عبادة" in ch or "mohoobada" in ch:
                    return "https://youtu.be/" + str(data.get("id"))
            except Exception:
                continue
    except Exception as e:
        print("SEARCH FAIL:", e)
    return None

def process_and_reply(chat_id, audio_text):
    if not audio_text:
        bot.send_message(chat_id, "معرفتش أسمع الفيديو ده")
        return
    norm = normalize(audio_text)
    words = norm.split()[:8]
    query = " ".join(words)
    exact_link = search_in_obada_channel(query)
    surah = get_surah_from_audio(audio_text)
    msg = "🎬 الشيخ محمد عبادة
