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
    "تبارك الذي بيده الملك": "سورة الملك",
    "الكهف": "سورة الكهف",
    "يوسف": "سورة يوسف",
    "مريم": "سورة مريم",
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
        cmd = ["yt-dlp", "--dump-json", "--no-warnings"]
        cmd.append("ytsearch3:" + query + " محمد عبادة")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split("\n"):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                ch = (data.get("channel", "") + " " + data.get("uploader", "")).lower()
                if "obada" in ch or "عبادة" in ch or "mohoobada" in ch:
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
        q = quote(surah + " الشيخ محمد عبادة كاملة")
        lines.append(surah + " كاملة:")
        lines.append("https://www.youtube.com/results?search_query=" + q)
        lines.append("")
    if not link and not surah:
        lines.append("ملقيتش التلاوة في قناة الشيخ")
    lines.append("قناته:")
    lines.append("https://www.youtube.com/@mohoobada")
    bot.send_message(chat_id, "\n".join(lines))

@bot.message_handler(commands=['start'])
def start(message):
    uid = message.from_user.id
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
    except Exception:
        users = []
    if uid not in users:
        users.append(uid)
        with open('users.json', 'w') as f:
            json.dump(users, f)
    txt = "بوت الشيخ محمد عبادة فقط\n"
    txt = txt + "ابعت فيديو او لينك من اي موقع\n"
    txt = txt + "هسمع جزء منه واجيبلك نفس التلاوة"
    bot.reply_to(message, txt)

@bot.message_handler(commands=['stats'])
def stats(message):
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "مش مسموح ليك")
        return
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
        count = len(users)
    except Exception:
        count = 0
    bot.reply_to(message, "عدد المستخدمين: " + str(count))

@bot.message_handler(content_types=['video', 'document', 'audio', 'voice'])
def handle_file(message):
    bot.reply_to(message, "وصلني الفيديو، بسمع جزء منه...")
    try:
        if message.video:
            fi = bot.get_file(message.video.file_id)
        elif message.document:
            fi = bot.get_file(message.document.file_id)
        elif message.audio:
            fi = bot.get_file(message.audio.file_id)
        else:
            fi = bot.get_file(message.voice.file_id)
        data = bot.download_file(fi.file_path)
        with open("input_video.mp4", "wb") as f:
            f.write(data)
        # خد صورة من الفيديو - شكل الشيخ
        subprocess.run(["ffmpeg", "-y", "-ss", "5", "-i", "input_video.mp4", "-vframes", "1", "frame.jpg"], capture_output=True, timeout=30)
        if os.path.exists("frame.jpg"):
            try:
                with open("frame.jpg", "rb") as ph:
                    bot.send_photo(message.chat.id, ph, caption="شكل الشيخ في الفيديو اللي بعته")
            except Exception:
                pass
        subprocess.run(["ffmpeg", "-y", "-i", "input_video.mp4", "-t", "40", "audio.mp3"], capture_output=True, timeout=60)
        audio_text = transcribe_mp3("audio.mp3")
        for fp in ["input_video.mp4", "audio.mp3", "frame.jpg"]:
            try:
                os.remove(fp)
            except Exception:
                pass
        if audio_text:
            reply_result(message.chat.id, audio_text, "audio")
        else:
            bot.send_message(message.chat.id, "معرفتش أسمع، ابعت اسم الآية")
    except Exception as e:
        print("FILE FAIL:", e)
        bot.reply_to(message, "حصل مشكلة وانا بسمع الفيديو")

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle_link(message):
    text = message.text.strip()
    if 'http' not in text:
        bot.reply_to(message, "ابعت لينك او فيديو")
        return
    bot.reply_to(message, "بحمل اللينك وبسمع جزء منه...")
    try:
        try:
            os.remove("audio.mp3")
        except Exception:
            pass
        # خد صورة من الفيديو - شكل الشيخ
        try:
            subprocess.run(["yt-dlp", "--get-thumbnail", "--no-warnings", text], capture_output=True, text=True, timeout=30)
        except Exception:
            pass
        cmd = ["yt-dlp", "-x", "--audio-format", "mp3"]
        cmd.append("--audio-quality")
        cmd.append("5")
        cmd.append("--download-sections")
        cmd.append("*00:00:00-00:00:40")
        cmd.append("-o")
        cmd.append("
