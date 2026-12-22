import yt_dlp, librosa, numpy as np, json, os

CHANNEL_URL = "https://www.youtube.com/@mohoobada/videos"

# 1. هات كل لينكات القناة لوحدها
print("بجيب كل فيديوهات القناة...")
with yt_dlp.YoutubeDL({'quiet': True, 'extract_flat': True}) as ydl:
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
        with yt_dlp.YoutubeDL({'format': 'bestaudio', 'outtmpl': 'temp_audio.%(ext)s', 'quiet': True}) as ydl2:
            ydl2.download([link])

        # طلع البصمة
        y, sr = librosa.load("temp_audio.webm", sr=22050, duration=30)
        fingerprint = np.mean(librosa.feature.mfcc(y=y, sr=sr), axis=1).tolist()

        db.append({"title": title, "youtube_link": link, "fingerprint": fingerprint})
        os.remove("temp_audio.webm")
    except Exception as e:
        print(f"فشل في {link}: {e}")
        continue

# 3. احفظ قاعدة البيانات
with open("fingerprints.json", "w", encoding="utf-8") as f:
    json.dump(db, f, ensure_ascii=False)

print(f"خلصت! بنيت قاعدة بيانات فيها {len(db)} تلاوة")
