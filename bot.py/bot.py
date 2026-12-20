import os
import yt_dlp

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text.strip()
    if "youtube.com" not in text and "youtu.be" not in text:
        bot.reply_to(message, "ابعت لينك فيديو من يوتيوب، وانا اجيبلك التلاوة نفسها ❤️")
        return

    bot.reply_to(message, "⏳ بحمل التلاوة كاملة... استنى شوية")
    try:
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': 'تلاوة.%(ext)s',
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
            }],
            'quiet': True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(text, download=True)
            title = info.get('title', 'تلاوة الشيخ محمد عبادة')

        audio_file = 'تلاوة.mp3'
        with open(audio_file, 'rb') as f:
            bot.send_audio(message.chat.id, f, title=title, caption=f"🕋 {title}")

        os.remove(audio_file)
    except Exception as e:
        bot.reply_to(message, f"حصل مشكلة في التحميل، جرب لينك تاني\n{e}")
