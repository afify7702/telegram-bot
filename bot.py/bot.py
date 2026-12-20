import os
import json
import re
import subprocess
import sys
import telebot

try:
    import yt_dlp
except:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "yt-dlp"])
    import yt_dlp

ADMIN_ID = 6644529780
BOT_TOKEN = os.getenv("BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)
CHANNEL_ID = "mohoobada"

def normalize(text):
    text = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', text)
    text = text.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ٱ', 'ا')
    text = text.replace('ة', 'ه').replace('ى', 'ي')
    text = re.sub(r'[^a-zA-Z0-9\u0600-\u06FF ]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

def is_obada(text):
    # هل ده للشيخ محمد عبادة ولا شيخ تاني؟
    t = normalize(text.lower())
    if "عباده" in t or "obada" in t or "عبادة" in text or "Obada" in text or "mohoobada" in t:
        return True
    return False

def transcribe_mp3(mp3_path):
    try:
        import whisper
        model = whisper.load_model("tiny")
        result = model.transcribe(mp3_path, language="ar")
        text = result.get("text", "")
        print(f"TRANSCRIBED: {text}")
        return text
    except Exception as e:
        print(f"WHISPER FAIL: {e}")
        return ""

def get_youtube_by_audio(audio_text):
    if not audio_text:
        return None
    norm = normalize(audio_text)
    words = norm.split()[:8]
    query = " ".join(words) + " محمد عبادة"
    print(f"SEARCH BY AUDIO: {query}")
    # ندور بس في قناة الشيخ محمد عبادة
    try:
        r = subprocess.run(["yt-dlp", "--dump-json", "--no-warnings", f"ytsearch5:{query}"], capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split('\n'):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                channel = str(data.get('channel', '') + ' ' + data.get('uploader', '') + ' ' + data.get('channel_id', ''))
                title = data.get('title', '')
                # لازم يكون من قناة الشيخ محمد عبادة فقط
                if "obada" in channel.lower() or "عبادة" in channel or "mohoobada" in channel.lower() or is_obada(title) or is_obada(channel):
                    return f"https://youtu.be/{data.get('id')}"
                else:
                    print(f"SKIP NOT OBADA: {title} | {channel}")
                    continue
            except:
                continue
    except:
        pass
    return None

def process_and_reply(chat_id, audio_text):
    if not audio_text:
        bot.send_message(chat_id, "معرفتش أسمع الفيديو ده")
        return
    link = get_youtube_by_audio(audio_text)
    if link:
        bot.send_message(chat_id, f"🎬 نفس التلاوة بالظبط من يوتيوب - الشيخ محمد عبادة:\n{link}\n\nسمعت فيها: {audio_text[:80]}...")
    else:
        bot.send_message(chat_id, "ملقيتش نفس التلاوة للشيخ محمد عبادة على يوتيوب")

@bot.message_handler(commands=['start'])
def start(message):
    user_id = message.from_user.id
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
    except:
        users = []
    if user_id not in users:
        users.append(user_id)
        with open('users.json', 'w') as f:
            json.dump(users, f)
    bot.reply_to(message, "بوت الشيخ محمد عبادة فقط 🕋\n\nابعتلي فيديو أو لينك من أي موقع - فيسبوك، واتس، تليجرام، تيك توك - وهجيبلك لينكه بالظبط من يوتيوب")

@bot.message_handler(commands=['stats'])
def stats(message):
    if message.from_user.id != ADMIN_ID:
        bot.reply_to(message, "مش مسموح ليك")
        return
    try:
        with open('users.json', 'r') as f:
            users = json.load(f)
        count = len(users)
    except:
        count = 0
    bot.reply_to(message, f"📊 عدد المستخدمين: {count} مستخدم")

@bot.message_handler(content_types=['video', 'document', 'audio', 'voice'])
def handle_file(message):
    bot.reply_to(message, "⏳ وصلني الفيديو، بسمعه... ثواني")
    try:
        if message.video:
            file_info = bot.get_file(message.video.file_id)
        elif message.document:
            file_info = bot.get_file(message.document.file_id)
        elif message.audio:
            file_info = bot.get_file(message.audio.file_id)
        else:
            file_info = bot.get_file(message.voice.file_id)
        data = bot.download_file(file_info.file_path)
        with open("input_video.mp4", "wb") as f:
            f.write(data)
        subprocess.run(["ffmpeg", "-y", "-i", "input_video.mp4", "-t", "40", "audio.mp3"], capture_output=True, timeout=60)
        audio_text = transcribe_mp3("audio.mp3")
        for fp in ["input_video.mp4", "audio.mp3"]:
            try: os.remove(fp)
            except: pass
        process_and_reply(message.chat.id, audio_text)
    except Exception as e:
        print(f"FILE FAIL: {e}")
        bot.reply_to(message, "حصل مشكلة وانا بسمع الفيديو")

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle_link(message):
    text = message.text.strip()
    if 'http' not in text:
        bot.reply_to(message, "ابعت لينك أو فيديو للشيخ محمد عبادة فقط")
        return
    bot.reply_to(message, "⏳ بحمل اللينك وبسمع الفيديو نفسه...")
    try:
        # 1 - اتأكد الأول إن اللينك ده للشيخ محمد عبادة مش شيخ تاني
        r_info = subprocess.run(["yt-dlp", "--dump-json", "--no-warnings", text], capture_output=True, text=True, timeout=40)
        if r_info.stdout.strip():
            try:
                info = json.loads(r_info.stdout.strip().split('\n')[0])
                title = info.get('title', '') + ' ' + info.get('uploader', '') + ' ' + info.get('description', '')[:500]
                print(f"INFO: {title[:200]}")
                # لو العنوان واضح إنه شيخ تاني، ارفض على طول
                if any(name in normalize(title) for name in ["المنشاوي", "الحصري", "عبد الباسط", "السديس", "الشريم", "العفاسي", "ماهر المعيقلي", "سعد الغامدي", "ياسر الدوسري"]):
                    bot.reply_to(message, "⚠️ البوت للشيخ محمد عبادة فقط\nالفيديو ده لشيخ تاني")
                    return
                # لو مكتوب عليه اسم الشيخ محمد عبادة، تمام. لو مش مكتوب، هنكمل ونسمع الصوت
                if is_obada(title):
                    print("CONFIRMED OBADA BY TITLE")
            except:
                pass

        for fp in ["audio.mp3"]:
            try: os.remove(fp)
            except: pass
        r = subprocess.run(["yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "5", "--download-sections", "*00:00:00-00:00:40", "-o", "audio.%(ext)s", "--no-warnings", text], capture_output=True, text=True, timeout=120)
        if not os.path.exists("audio.mp3"):
            bot.reply_to(message, "⚠️ اللينك ده مقفول أو خاص\n\nابعتلي الفيديو نفسه هنا بدل اللينك، وهجيبلك لينكه من يوتيوب")
            return
        audio_text = transcribe_mp3("audio.mp3")
        try: os.remove("audio.mp3")
        except: pass
        process_and_reply(message.chat.id, audio_text)
    except Exception as e:
        print(f"LINK FAIL: {e}")
        bot.reply_to(message, "اللينك ده مقفول أو خاص، ابعتلي الفيديو نفسه هنا")

bot.infinity_polling()
