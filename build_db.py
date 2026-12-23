import yt_dlp, librosa, numpy as np, json, os, re

CHANNEL_URL = "https://www.youtube.com/@mohoobada/videos"

# اكتب الكوكيز من متغير البيئة في ملف
_ck = os.environ.get("YT_COOKIES", "").replace("\\n", "\n").strip()
if _ck:
    # امسك كل كوكي لوحدها حتى لو كله ملزوق في سطر واحد
    pattern = r"(#HttpOnly_)?(\.?[\w.-]+\.[a-z]{2,})\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)"
    lines = []
    for m in re.finditer(pattern, _ck):
        prefix = m.group(1) or ""
        lines.append(prefix + "\t".join(m.groups()[1:]))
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
        with yt_dlp.YoutubeDL({**OPTS, 'format': 'bestaudio', 'outtmpl': 'temp_audio.%(ext)s', 'quiet': True}) as ydl2:
            ydl2.download([link])

        y, sr = librosa.load("temp_audio.webm", sr=22050, duration=30)
        fingerprint = np.mean(librosa.feature.mfcc(y=y, sr=sr), axis=1).tolist()

        db.append({"title": title, "youtube_link": link, "fingerprint": fingerprint})
        os.remove("temp_audio.webm")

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
