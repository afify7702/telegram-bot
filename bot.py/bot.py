import os, re, json, base64, shutil, asyncio, tempfile, subprocess, urllib.request, zipfile, glob
import yt_dlp
import librosa
import numpy as np
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
QUERY_SECONDS = 30
MATCH_MIN_SCORE = 0.92
SR, CHUNK, STEP = 22050, 22050 * 10, 22050 * 5
BASE = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = "/data/users.json" if os.path.isdir("/data") else "users.json"
CACHE_FILE = "/data/cache.json" if os.path.isdir("/data") else "cache.json"

try:
    with open(USERS_FILE, encoding="utf-8") as f: USERS = set(json.load(f))
except Exception: USERS = set()
try:
    with open(CACHE_FILE, encoding="utf-8") as f: CACHE = json.load(f)
except Exception: CACHE = {}

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def clean_ar(t):
    t = re.sub(r"[ًٌٍَُِّْٰـ]", "", t or "")
    return re.sub(r"[أإآ]", "ا", t).replace("ة", "ه").replace("ى", "ي")

def surah_of(text):
    ct, found = clean_ar(text), ""
    for name in SURAHS:
        if clean_ar(name) in ct and len(name) > len(found): found = name
    return found

def tier_of(title):
    t = clean_ar(title)
    if "القران كامل" in t or "المصحف" in t or "ختمه" in t: return 2
    if "جزء" in t: return 1
    return 0

def detect_surah(src):
    if not GEMINI_KEY or not src:
        print("Verse check skipped: no GEMINI_API_KEY", flush=True); return ""
    try:
        clip = os.path.join(os.path.dirname(src), "verse.mp3")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", src, "-t", "20", "-ac", "1",
                        "-ar", "16000", "-b:a", "32k", clip], check=True, timeout=40)
        with open(clip, "rb") as f: b64 = base64.b64encode(f.read()).decode()
        body = json.dumps({"contents": [{"parts": [
            {"text": "اسمع التلاوة وحدد اسم السورة فقط، كلمة أو كلمتين، من غير أي شرح. لو مش متأكد اكتب: مش عارف"},
            {"inline_data": {"mime_type": "audio/mp3", "data": b64}}]}]}).encode()
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
            % (GEMINI_MODEL, GEMINI_KEY), data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        surah = surah_of(text)
        print("Verse check:", text.strip(), "->", surah, flush=True)
        return surah
    except Exception as e:
        print("Verse check failed:", e, flush=True); return ""

def remember(update):
    if update.effective_user and update.effective_user.id not in USERS:
        USERS.add(update.effective_user.id)
        try:
            with open(USERS_FILE, "w", encoding="utf-8") as f: json.dump(sorted(USERS), f)
        except Exception as e: print("Users save failed:", e, flush=True)

def cache_put(key, result):
    if not key or not result: return
    CACHE[key] = list(result)
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f: json.dump(CACHE, f, ensure_ascii=False)
    except Exception as e: print("Cache save failed:", e, flush=True)

def norm_fps(fps):
    a = np.array(fps, dtype=np.float32)[:, 1:]
    return a / (np.linalg.norm(a, axis=1, keepdims=True) + 1e-9)

def load_db():
    roots = [os.getcwd(), BASE, os.path.dirname(BASE)]
    for root in roots:
        p = os.path.join(root, "fingerprints.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f: return json.load(f)
    for root in roots:
        for p in sorted(glob.glob(os.path.join(root, "fingerprints*.zip"))):
            with zipfile.ZipFile(p) as z:
                names = [n for n in z.namelist() if n.endswith(".json")]
                if names:
                    print("Loading fingerprints from", p, names[0], flush=True)
                    return json.loads(z.read(names[0]).decode("utf-8"))
    return []

DB = []
for item in load_db():
    try:
        DB.append({"title": item.get("title", ""), "link": item.get("youtube_link", ""),
                   "norm": norm_fps(item["fingerprints"])})
    except Exception as e:
        print("Skipped db item:", item.get("title", "")[:50], e, flush=True)
print("Fingerprints loaded: %d recitations" % len(DB), flush=True)

def query_fingerprints(path):
    proc = subprocess.run([FFMPEG, "-v", "quiet", "-i", path, "-t", str(QUERY_SECONDS),
                           "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
                          stdout=subprocess.PIPE)
    y = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    fps, start = [], 0
    while start + CHUNK <= len(y):
        mfcc = librosa.feature.mfcc(y=y[start:start + CHUNK], sr=SR)
        fps.append(np.mean(mfcc, axis=1).tolist())
        start += STEP
    if not fps and len(y) > SR:
        mfcc = librosa.feature.mfcc(y=y, sr=SR)
        fps.append(np.mean(mfcc, axis=1).tolist())
    return fps

def match_audio(path):
    fps = query_fingerprints(path)
    if not fps or not DB: return None
    q = norm_fps(fps)
    cands = []
    for item in DB:
        old = item["norm"]
        if len(old) < len(q): continue
        sims = q @ old.T
        total = np.zeros(len(old) - len(q) + 1, dtype=np.float32)
        for i in range(len(q)):
            total += sims[i, i:i + len(total)]
        cands.append((float(total.max()) / len(q), item))
    cands.sort(key=lambda x: -x[0])
    for score, item in cands[:5]:
        print("Candidate score=%.4f tier=%d title=%s" % (score, tier_of(item["title"]), item["title"][:60]), flush=True)
    ok = [(s, it) for s, it in cands if s >= MATCH_MIN_SCORE]
    if not ok: return None
    ok.sort(key=lambda x: (tier_of(x[1]["title"]), -x[0]))
    best = ok[0][1]
    return best["title"], best["link"]

def cookies_path():
    for p in ("cookies.txt", os.path.join(BASE, "cookies.txt")):
        if os.path.exists(p): return p
    raw = os.getenv("YT_COOKIES", "").replace("\\n", "\n").strip()
    if raw:
        p = os.path.join(tempfile.gettempdir(), "cookies.txt")
        with open(p, "w", encoding="utf-8") as f: f.write(raw)
        return p
    return None

def ydl_opts(extra=None):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "socket_timeout": 30, "retries": 3, "ffmpeg_location": FFMPEG}
    c = cookies_path()
    if c: opts["cookiefile"] = c
    if extra: opts.update(extra)
    return opts

def yt_search(query):
    try:
        with yt_dlp.YoutubeDL(ydl_opts({"extract_flat": True})) as ydl:
            info = ydl.extract_info("ytsearch5:" + query, download=False)
        for e in info.get("entries", []):
            if e and e.get("id"):
                return e.get("title", query), "https://www.youtube.com/watch?v=" + e["id"]
    except Exception as e:
        print("Search failed:", e, flush=True)
    return None

def download_link(url, folder):
    opts = ydl_opts({"format": "bestaudio/best",
                     "outtmpl": os.path.join(folder, "link.%(ext)s")})
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    files = glob.glob(os.path.join(folder, "link.*"))
    if not files: raise RuntimeError("no file downloaded from link")
    return files[0]

def identify(path, cache_key=""):
    if cache_key and cache_key in CACHE:
        print("Cache hit", flush=True); return tuple(CACHE[cache_key])
    result = None
    try: result = match_audio(path)
    except Exception as e: print("Match failed:", e, flush=True)
    surah = detect_surah(path)
    if result and surah and clean_ar(surah) not in clean_ar(result[0]) and tier_of(result[0]) == 0:
        print("Surah mismatch, title=%s heard=%s" % (result[0][:60], surah), flush=True)
        result = None
    if not result and surah:
        result = yt_search("سورة " + surah + " تلاوة")
    if result: cache_put(cache_key, result)
    return result

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    await update.message.reply_text(
        "أهلًا بيك 🌿\nابعت مقطع صوتي أو فيديو أو لينك من أي موقع، وأنا أجيبلك التلاوة كاملة.")

async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ADMIN_ID and update.effective_user.id != ADMIN_ID: return
    await update.message.reply_text(
        "📊 الإحصائيات\nالمستخدمين: %d\nالتلاوات المبصّمة: %d\nنتائج محفوظة: %d"
        % (len(USERS), len(DB), len(CACHE)))

async def handle_media(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.message
    media = msg.audio or msg.voice or msg.video or msg.document
    if not media: return
    key = getattr(media, "file_unique_id", "") or ""
    status = await msg.reply_text("🔍 جاري البحث عن التلاوة...")
    try:
        tg_file = await ctx.bot.get_file(media.file_id)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "in.bin")
            await tg_file.download_to_drive(path)
            result = await asyncio.to_thread(identify, path, key)
        if result:
            await status.edit_text("✅ لقيتها:\n\n%s\n%s" % result)
        else:
            await status.edit_text("❌ معرفتش أوصل للتلاوة دي.\nجرّب مقطع أطول شوية أو أوضح.")
    except Exception as e:
        print("Handle failed:", e, flush=True)
        await status.edit_text("⚠️ حصلت مشكلة وأنا بدوّر. جرّب تاني.")

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.message
    m = re.search(r"https?://\S+", msg.text or "")
    if not m:
        await msg.reply_text("ابعت المقطع الصوتي نفسه أو لينك التلاوة وأنا أدوّر عليه 🔍")
        return
    url = m.group(0).rstrip(").,")
    status = await msg.reply_text("⬇️ جاري تحميل اللينك...")
    try:
        with tempfile.TemporaryDirectory() as td:
            path = await asyncio.to_thread(download_link, url, td)
            await status.edit_text("🔍 جاري البحث عن التلاوة...")
            result = await asyncio.to_thread(identify, path, url)
        if result:
            await status.edit_text("✅ لقيتها:\n\n%s\n%s" % result)
        else:
            await status.edit_text("❌ معرفتش أوصل للتلاوة دي من اللينك.")
    except Exception as e:
        print("Link failed:", url, e, flush=True)
        await status.edit_text("⚠️ معرفتش أنزّل من اللينك ده. اتأكد إنه شغال وجرّب تاني.")

def main():
    if not TOKEN: raise SystemExit("BOT_TOKEN missing")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(MessageHandler(filters.AUDIO | filters.VOICE | filters.VIDEO | filters.Document.ALL, handle_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Bot running", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
