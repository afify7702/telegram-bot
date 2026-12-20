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

def normalize(text):
    text = re.sub(r'[\u064B-\u0652\u0670\u0640]', '', text)
    text = text.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ٱ', 'ا')
    text = text.replace('ة', 'ه').replace('ى', 'ي')
    text = re.sub(r'[^a-zA-Z0-9\u0600-\u06FF ]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()

# الآيات اللي هنسمعها في الصوت -> السورة
VERSES = {
    "لا اله الا انت سبحانك اني كنت من الظالمين": "لا إله إلا أنت سبحانك إني كنت من الظالمين",
    "الله لا اله الا هو الحي القيوم": "آية الكرسي",
    "قل هو الله احد": "قل هو الله أحد",
    "قل اعوذ برب الفلق": "قل أعوذ برب الفلق",
    "قل اعوذ برب الناس": "قل أعوذ برب الناس",
}

def transcribe_audio(url):
    # 1 - حمل الصوت بس، أول 40 ثانية
    try:
        subprocess.run(["yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "5", "--download-sections", "*00:00:00-00:00:40", "-o", "audio.%(ext)s", "--no-warnings", url], capture_output=True, timeout=120)
    except:
        return ""
    # 2 - حوله لنص بـ whisper - بيسمع الفيديو مش بيقرأ العنوان
    try:
        import whisper
        model = whisper.load_model("tiny")
        result = model.transcribe("audio.mp3", language="ar")
        text = result.get("text", "")
        print(f"TRANSCRIBED: {text}")
        try: os.remove("audio.mp3")
        except: pass
        return text
    except Exception as e:
        print(f"WHISPER FAIL: {e}")
        return ""

def get_exact_youtube_link_by_audio(audio_text):
    norm_audio = normalize(audio_text)
    # دور على الآية اللي اتقالت في الصوت
    search_query = ""
    for verse_norm, verse_orig in VERSES.items():
        if normalize(verse_norm) in norm_audio or any(w in norm_audio for w in normalize(verse_norm).split()[:4]):
            search_query = verse_orig
            break
    if not search_query:
        # لو مش آية مشهورة، خد أول 8 كلمات من اللي اتقال
        words = norm_audio.split()[:8]
        search_query = " ".join(words)
    if not search_query:
        return None
    print(f"SEARCH BY AUDIO: {search_query}")
    try:
        r = subprocess.run(["yt-dlp", "--dump-json", "--no-warnings", f"ytsearch3:{search_query} محمد عبادة"], capture_output=True, text=True, timeout=60)
        for line in r.stdout.strip().split('\n'):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                return f"https://youtu.be/{data.get('id')}", data.get('title', '')
            except:
                continue
    except:
        pass
    return None, None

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
    bot.reply_to(message, "ابعت لينك التلاوة من أي موقع، وهسمع الفيديو نفسه وأجيبلك لينكه بالظبط من يوتيوب")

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

@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def handle_link(message):
    text = message.text.strip()
    if 'http' not in text:
        bot.reply_to(message, "ابعت لينك التلاوة")
        return
    bot.reply_to(message, "⏳ بسمع الفيديو نفسه... ثواني")
    audio_text = transcribe_audio(text)
    if not audio_text:
        bot.reply_to(message, "معرفتش أسمع الفيديو ده، اللينك مقفول أو خاص")
        return
    link, yt_title = get_exact_youtube_link_by_audio(audio_text)
    if link:
        bot.reply_to(message, f"🎬 نفس التلاوة بالظبط من يوتيوب:\n{link}\n\nسمعت فيها: {audio_text[:80]}...")
    else:
        bot.reply_to(message, "ملقيتش نفس التلاوة على يوتيوب")

bot.infinity_polling()
