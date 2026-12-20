import os
import telebot
import yt_dlp

bot = telebot.TeleBot(os.environ["TELEGRAM_BOT_TOKEN"])

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "أهلاً بيك ❤️\nابعت لينك تلاوة من يوتيوب، وانا اجيبلك لينك التلاوة كاملة")

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text.strip()

    if "youtube.com" not in text and "youtu.be" not in text:
        bot.reply_to(message, "ابعت لينك فيديو من يوتيوب بس 🙏")
        return

    bot.reply_to(message, "⏳ بجيبلك التلاوة كاملة...")

    try:
        ydl_opts = {'quiet': True, 'skip_download': True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(text, download=False)

        title = info.get('title', 'تلاوة الشيخ محمد عبادة')
        video_id = info.get('id')
        full_link = f"https://www.youtube.com/watch?v={video_id}"

        bot.reply_to(message, f"🕋 {title}\n\nالتلاوة كاملة هنا:\n{full_link}")

    except Exception as e:
        bot.reply_to(message, f"اللينك مش شغال، جرب لينك تاني\n{e}")

bot.infinity_polling()
