import os
import import os
import asyncio
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
import yt_dlp

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("9205830744:AAFCY-awkKFsU4qEGW_foFGW2cx2Mb2b1c8")
MAX_FILE_SIZE = 49 * 1024 * 1024
DOWNLOAD_TIMEOUT = 300

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message:
        await update.message.reply_text(
            "أهلاً! ابعت لينك تلاوة للشيخ وسأبحث عنها يوتيوب.")


def get_title(url: str) -> str:
    """Fetch a page title with basic URL and timeout checks."""
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""

    try:
        response = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        if soup.title:
            return soup.title.get_text(" ", strip=True) or ""
    except requests.RequestException:
        logger.exception("Could not fetch page title")
    except Exception:
        logger.exception("Unexpected error while parsing page title")

    return ""


def download_youtube(query: str, output_dir: str) -> str | None:
    """Download one search result into a unique request directory."""
    options = {
        "format": "best[ext=mp4][height<=720]/best[height<=720]",
        "outtmpl": os.path.join(output_dir, "video.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "max_filesize": MAX_FILE_SIZE,
        "socket_timeout": 30,
        "retries": 2,
        "fragment_retries": 2,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query}", download=True)

        if not info or not info.get("entries"):
            return None

        entry = info["entries"][0]
        if not entry:
            return None

        downloaded_path = ydl.prepare_filename(entry)

        # Some post-processing steps can change the extension.
        if os.path.isfile(downloaded_path):
            return downloaded_path

        base = Path(downloaded_path).stem
        for candidate in Path(output_dir).glob(f"{base}.*"):
            if candidate.is_file():
                return str(candidate)

    return None


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message or not message.text:
        return

    url = message.text.strip()
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        await message.reply_text("من فضلك ابعت رابط صحيح يبدأ بـ http أو https.")
        return

    status = await message.reply_text("جاري فحص الرابط والبحث عن الفيديو...")

    # Each request has its own directory to avoid file collisions.
    request_dir = tempfile.mkdtemp(prefix=f"bot_{uuid.uuid4().hex}_")

    try:
        # requests and yt-dlp are blocking, so run them off the event loop.
        title = await asyncio.to_thread(get_title, url)

        if not title:
            title = parsed.path.rstrip("/").split("/")[-1]
            title = title.replace("-", " ").replace("_", " ").strip()

        if not title:
            title = "video"

        query = f" Mohamed Abada {title}"

        await status.edit_text("تم تحديد عنوان البحث. جاري تنزيل الفيديو...")

        video_path = await asyncio.wait_for(
            asyncio.to_thread(download_youtube, query, request_dir),
            timeout=DOWNLOAD_TIMEOUT,
        )

        if not video_path or not os.path.isfile(video_path):
            await status.edit_text("لم يتم العثور على فيديو مناسب.")
            return

        file_size = os.path.getsize(video_path)
        if file_size > MAX_FILE_SIZE:
            await status.edit_text("حجم الفيديو أكبر من الحد المسموح لإرساله.")
            return

        await status.edit_text("جاري رفع الفيديو إلى تيليجرام...")

        with open(video_path, "rb") as video:
            await message.reply_video(
                video=video,
                caption=title[:1024],
                supports_streaming=True,
                read_timeout=300,
                write_timeout=300,
                connect_timeout=60,
            )

        await status.delete()

    except asyncio.TimeoutError:
        await status.edit_text("انتهت مهلة البحث أو التحميل. حاول مرة أخرى.")
    except yt_dlp.utils.DownloadError:
        logger.exception("yt-dlp download error")
        await status.edit_text("تعذر تنزيل الفيديو من يوتيوب.")
    except Exception:
        logger.exception("Unexpected error while handling request")
        try:
            await status.edit_text("حدث خطأ أثناء معالجة طلبك. حاول مرة أخرى.")
        except Exception:
            pass
    finally:
        # Remove only this request's files, never another user's downloads.
        try:
            for path in Path(request_dir).iterdir():
                if path.is_file():
                    path.unlink(missing_ok=True)
            Path(request_dir).rmdir()
        except Exception:
            logger.exception("Could not clean request temporary directory")


def main():
    if not TOKEN:
        raise ValueError(
            "Set the TELEGRAM_BOT_TOKEN environment variable before starting."
        )

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle)
    )

    logger.info("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()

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
