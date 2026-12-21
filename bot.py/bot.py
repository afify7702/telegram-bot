import os
import glob
import requests

from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes
)

import yt_dlp

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Welcome! Send me a link and I will search for its video on YouTube."
    )


def get_title(url):
    try:
        response = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0"}
        )

        soup = BeautifulSoup(response.text, "html.parser")

        title = soup.title.string if soup.title else ""

        return title.strip() if title else ""

    except Exception:
        return ""


def download_youtube(query):
    opts = {
        "format": "best[ext=mp4][height<=720]/best[height<=720]",
        "outtmpl": "video.%(ext)s",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "max_filesize": 49 * 1024 * 1024
    }

    with yt_dlp.YoutubeDL(opts) as ydl:

        info = ydl.extract_info(
            f"ytsearch1:{query}",
            download=True
        )

        if info and info.get("entries"):
            video_info = info["entries"][0]

            if video_info:
                return ydl.prepare_filename(video_info)

    return None


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):

    url = update.message.text.strip()

    if not url.startswith(("http://", "https://")):
        await update.message.reply_text("Please send a valid link.")
        return

    msg = await update.message.reply_text(
        "Searching for the video..."
    )

    try:
        title = get_title(url)

        if not title:
            title = url.split("/")[-1].replace("-", " ").replace("_", " ")

        query = f"Mohamed Abada {title}"

        await msg.edit_text(
            "Found your request. Downloading video..."
        )

        video_path = download_youtube(query)

        if not video_path or not os.path.exists(video_path):
            await msg.edit_text("Video not found.")
            return

        file_size = os.path.getsize(video_path)

        if file_size > 49 * 1024 * 1024:
            os.remove(video_path)
            await msg.edit_text(
                "Video is too large to send through this bot."
            )
            return

        await msg.edit_text(
            "Uploading video to Telegram..."
        )

        with open(video_path, "rb") as video:
            await update.message.reply_video(
                video=video,
                caption=title[:1024],
                supports_streaming=True,
                read_timeout=300,
                write_timeout=300,
                connect_timeout=60
            )

        os.remove(video_path)

        await msg.delete()

    except Exception as e:

        for file in glob.glob("video.*"):
            try:
                os.remove(file)
            except Exception:
                pass

        await msg.edit_text(
            f"An error occurred:\n{str(e)[:1000]}"
        )


def main():

    if not TOKEN:
        raise ValueError(
            "Please set TELEGRAM_BOT_TOKEN environment variable."
        )

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle
        )
    )

    print("Bot is running...")

    app.run_polling()


if __name__ == "__main__":
    main()
