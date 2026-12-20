import os
import re
import telebot
import yt_dlp

bot = telebot.TeleBot(os.environ["TELEGRAM_BOT_TOKEN"])

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "أهلاً بيك ❤️\nابعت لينك أي تلاوة قصيرة من أي مكان، حتى من التليجرام، وانا ابعتلك لينكها كاملة على يوتيوب بصوت الشيخ محمد عبادة")

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text.strip()

    if "http" not in text:
        bot.reply_to(message, "ابعت لينك التلاوة 🙏\nمثال: ابعت لينك + اسم السورة")
        return

    # نطلع اللينك، واي كلام تاني معاه هنعتبره اسم التلاوة
    link = re.search(r'https?://\S+', text).group(0)
    extra_text = text.replace(link, '').strip()

    bot.reply_to(message, "⏳ بدور على التلاوة كاملة على يوتيوب...")

    try:
        title = extra_text  # لو بعت اسم مع اللينك، هنستخدمه

        # لو مفيش اسم، نحاول نجيب الاسم من اللينك نفسه
        if not title and "t.me" not in link:
            with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
                info = ydl.extract_info(link, download=False)
                title = info.get('title', '')

        if not title:
            bot.reply_to(message, "اللينك ده من التليجرام ومفيهوش اسم التلاوة 🙏\nابعت اللينك ومعاه اسم السورة، زي كده:\nhttps://t.me/.... سورة الكهف")
            return

        clean_title = title.replace("محمد عبادة", "").replace("الشيخ", "").strip()

        # ندور على يوتيوب بصوت الشيخ محمد عبادة بس
        search_query = f"ytsearch5:الشيخ محمد عبادة {clean_title} كاملة"
        with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
            result = ydl.extract_info(search_query, download=False)
            video = None
            for v in result['entries']:
                channel = (v.get('channel') or '') + (v.get('uploader') or '')
                if "عبادة" in channel or "mohoobada" in channel.lower():
                    video = v
                    break
            if not video:
                video = result['entries'][0]
            full_link = f"https://www.youtube.com/watch?v={video.get('id')}"
            full_title = video.get('title')

        bot.reply_to(message, f"🕋 {full_title}\n\nالتلاوة كاملة بصوت الشيخ محمد عبادة:\n{full_link}")

    except Exception as e:
        bot.reply_to(message, f"معرفتش ألاقيها، جرب تبعت اللينك + اسم السورة\n{e}")

bot.infinity_polling()
