import os
import re
import telebot
import yt_dlp

bot = telebot.TeleBot(os.environ["TELEGRAM_BOT_TOKEN"])

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "أهلاً بيك ❤️\nابعت لينك أي تلاوة قصيرة، وانا ابعتلك لينكها كاملة على يوتيوب بصوت الشيخ محمد عبادة")

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text.strip()
    if "http" not in text:
        bot.reply_to(message, "ابعت لينك التلاوة 🙏")
        return

    link = re.search(r'https?://\S+', text).group(0)
    extra = text.replace(link, '').strip()

    # لو باعت لينك تليجرام، الاسم هو اللي كتبه
    # لو باعت لينك يوتيوب، هنجيب الاسم منه
    title = extra
    if not title and "t.me" not in link:
        try:
            with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
                info = ydl.extract_info(link, download=False)
                title = info.get('title', '')
        except:
            title = ""

    if not title:
        bot.reply_to(message, "ابعت اللينك + اسم السورة، زي:\nhttps://t.me/... سورة القصص")
        return

    bot.reply_to(message, f"⏳ بدور على {title} كاملة بصوت الشيخ محمد عبادة...")

    clean = title.replace("محمد عبادة", "").replace("الشيخ", "").replace("سورة", "").strip()

    # هنجرب كذا طريقة بحث لحد ما نلاقيها
    queries = [
        f"ytsearch10:الشيخ محمد عبادة {clean}",
        f"ytsearch10:محمد عبادة {clean} كاملة",
        f"ytsearch10:{clean} محمد عبادة",
        f"ytsearch10:الشيخ محمد عبادة سورة {clean}",
    ]

    try:
        found = None
        for q in queries:
            with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True}) as ydl:
                result = ydl.extract_info(q, download=False)
                if result and result.get('entries'):
                    # دور على فيديو من قناته الأول
                    for v in result['entries']:
                        ch = (v.get('channel') or '') + (v.get('uploader') or '')
                        if "عبادة" in ch or "mohoobada" in ch.lower():
                            found = v
                            break
                    if not found:
                        found = result['entries'][0]
                    break

        if not found:
            bot.reply_to(message, "معرفتش الاقيها، جرب اسم تاني للسورة")
            return

        full_link = f"https://www.youtube.com/watch?v={found.get('id')}"
        full_title = found.get('title')
        bot.reply_to(message, f"🕋 {full_title}\n\nالتلاوة كاملة بصوت الشيخ محمد عبادة:\n{full_link}")

    except Exception as e:
        bot.reply_to(message, f"حصل مشكلة، جرب تاني\n{e}")

bot.infinity_polling()
