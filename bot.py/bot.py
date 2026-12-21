import os, uuid, yt_dlp, requests, re, base64, subprocess, sqlite3, shutil
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

TOKEN = os.getenv("TELEGRAM_TOKEN")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

con = sqlite3.connect("bot.db", check_same_thread=False)
cur = con.cursor()
cur.execute("CREATE TABLE IF NOT EXISTS quran (surah TEXT, text TEXT)")
cur.execute("CREATE TABLE IF NOT EXISTS recitations (surah TEXT PRIMARY KEY, link TEXT)")
con.commit()

if cur.execute("SELECT COUNT(*) FROM quran").fetchone()[0] == 0:
    print("بخزن القرآن...")
    try:
        r = requests.get("https://api.alquran.cloud/v1/quran/quran-uthmani", timeout=60).json()
        for s in r['data']['surahs']:
            for a in s['ayahs']:
                cur.execute("INSERT INTO quran VALUES (?,?)", (s['name'], a['text']))
        con.commit()
    except Exception as e:
        print(f"مشكلة القرآن: {e}")

QURAN_LIST = cur.execute("SELECT surah, text FROM quran").fetchall()

def clean_ar(t):
    t = re.sub(r'[ًٌٍَُِّْٰـ]', '', t)
    t = re.sub(r'[أإآ]', 'ا', t)
    t = re.sub(r'ة', 'ه', t)
    return t.strip()

def find_surah(text):
    ct = clean_ar(text)
    words = ct.split()[:4]
    if len(words) < 3:
        return ""
    for surah, qtext in QURAN_LIST:
        cq = clean_ar(qtext)
        if words[0] in cq and words[1] in cq:
            return surah
    return ""

def get_recitation_link(surah):
    row = cur.execute("SELECT link FROM recitations WHERE surah=?", (surah,)).fetchone()
    if row:
        return row[0]
    opts = {'quiet': True, 'extract_flat': True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch1:سورة {surah} site:youtube.com/@mohoobada", download=False)
        if info and info.get('entries'):
            link = "https://www.youtube.com/watch?v=" + info['entries'][0]['id']
            cur.execute("INSERT OR REPLACE INTO recitations VALUES (?,?)", (surah, link))
            con.commit()
            return link
    return "مش لقيت التلاوة في قناة تلاوات الشيخ محمد عبادة"

def download_15s(url):
    for f in os.listdir("."):
        if f.startswith("audio_"):
            try:
                os.remove(f)
            except:
                pass
    name = f"audio_{uuid.uuid4().hex[:8]}"
    opts = {'format': 'bestaudio[filesize<5M]/bestaudio/best', 'outtmpl': f'{name}.%(ext)s',
    'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3'}],
    'quiet': True, 'overwrites': True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    full = f"{name}.mp3"
    # لو ffmpeg مش موجود، رجع الملف كامل على طول
    if not shutil.which("ffmpeg"):
        print("ffmpeg مش موجود، هستخدم الملف كامل")
        return full
    short = f"{name}_s.mp3"
    subprocess.run(["ffmpeg", "-y", "-i", full, "-t", "15", short], capture_output=True)
    if os.path.exists(short) and os.path.getsize(short) > 1000:
        try:
            os.remove(full)
        except:
            pass
        return short
    return full

def gemini_transcribe(path):
    try:
        size = os.path.getsize(path)
        print(f"حجم الملف: {size}")
        if size < 1000:
            return "الملف فاضي - yt-dlp معرفش ينزل اللينك"
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_KEY}"
        data = {"contents": [{"parts": [{"text": "فرغ التلاوة بالعربي فقط"}, {"inline_data": {"mime_type": "audio/mp3", "data": b64}}]}]}
        r = requests.post(url, json=data, timeout=60).json()
        print(f"رد Gemini: {r}")
        try:
            result = r['candidates'][0]['content']['parts'][0]['text']
            return result
        except:
            return f"خطأ Gemini: {r}"
    except Exception as e:
        return f"خطأ في التفريغ: {e}"

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    await msg.reply_text("سمعته... ⏳")
    try:
        if msg.text and "http" in msg.text:
            path = download_15s(msg.text)
        elif msg.voice or msg.video or msg.audio:
            f = await (msg.voice or msg.video or msg.audio).get_file()
            path = f"audio_{uuid.uuid4().hex[:8]}.mp3"
            await f.download_to_drive(path)
        else:
            return
        text = gemini_transcribe(path)
        if not text or text.startswith("الملف فاضي") or text.startswith("خطأ"):
            await msg.reply_text(f"مشكلة في السمع:\n{text}")
            return
        surah = find_surah(text)
        if not surah:
            await msg.reply_text(f"سمعت: {text}\nبس معرفتش أحدد السورة")
            return
        link = get_recitation_link(surah)
        await msg.reply_text(f"🎧 سمعت:\n{text}\n\n📖 السورة:\nسورة {surah}\n\n🎙️ لينك التلاوة نفسها:\n{link}")
        try:
            os.remove(path)
        except:
            pass
    except Exception as e:
        await msg.reply_text(f"حصل مشكلة: {e}")

if __name__ == "__main__":
    app = Application.builder().token(TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT | filters.VOICE | filters.VIDEO | filters.AUDIO, handle))
    print("Bot is running...")
    app.run_polling()
