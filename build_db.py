import yt_dlp, librosa, numpy as np, json, os

CHANNEL_URL = "https://www.youtube.com/@mohoobada/videos"

# اكتب الكوكيز من متغير البيئة في ملف
_ck = os.environ.get("YT_COOKIES", "").replace("\\n", "\n").strip()
if _ck:
    lines = []
    for line in _ck.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        # لو الكوكيز اتلزقت كلها في سطر واحد، قسمها كل 7 خانات
        while len(parts) >= 7:
            lines.append("\t".join(parts[:7]))
            parts = parts[7:]
    with open("cookies.txt", "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")
    print(f"الكوكيز جاهزة: {len(lines)} كوكي")
else:
    print("تحذير: مفيش YT_COOKIES")

OPTS = {}
if os.path.exists("cookies.txt"):
    OPTS["cookiefile"] = "cookies.txt"

# 1. هات كل لينكات القناة لوحدها
print("بجيب كل فيديوهات القناة...")
with yt_dlp.YoutubeDL({**OPTS, 'quiet': True, 'extract_flat': True}) as ydl:
    info = ydl.extract_info(CHANNEL_URL, download=False)
    videos = info['entries']
    print(f"لقيت {len(videos)} فيديو")

db = []
# 2. لكل فيديو طلع البصمة بتاعته
for v in videos:
    link = f"https://www.youtube.com/watch?v={v['id']}"
    title = v.get('title', '')
    print(f"بعمل بصمة لـ: {title}")

    try:
        # نزل 30 ثانية صوت بس
        with yt_dlp.YoutubeDL({**OPTS, 'format': 'bestaudio', 'outtmpl': 'temp_audio.%(ext)s', 'quiet': True}) as ydl2:
            ydl2.download([link])

        # طلع البصمة
        y, sr = librosa.load("temp_audio.webm", sr=22050, duration=30)
        fingerprint = np.mean(librosa.feature.mfcc(y=y, sr=sr), axis=1).tolist()

        db.append({"title": title, "youtube_link": link, "fingerprint": fingerprint})
        os.remove("temp_audio.webm")

        # احفظ بعد كل نجاح عشان اللي اتعمل ميضيعش
        with open("fingerprints.json", "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)
        print(f"نجح، وبقى عندنا {len(db)}")

    except Exception as e:
        print(f"فشل في {link}: {e}")
        continue

# 3. احفظ قاعدة البيانات
with open("fingerprints.json", "w", encoding="utf-8") as f:
    json.dump(db, f, ensure_ascii=False)

print(f"خلصت! نجح {len(db)} من {len(videos)}")
