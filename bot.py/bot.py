import os
import json
import requests
import telebot
from urllib.parse import quote

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)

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
    bot.reply_to(message, "ابعت لينك التلاوة من يوتيوب، وهجيبلك السورة كاملة بصوت الشيخ محمد عبادة")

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
    if 'youtube.com' not in text and 'youtu.be' not in text:
        bot.reply_to(message, "ابعت لينك يوتيوب صحيح")
        return
    try:
        r = requests.get(f"https://www.youtube.com/oembed?url={text}&format=json", timeout=10)
        title = r.json().get('title', '')
    except:
        title = ''
    surah = title
    if 'سورة' in title:
        surah = 'سورة ' + title.split('سورة')[-1].strip()
        surah = surah.split('|')[0].split('-')[0].split('بصوت')[0].strip()
    elif title:
        surah = title
    else:
        surah = "التلاوة"
    search = quote(f"{surah} الشيخ محمد عبادة كاملة")
    full_link = f"https://www.youtube.com/results?search_query={search}"
    bot.reply_to(message, f"🕋 {surah} كاملة بصوت الشيخ محمد عبادة\n\n📖 اسمع السورة كاملة من هنا:\n{full_link}\n\nقناته الرسمية:\nhttps://www.youtube.com/@mohoobada")

bot.infinity_polling()
