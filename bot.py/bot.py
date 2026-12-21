import os
import requests
from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
import yt_dlp

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Send me a link, I will find it on YouTube")

def get_title(url):
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        soup = BeautifulSoup(r.text, "html.parser")
        t = soup.title.string if soup.title else ""
        return t.strip()
    except:
        return ""

def search_youtube(query):
    opts = {"quiet": True, "skip_download": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query}", download=False)
        if info and info.get("entries"):
            return info["entries"][0].get("webpage_url")
    return None

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()
    if "http" not in url:
        await update.message.reply_text("Send a link please")
        return
    await update.message.reply_text("Searching on YouTube...")
    title = get_title(url)
    if not title:
        title = url.split("/")[-1].replace("-", " ").replace("_", " ")
    query = f"Mohamed Abada {title}"
    link = search_youtube(query)
    if link:
        await update.message.reply_text(f"Found it:\n{title}\n{link}")
    else:
        await update.message.reply_text("Not found on YouTube")

app = Application.builder().token(TOKEN).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
print("Bot is running...")
app.run_polling()
