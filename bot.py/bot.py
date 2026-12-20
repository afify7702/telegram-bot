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

def clean(t):
    t = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', t)
    t = t.replace('أ', 'ا')
    t = t.replace('إ', 'ا')
    t = t.replace('آ', 'ا')
    t = t.replace('ٱ', 'ا')
    t = t.replace('ة', 'ه')
    t = t.replace('ى', 'ي')
    return t.strip()

def get_title(url):
    try:
        r = subprocess.run(
            ["yt-dlp", "--get-title", "--no-warnings", url],
            capture_output=True, text=True, timeout=30
        )
        return r.stdout.strip()
    except Exception:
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

def send_result(chat_id, txt):
    q = clean(txt)
    q = " ".join(q.split()[:8])
    link = search_obada(q)
    lines = []
    lines.append("الشيخ محمد عبادة فقط")
    lines.append("")
    lines.append("التلاوة اللي بعتها:")
    lines.append(txt[:80])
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
    m = m + "ابعت لينك من اي موقع\n"
    m = m + "وهجيبلك نفس التلاوة من يوتيوب"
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

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle(message):
    txt = message.text.strip()
    if 'http' not in txt:
        bot.reply_to(message, "ابعت لينك التلاوة")
        return
    bot.reply_to(message, "بدور على نفس التلاوة في قناة الشيخ...")
    title = get_title(txt)
    if not title:
        bot.reply_to(message, "اللينك مقفول او خاص، ابعت الفيديو نفسه")
        return
    send_result(message.chat.id, title)

bot.infinity_polling()
