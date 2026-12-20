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
    text = text.replace('أ', 'ا')
    text = text.replace('إ', 'ا')
    text = text.replace('آ', 'ا')
    text = text.replace('ٱ', 'ا')
    text = text.replace('ة', 'ه')
    text = text.replace('ى', 'ي')
    text = re.sub(r'[^a-zA-Z0-9\u0600-\u06FF ]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

VERSES = {
    "لا اله الا انت سبحانك": "سورة الأنبياء",
    "اني كنت من الظالمين": "سورة الأنبياء",
    "الله لا اله الا هو الحي القيوم": "سورة البقرة",
    "قل هو الله احد": "سورة الإخلاص",
    "قل اعوذ برب الفلق": "سورة الفلق",
    "قل اعوذ برب الناس": "سورة الناس",
    "انا اعطيناك الكوثر": "سورة الكوثر",
}

def get_surah(txt):
    norm = normalize(txt)
    for v, s in VERSES.items():
        if normalize(v) in norm:
            return s
    return ""

def transcribe_mp3(mp3_path):
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("tiny", device="cpu", compute_type="int8")
        segs, _ = model.transcribe(mp3_path, language="ar")
        out = " ".join([s.text for s in segs])
        print("TRANSCRIBED:", out)
        return out
    except Exception as e:
        print("WHISPER FAIL:", e)
        return ""

def search_channel(query):
    try:
        search_q = "ytsearch3:" + query + " Mohamed Obada"
        cmd = ["yt-dlp", "--dump-json", "--no-warnings", search_q]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split("\n"):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                ch = (data.get("channel", "") + " " + data.get("uploader", "")).lower()
                if "obada" in ch or "mohoobada" in ch:
                    vid = str(data.get("id"))
                    return "https://youtu.be/" + vid
            except Exception:
                continue
    except Exception as e:
        print("SEARCH FAIL:", e)
    return None

def get_title(url):
    try:
        r = subprocess.run(["yt-dlp", "--get-title", "--no-warnings", url], capture_output=True, text=True, timeout=30)
        return r.stdout.strip()
    except Exception:
        return ""

def reply_result(chat_id, search_text, mode):
    surah = get_surah(search_text)
    norm = normalize(search_text)
    words = norm.split()[:8]
    query = " ".join(words)
    link = search_channel(query)
    lines = []
    lines.append("الشيخ محمد عبادة فقط")
    lines.append("")
    if mode == "audio":
        lines.append("سمعت جزء منه:")
    else:
        lines.append("عنوان الفيديو:")
    lines.append(search_text[:80])
    lines.append("")
    if link:
        lines.append("نفس التلاوة بالظبط:")
        lines.append(link)
        lines.append("")
    if surah:
        q = quote(surah + " محمد عبادة كاملة")
        lines.append(surah + " كاملة:")
        lines.append("https://www.youtube.com/results?search_query=" + q)
        lines.append("")
    if not link and not surah:
        lines.append("ملقيتش التلاوة في قناة الشيخ")
    lines.append("قناته:")
    lines.append("https://www.youtube.com/@mohoob")
