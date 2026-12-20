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

def extract_surah_from_text(text):
    # 1- ندور على اسم سورة جوه اللينك نفسه
    for s in SURAHS:
        if s in text:
            return s
    # 2- ندور على رقم السورة زي surah/12 أو surah-12 أو 12
    m = re.search(r'surah[/_\-]?(\d+)', text, re.IGNORECASE)
    if m:
        try:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(SURAHS):
                return SURAHS[idx]
        except:
            pass
    # 3- نحاول نفتح اللينك ونجيب عنوان الصفحة منه، من غير ما نطلب من المستخدم حاجة
    try:
        r = requests.get(text.strip().split()[0], timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        html = r.text[:5000]
        for s in SURAHS:
            if s in html:
                return s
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
        "ابعت أي لينك تلاوة من أي موقع، وأنا أجيبهالك من قناته على اليوتيوب\n"
        "أو ابعت: تلاوة سورة يوسف\n"
        "أو اسأل أي سؤال عن القرآن"
    )

async def debug(update: Update, context: ContextTypes.DEFAULT_TYPE):
    test = ask_groq("قول: البوت شغال تمام")
    await update.message.reply_text(f"✅ بوت الشيخ محمد عبادة شغال\n\nرد Groq:\n{test}")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    # لو بعت لينك من أي موقع -> يجيبها من القناة من غير ما يطلب أي حاجة
    if "http" in text or "www." in text:
        await update.message.reply_text("لحظة... بجيبلك نفس التلاوة من قناة الشيخ 👳")
        surah = extract_surah_from_text(text)
        if surah:
            link = get_youtube_link(surah)
            await update.message.reply_text(
                f"🎧 تلاوة سورة {surah} - الشيخ محمد عبادة\n"
                f"من قناته الرسمية 👇\n{link}"
            )
        else:
            # مش هنطلب رقم آية، هنبعت القناة على طول
            await update.message.reply_text(
                f"🎧 قناة الشيخ محمد عبادة الرسمية 👇\n"
                f"https://www.youtube.com/@mohoobada\n\n"
                f"هتلاقي كل التلاوات هناك"
            )
        return
    # لو طلب تلاوة بالاسم
    if "تلاوة" in text or "سورة" in text or "سوره" in text:
        surah = text.replace("تلاوة", "").replace("سورة", "").replace("سوره", "").strip() or text
        link = get_youtube_link(surah)
        await update.message.reply_text(
            f"🎧 تلاوة سورة {surah} - الشيخ محمد عبادة\n\n"
            f"من قناته الرسمية 👇\n{link}"
        )
        return
    await update.message.reply_text("لحظة واحدة... بجهز إجابتك ⏳")
    answer = ask_groq(text)
    await update.message.reply_text(answer)

def main():
    if not TELEGRAM_TOKEN:
        print("❌ TELEGRAM_TOKEN مش موجود")
        return
    print("✅ البوت بيشتغل...")
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("debug", debug))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()

if __name__ == "__main__":
    main()
