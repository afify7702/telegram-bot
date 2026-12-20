import os
import json
import re
import subprocess
import sys
import requests
import telebot

try:
    import yt_dlp
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
bot = telebot.TeleBot(BOT_TOKEN)

@bot.message_handler(commands=['debug'])
def debug(message):
    has_key = bool(GROQ_KEY)
    key_start = ""
    if GROQ_KEY:
        key_start = GROQ_KEY[:4]
    txt = "GROQ_KEY موجود؟ " + str(has_key) + "\n"
    txt = txt + "بيبدأ بـ: " + key_start + "\n"
    txt = txt + "طوله: " + str(len(GROQ_KEY) if GROQ_KEY else 0)
    bot.reply_to(message, txt)

def listen_to_audio(mp3_path):
    try:
        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {"Authorization": "Bearer " + str(GROQ_KEY)}
        with open(mp3_path, "rb") as f:
            files = {"file": f}
            data = {"model": "whisper-large-v3-turbo", "language": "ar"}
            r = requests.post(url, headers=headers, files=files, data=data, timeout=60)
            print("GROQ STATUS:", r.status_code)
            print("GROQ RESP:", r.text[:300])
        return r.json().get("text", "")
    except Exception as e:
        print("LISTEN FAIL:", e)
        return ""

def search_obada(q):
    try:
        sq = "ytsearch3:" + q + " Mohamed Obada"
        cmd = ["yt-dlp", "--dump-json", "--no-warnings", sq]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split("\n"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
                ch = (d.get("channel", "") + " " + d.get("uploader", "")).lower()
                if "obada" in ch or "mohoobada" in ch:
                    return "https://youtu.be/" + str(d.get("id"))
            except Exception:
                continue
    except Exception:
        pass
    return None

def send_result(chat_id, heard):
    q = " ".join(heard.split()[:8])
    link = search_obada(q)
    lines = []
    lines.append("الشيخ محمد عبادة فقط")
    lines.append("")
    lines.append("سمعت جزء منه:")
    lines.append(heard[:80])
    lines.append("")
    if link:
        lines.append("نفس التلاوة بالظبط:")
        lines.append(link)
        lines.append("")
    else:
        lines.append("ملقيتش نفس التلاوة في قناة الشيخ")
        lines.append("")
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
    m = "بوت الشيخ محمد عبادة فقط\n"
    m = m + "ابعت فيديو او لينك من اي موقع\n"
    m = m + "هسمع جزء منه واجيبلك نفس التلاوة"
    bot.reply_to(message, m)

@bot.message_handler(commands=['stats'])
def stats(message):
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "مش مسموح ليك")
        return
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
        c = len(users)
    except Exception:
        c = 0
    bot.reply_to(message, "عدد المستخدمين: " + str(c))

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
        subprocess.run(["ffmpeg", "-y", "-i", "input_video.mp4", "-t", "40", "audio.mp3"], capture_output=True, timeout=60)
        heard = listen_to_audio("audio.mp3")
        for fp in ["input_video.mp4", "audio.mp3"]:
            try:
                os.remove(fp)
            except Exception:
                pass
        if heard:
            send_result(message.chat.id, heard)
        else:
            bot.send_message(message.chat.id, "معرفتش اسمع، اتاكد ان GROQ_API_KEY محطوط")
    except Exception as e:
        print("FILE FAIL:", e)
        bot.reply_to(message, "حصل مشكلة وانا بسمع الفيديو")

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle(message):
    txt = message.text.strip()
    if 'http' not in txt:
        bot.reply_to(message, "ابعت لينك او فيديو")
        return
    bot.reply_to(message, "بحمل اللينك وبسمع جزء منه...")
    try:
        try:
            os.remove("audio.mp3")
        except Exception:
            pass
        cmd = ["yt-dlp", "-x", "--audio-format", "mp3"]
        cmd.append("--audio-quality")
        cmd.append("5")
        cmd.append("--download-sections")
        cmd.append("*00:00:00-00:00:40")
        cmd.append("-o")
        cmd.append("audio.%(ext)s")
        cmd.append("--no-warnings")
        cmd.append(txt)
        subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if not os.path.exists("audio.mp3"):
            bot.reply_to(message, "اللينك مقفول، ابعت الفيديو نفسه")
            return
        heard = listen_to_audio("audio.mp3")
        try:
            os.remove("audio.mp3")
        except Exception:
            pass
        if heard:
            send_result(message.chat.id, heard)
        else:
            bot.reply_to(message, "معرفتش اسمع، اتاكد ان GROQ_API_KEY محطوط")
    except Exception as e:
        print("LINK FAIL:", e)
        bot.reply_to(message, "اللينك مقفول، ابعت الفيديو نفسه")

bot.infinity_polling()
