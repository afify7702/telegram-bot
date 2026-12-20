import os
import json
import re
import subprocess
import sys
import telebot
from urllib.parse import quote

# لو yt-dlp مش موجود، نزله لوحده
try:
    import yt_dlp
except:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)

VERSES = {
    "لا إله إلا أنت سبحانك إني كنت من الظالمين": "سورة الأنبياء",
    "لا اله الا انت سبحانك اني كنت من الظالمين": "سورة الأنبياء",
    "إني كنت من الظالمين": "سورة الأنبياء",
    "الله لا إله إلا هو الحي القيوم": "سورة البقرة",
    "آية الكرسي": "سورة البقرة",
    "قل هو الله أحد": "سورة الإخلاص",
    "قل أعوذ برب الفلق": "سورة الفلق",
    "قل أعوذ برب الناس": "سورة الناس",
    "إنا أعطيناك الكوثر": "سورة الكوثر",
    "تبارك الذي بيده الملك": "سورة الملك",
    "يس": "سورة يس",
    "الرحمن": "سورة الرحمن",
    "الكهف": "سورة الكهف",
    "يوسف": "سورة يوسف",
    "مريم": "سورة مريم",
    "طه": "سورة طه",
    "الفاتحة": "سورة الفاتحة",
    "الواقعة": "سورة الواقعة",
    "الملك": "سورة الملك",
    "النبأ": "سورة النبأ",
    "عم يتساءلون": "سورة النبأ",
    "هل أتاك حديث الغاشية": "سورة الغاشية",
    "والضحى": "سورة الضحى",
    "ألم نشرح": "سورة الشرح",
    "إنا أنزلناه في ليلة القدر": "سورة القدر",
    "إذا زلزلت الأرض": "سورة الزلزلة",
    "القارعة": "سورة القارعة",
    "ألهاكم التكاثر": "سورة التكاثر",
    "والعصر": "سورة العصر",
    "ويل لكل همزة": "سورة الهمزة",
    "ألم تر كيف فعل ربك بأصحاب الفيل": "سورة الفيل",
    "لإيلاف قريش": "سورة قريش",
    "أرأيت الذي يكذب بالدين": "سورة الماعون",
    "تبت يدا أبي لهب": "سورة المسد",
    "إذا جاء نصر الله": "سورة النصر",
}

def clean_title(title):
    title = re.sub(r'\d+K views.*?\|\s*', '', title)
    title = re.sub(r'\d+.*reactions.*?\|\s*', '', title)
    title = title.replace('روابط التلاوة في التعليقات ⬇️', '')
    title = title.replace('محمد عبادة - Mohamed Obada', '')
    title = title.replace('|', ' ').strip()
    return title

def get_surah_from_title(title):
    title_clean = clean_title(title)
    for verse, surah in VERSES.items():
        if verse in title or verse in title_clean:
            return surah
    if 'سورة' in title_clean:
        s = 'سورة ' + title_clean.split('سورة')[-1].strip()
        s = s.split('|')[0].split('-')[0].split('بصوت')[0].split('(')[0].split('#')[0].strip()
        return s
    return title_clean[:60]

def get_title(url):
    try:
        result = subprocess.run(["yt-dlp", "--get-title", "--no-warnings", url], capture_output=True, text=True, timeout=30)
        return result.stdout.strip()
    except:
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
    bot.reply_to(message, "ابعت لينك التلاوة من أي موقع، وهبعتلك السورة كاملة من يوتيوب بصوت الشيخ محمد عبادة")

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
    if 'سورة' in text and 'http' in text:
        surah = 'سورة ' + text.split('سورة')[-1].strip().split('\n')[0].split('http')[0].strip()
    else:
        bot.reply_to(message, "⏳ بتعرف على الفيديو...")
        title = get_title(text)
        print(f"TITLE: {title}")
        surah = get_surah_from_title(title)
        if not surah or len(surah) < 2:
            bot.reply_to(message, "معرفتش أتعرف على الفيديو ده\nابعتلي كده:\nسورة الأنبياء\n+ اللينك")
            return
    search = quote(f"{surah} الشيخ محمد عبادة كاملة")
    full_link = f"https://www.youtube.com/results?search_query={search}"
    bot.reply_to(message, f"🕋 {surah} كاملة بصوت الشيخ محمد عبادة\n\n📖 اسمعها من يوتيوب من هنا:\n{full_link}\n\nقناته الرسمية:\nhttps://www.youtube.com/@mohoobada")

bot.infinity_polling()
