import os
import requests
import logging
import urllib.parse
import re
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

# ================= المفاتيح =================
GROQ_API_KEY = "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"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-20b"

logging.basicConfig(level=logging.INFO)

# ================= قائمة السور عشان نطلع اسم السورة من اللينك =================
SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def get_youtube_link(surah_name):
    query = f"الشيخ محمد عبادة سورة {surah_name} تلاوة كاملة"
    encoded = urllib.parse.quote(query)
    return f"https://www.youtube.com/results?search_query={encoded}"

def extract_surah_from_text(text):
    # ندور على اسم سورة جوه النص أو اللينك
    for s in SURAHS:
        if s in text:
            return s
    # لو اللينك فيه رقم السورة زي surah/12
    m = re.search(r'surah[/_-]?(\d+)', text, re.IGNORECASE)
    if m:
        try:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(SURAHS):
                return SURAHS[idx]
        except:
            pass
    return None

# ================= Groq - للأسئلة =================
def ask_groq(prompt):
    try:
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
        data = {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": "أنت مساعد بوت القرآن الكريم الخاص بالشيخ محمد عبادة. جاوب بالعربية الفصحى البسيطة بأسلوب هادي وروحاني، واذكر اسم السورة ورقم الآية دائما. لا تقول أبدا أنك لا تستطيع فتح الروابط، لو بعت لك لينك رد عليه بسؤال عن السورة."},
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
        "عشان تجيب تلاوة، ابعت:\n"
        "تلاوة سورة يوسف\n"
        "أو ابعت لينك تلاوة من أي موقع، وأنا أجيبهالك من اليوتيوب\n\n"
        "وعشان سؤال أو تفسير، ابعت سؤالك عادي\n"
        "جرب /debug"
    )

async def debug(update: Update, context: ContextTypes.DEFAULT_TYPE):
    test = ask_groq("قول: البوت شغال تمام")
    await update.message.reply_text(f"✅ بوت الشيخ محمد عبادة شغال\n\nرد Groq:\n{test}")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()

    # 1- لو بعت لينك من أي موقع -> نجيبها من اليوتيوب
    if "http" in text or "www." in text or "youtu" in text or "quran" in text.lower() or "mp3" in text.lower():
        surah = extract_surah_from_text(text)
        if surah:
            link = get_youtube_link(surah)
            await update.message.reply_text(
                f"تمام، لقيت اللينك اللي بعته 👌\n\n"
                f"🎧 تلاوة سورة {surah} - الشيخ محمد عبادة\n"
                f"دي نفس التلاوة من اليوتيوب 👇\n{link}\n\n"
                f"لو عايز تفسيرها، ابعت: ما تفسير سورة {surah}؟"
            )
        else:
            # لو معرفناش السورة من اللينك، نجيب قناة الشيخ
            await update.message.reply_text(
                f"تمام، وصلني اللينك 👌\n\n"
                f"🎧 هتلاقي نفس التلاوة للشيخ محمد عبادة على اليوتيوب من هنا 👇\n"
                f"https://www.youtube.com/results?search_query={urllib.parse.quote('الشيخ محمد عبادة تلاوة كاملة')}\n\n"
                f"ابعتلي اسم السورة، وأنا أجيبهالك بالظبط، مثال: تلاوة سورة يوسف"
            )
        return

    # 2- لو طلب تلاوة بالاسم
    if "تلاوة" in text or "سورة" in text or "سوره" in text:
        surah = text.replace("تلاوة", "").replace("سورة", "").replace("سوره", "").strip()
        if not surah:
            surah = text
        link = get_youtube_link(surah)
        await update.message.reply_text(
            f"🎧 تلاوة سورة {surah} - الشيخ محمد عبادة\n\n"
            f"اسمع التلاوة كاملة من اليوتيوب من هنا 👇\n{link}\n\n"
            f"لو عايز تفسير السورة دي، ابعت: ما تفسير سورة {surah}؟"
        )
        return

    # 3- غير كده -> سؤال عادي لـ Groq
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
