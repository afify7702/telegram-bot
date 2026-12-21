import os
import re
import asyncio
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
import yt_dlp

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN" "9205830744:AAFCY-awkKFsU4qEGW_foFGW2cx2Mb2b1c8"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    await update.message.reply_text(
        "ابعتلي لينك أي تلاوة للشيخ محمد عبادة، وأنا أجيبلك لينكها من اليوتيوب 🎧"
    )


def get_title(url: str) -> str:
    try:
        r = requests.get(
            url,
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Bot/1.0)"},
        )
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        raw_title = soup.title.get_text(strip=True) if soup.title else ""
        cleaned = re.sub(
            r"[-|].*(mp3|quran|قرآن|استماع|تحميل).*", "", raw_title, flags=re.I
        ).strip()
        return cleaned
    except Exception:
        return ""


def search_youtube(query: str) -> str | None:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
            entries = (info or {}).get("entries") or []
            if entries and isinstance(entries[0], dict):
                return entries[0].get("webpage_url") or entries[0].get("url")
    except Exception:
        return None
    return None


def is_valid_url(text: str) -> bool:
    try:
        parsed = urlparse(text)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    url = update.message.text.strip()
    if not is_valid_url(url):
        await update.message.reply_text("ابعت لينك صحيح (يبدأ بـ http أو https)، مش اسم")
        return

    await update.message.reply_text("بدور عليها على يوتيوب... ⏳")

    title = await asyncio.to_thread(get_title, url)
    if not title:
        slug = urlparse(url).path.rstrip("/").split("/")[-1]
        title = re.sub(r"[-_]+", " ", slug).strip() or "تلاوة"

    query = f"محمد عبادة {title}"
    link = await asyncio.to_thread(search_youtube, query)

    if link:
        await update.message.reply_text(f"لقيتها 🎧\n{title}\n{link}")
    else:
        await update.message.reply_text("ملقيتهاش على يوتيوب، جرب لينك تاني")


def main():
    if not TOKEN or TOKEN == "حط_التوكن_بتاعك_هنا":
        raise ValueError("يرجى ضبط TELEGRAM_BOT_TOKEN أو وضع توكن البوت الصحيح.")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    print("البوت شغال...")
    app.run_polling()


if name == "main":
    main()
