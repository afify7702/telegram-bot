import os
import requests
import logging
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

# ================= المفاتيح =================
GROQ_API_KEY = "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"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-20b"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ================= دالة Groq =================
def ask_groq(prompt):
    try:
        headers = {
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json"
        }
        data = {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": "أنت مساعد بوت القرآن الكريم الخاص بالشيخ محمد عبادة. جاوب بالعربية الفصحى البسيطة بأسلوب هادي وروحاني زي أسلوب الشيخ محمد عبادة، واذكر اسم السورة ورقم الآية دائما عند الاستشهاد. ركز على التلاوة والتدبر والتفسير المعتمد. لا تفتي من عندك."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.7,
            "max_tokens": 1000
        }
        r = requests.post(GROQ_URL, headers=headers, json=data, timeout=30)
        print("GROQ STATUS:", r.status_code)
        print("GROQ RESP:", r.text[:500])
        if r.status_code != 200:
            return f"خطأ من Groq: {r.status_code} - {r.text[:300]}"
        return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        print("GROQ ERROR:", e)
        return f"حصل خطأ: {e}"

# ================= أوامر البوت =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بيك في بوت الشيخ محمد عبادة 🌙\n\n"
        "بوت القرآن الكريم - للتلاوة والتدبر والتفسير\n\n"
        "ابعت أي سؤال عن القرآن، أو جرب:\n"
        "/debug - للتأكد إن البوت شغال\n"
        "مثال: ما هي أول سورة نزلت؟"
    )

async def debug(update: Update, context: ContextTypes.DEFAULT_TYPE):
    test = ask_groq("قول: البوت شغال تمام")
    await update.message.reply_text(
        f"✅ بوت الشيخ محمد عبادة شغال\n\n"
        f"Groq Key: {'موجود' if GROQ_API_KEY else 'مش موجود'}\n"
        f"Telegram Token: {'موجود' if TELEGRAM_TOKEN else 'مش موجود'}\n"
        f"Model: {MODEL}\n\n"
        f"رد Groq التجريبي:\n{test}"
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = update.message.text
    await update.message.reply_text("لحظة واحدة... بجهز إجابتك ⏳")
    answer = ask_groq(user_text)
    await update.message.reply_text(answer)

# ================= تشغيل =================
def main():
    if not TELEGRAM_TOKEN:
        print("❌ TELEGRAM_TOKEN مش موجود في Environment Variables")
        return
    print("✅ البوت بيشتغل...")
    print("GROQ KEY موجود:", bool(GROQ_API_KEY))
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("debug", debug))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()

if __name__ == "__main__":
    main()
