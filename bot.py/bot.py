import os
import json
import re
import subprocess
import sys
import telebot

try:
    import yt_dlp
except:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)

def clean_title(title):
    title = re.sub(r'\d+K views.*?\|\s*', '', title)
    title = re.sub(r'\d+.*reactions.*?\|\s*', '', title)
    title = title.replace('روابط التلاوة في التعليقات ⬇️', '')
    title = title.replace('محمد عبادة - Mohamed Obada', '')
    title = title.replace('|', ' ').strip()
    return title

def get_title(url):
    try:
        result = subprocess.run(["yt-dlp", "--get-title", "--no-warnings", url], capture_output=True, text=True, timeout=30)
        return result.stdout.strip()
    except:
        return ""

def get_same_video_on_youtube(title):
    # ندور في يوتيوب بنفس عنوان الفيديو، ونجيب أول فيديو مطابق
    clean = clean_title(title)
    # نشيل التشكيل عشان البحث يظبط
    clean = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', clean)
    query = f"ytsearch1:{clean} محمد عبادة"
    try:
        result = subprocess.run(["yt-dlp", "--get-id", "--no-warnings", query], capture_output=True, text=True, timeout=40)
        video_id = result.stdout.strip().split('\n')[0]
        if video_id:
            return f"https://youtu.be/{video_id}", clean
    except:
        pass
    return None, clean

@bot.message_handler(commands=['start'])
def start(message):
    user_id = message.from_user.id
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
    except:
        users = []
    if user_id not in users:
        users.append(user_id)
        with open('users.json', 'w') as f:
            json.dump(users, f)
    bot.reply_to(message, "ابعت لينك التلاوة من أي موقع، وهبعتلك نفس التلاوة من يوتيوب بصوت الشيخ محمد عبادة")

@bot.message_handler(commands=['stats'])
def stats(message):
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "مش مسموح ليك")
        return
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
        count = len(users)
    except:
        count = 0
    bot.reply_to(message, f"📊 عدد المستخدمين: {count} مستخدم")

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle_link(message):
    text = message.text.strip()
    if 'http' not in text:
        bot.reply_to(message, "ابعت لينك التلاوة")
        return
    bot.reply_to(message, "⏳ بجيبلك نفس الفيديو من يوتيوب...")
    title = get_title(text)
    print(f"TITLE: {title}")
    if not title:
        bot.reply_to(message, "معرفتش أتعرف على الفيديو ده")
        return
    youtube_link, clean = get_same_video_on_youtube(title)
    if not youtube_link:
        bot.reply_to(message, "ملقيتش نفس الفيديو على يوتيوب")
        return
    bot.reply_to(message, f"🎬 نفس التلاوة من يوتيوب:\n{youtube_link}\n\nقناته الرسمية:\nhttps://www.youtube.com/@mohoobada")

bot.infinity_polling()
