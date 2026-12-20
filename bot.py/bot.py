import os
import telebot
import yt_dlp

bot = telebot.TeleBot(os.environ["TELEGRAM_BOT_TOKEN"])

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "أهلاً بيك ❤️\nابعت لينك أي تلاوة قصيرة، وانا اجيبلك لينكها كاملة بصوت الشيخ محمد عبادة من يوتيوب")

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text.strip()

    if "http" not in text:
        bot.reply_to(message, "ابعت لينك التلاوة 🙏")
        return

    bot.reply_to(message, "⏳ بدور على التلاوة كاملة بصوت الشيخ محمد عبادة...")

    try:
        # 1. نجيب اسم التلاوة من اللينك اللي بعته
        with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
            info = ydl.extract_info(text, download=False)
            title = info.get('title', '')

        if not title:
            title = text

        # نشيل كلمة محمد عبادة من الاسم عشان منكررهاش في البحث
        clean_title = title.replace("محمد عبادة", "").replace("الشيخ", "").strip()

        # 2. ندور على يوتيوب بصوت الشيخ محمد عبادة بس
        search_query = f"ytsearch5:الشيخ محمد عبادة {clean_title} كاملة"
        with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
            result = ydl.extract_info(search_query, download=False)

            video = None
            for v in result['entries']:
                channel = (v.get('channel') or '') + (v.get('uploader') or '')
                if "عبادة" in channel or "mohoobada" in channel.lower() or "Abada" in channel:
                    video = v
                    break
            if not video:
                video = result['entries'][0]

            full_title = video.get('title')
            video_id = video.get('id')
            full_link = f"https://www.youtube.com/watch?v={video_id}"

        bot.reply_to(message, f"🕋 {full_title}\n\nالتلاوة كاملة بصوت الشيخ محمد عبادة:\n{full_link}")

    except Exception as e:
        bot.reply_to(message, f"معرفتش ألاقيها كاملة، جرب لينك تاني\n{e}")

bot.infinity_polling()
