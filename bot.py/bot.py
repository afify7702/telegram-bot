import os
import requests
import logging
import urllib.parse
import re
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

GROQ_API_KEY = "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"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-20b"
CHANNEL = "@mohoobada"

logging.basicConfig(level=logging.INFO)

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def get_youtube_link(surah_name):
    query = urllib.parse.quote(f"سورة {surah_name}")
    return f"https://www.youtube.com/{CHANNEL}/search?query={query}"

def get_title_from_youtube_link(url):
    # نجيب عنوان الفيديو من يوتيوب نفسه، مش من اللينك
    try:
        oembed = f"https://www.youtube.com/oembed?url={urllib.parse.quote(url)}&format=json"
        r = requests.get(oembed, timeout=8)
        if r.status_code == 200:
            return r.json().get("title", "")
    except:
        pass
    return ""

def extract_surah_from_text(text):
    for s in SURAHS:
        if s in text:
            return s
    m = re.search(r'surah[/_\-]?(\d+)', text, re.IGNORECASE)
    if m:
        try:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(SURAHS):
                return SURAHS[idx]
        except:
            pass
    return None

def ask_groq(prompt):
    try:
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        data = {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": "أنت مساعد بوت القرآن الكريم الخاص بالشيخ محمد عبادة. جاوب بالعربية الفصحى البسيطة بأسلوب هادي وروحاني، واذكر اسم السورة ورقم الآية دائما. لا تطلب من المستخدم رقم آية أبدا."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.7,
            "max_tokens": 1000
        }
        r = requests.post(GROQ_URL, headers=headers, json=data, timeout=30)
        if r.status_code != 200:
            return f"خطأ من Groq: {r.status_code} - {r.text[:300]}"
        return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return f"حصل خطأ: {e}"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك في بوت الشيخ محمد عبادة 🌙\n\n"
        "ابعت أي لينك تلاوة من أي موقع أو من اليوتيوب، وأنا أجيبهالك من قناته\n"
        "أو ابعت: تلاوة سورة يوسف"
    )

async def debug(update: Update, context: ContextTypes.DEFAULT_TYPE):
    test = ask_groq("قول: البوت شغال تمام")
    await update.message.reply_text(f"✅ بوت الشيخ محمد عبادة شغال\n\nرد Groq:\n{test}")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if "http" in text or "www." in text:
        await update.message.reply_text("لحظة... بجيبلك نفس التلاوة من قناة الشيخ 👳")
        # 1- نحاول نطلع السورة من اللينك نفسه
        surah = extract_surah_from_text(text)
       
