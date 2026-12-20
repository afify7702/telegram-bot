import os
import json
import re
import subprocess
import sys
import telebot
from urllib.parse import quote

try:
    import yt_dlp
except:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)

def normalize(text):
    text = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', text)
    text = text.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ٱ', 'ا')
    text = text.replace('ة', 'ه').replace('ى', 'ي')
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

def clean_title(title):
    title = re.sub(r'\d+K views.*?\|\s*', '', title)
    title = re.sub(r'\d+.*reactions.*?\|\s*', '', title)
    title = title.replace('روابط التلاوة في التعليقات ⬇️', '')
    title = title.replace('محمد عبادة - Mohamed Obada', '')
    title = title.replace('|', ' ').strip()
    return title

def get_title(url):
    try:
        r = subprocess.run(["yt-dlp", "--get-title", "--no-warnings", url], capture_output=True, text=True, timeout=30)
        return r.stdout.strip()
    except:
        return ""

def search_youtube(query):
    # ندور في يوتيوب ونرجع أول فيديو
    try:
        r = subprocess.run(["yt-dlp", "--get-id", "--no-warnings", f"ytsearch1:{query}"], capture_output=True, text=True, timeout=40)
        vid = r.stdout.strip().split('\n')[0]
        if vid:
            return f"https://youtu.be/{vid}"
    except Exception as e:
        print(f"SEARCH FAIL: {e}")
    return None

def get_surah(title):
    norm = normalize(title)
    for v, s in VERSES.items():
        if normalize(v) in norm:
            return s
    if 'سورة' in title:
        return 'سورة ' + title.split('سورة')[-1].strip().split('|')[0].split('-')[0].strip()
    return ""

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
    bot.reply_to(message, "ابعت لينك التلاوة من أي موقع، وهبعتلك نفس التلاوة من يوتيوب")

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
    clean = clean_title(title)
    clean_no_tashkeel = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', clean)

    # 1 - جرب نفس الفيديو بالظبط
    link = search_youtube(f"{clean_no_tashkeel} محمد عبادة")
    if link:
        bot.reply_to(message, f"🎬 نفس التلاوة من يوتيوب:\n{link}")
        return

    # 2 - جرب بالآية من غير تشكيل
    link2 = search_youtube(f"{normalize(clean)} محمد عبادة")
    if link2:
        bot.reply_to(message, f"🎬 نفس التلاوة من يوتيوب:\n{link2}")
        return

    # 3 - لو مش موجود على يوتيوب، جيب السورة كاملة
    surah = get_surah(title)
    if surah:
        search = quote(f"{surah} الشيخ محمد عبادة كاملة")
        full_link = f"https://www.youtube.com/results?search_query={search}"
        bot.reply_to(message, f"⚠️ الفيديو ده مش موجود بنفس العنوان على يوتيوب\n\n🕋 بس جبتلك {surah} كاملة بصوت الشيخ محمد عبادة:\n{full_link}")
        return

    # 4 - آخر حل: لينك بحث بالعنوان نفسه
    search = quote(f"{clean_no_tashkeel} محمد عبادة")
    bot.reply_to(message, f"⚠️ ملقيتش نفس الفيديو بالظبط، بس دور هنا:\nhttps://www.youtube.com/results?search_query={search}")

bot.infinity_polling()
