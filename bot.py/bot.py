import os
import re
import telebot
from urllib.parse import quote
import json
ADMIN_ID = 6644529780
bot = telebot.TeleBot(os.environ["TELEGRAM_BOT_TOKEN"])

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
    bot.reply_to(message, "أهلاً بيك ❤️\nابعت لينك أي تلاوة قصيرة، وانا ابعتلك لينكها كاملة على يوتيوب بصوت الشيخ محمد عبادة")

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle_link(message):
    text = message.text.strip()
    if "http" not in text:
        bot.reply_to(message, "ابعت لينك التلاوة 🙏")
        return

    link = re.search(r'https?://\S+', text).group(0)
    extra = text.replace(link, '').strip()

    # لو كتب اسم السورة مع اللينك، هنستخدمه
    # لو لأ، هنستخدم كلمة عامة
    if extra:
        surah = extra.replace("الشيخ", "").replace("محمد عبادة", "").strip()
    else:
        surah = "تلاوة"

    # نجهز لينك بحث يوتيوب كامل بصوت الشيخ محمد عبادة
    query = f"الشيخ محمد عبادة {surah} كاملة"
    search_link = f"https://www.youtube.com/results?search_query={quote(query)}"
    channel_link = "https://www.youtube.com/@mohoobada"

    bot.reply_to(message, f"🕋 {surah} كاملة بصوت الشيخ محمد عبادة\n\nاسمعها كاملة من هنا:\n{search_link}\n\nقناته الرسمية:\n{channel_link}")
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
bot.infinity_polling()
