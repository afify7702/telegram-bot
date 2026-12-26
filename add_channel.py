import os
import json
import tempfile

import yt_dlp
import numpy as np
import librosa

CHANNEL = "https://youtube.com/@shiekh_muhammad_obada/videos"
SR = 22050
CHUNK = SR * 10
STEP = SR * 5

with open("fingerprints.json", encoding="utf-8") as f:
    db = json.load(f)
print("الموجود حاليا:", len(db), flush=True)

existing = set()
for item in db:
    link = item.get("youtube_link", "")
    if "v=" in link:
        existing.add(link.split("v=")[-1].split("&")[0])
    elif "youtu.be/" in link:
        existing.add(link.split("youtu.be/")[-1].split("?")[0])

opts = {
    "quiet": True,
    "no_warnings": True,
    "extract_flat": True,
    "playlistend": 500,
}
with yt_dlp.YoutubeDL(opts) as ydl:
    info = ydl.extract_info(CHANNEL, download=False)

entries = [e for e in info.get("entries", []) if e and e.get("id")]
print("فيديوهات القناة:", len(entries), flush=True)

new_entries = [e for e in entries if e["id"] not in existing]
print("الجديد اللي هيتضاف:", len(new_entries), flush=True)

def fingerprints(path):
    y, _ = librosa.load(path, sr=SR, mono=True)
    fps = []
    pos = 0
    while pos + CHUNK <= len(y):
        seg = y[pos:pos + CHUNK]
        mfcc = librosa.feature.mfcc(y=seg, sr=SR)
        fps.append(np.mean(mfcc, axis=1).tolist())
        pos += STEP
    return fps

added = 0
for i, entry in enumerate(new_entries, 1):
    video_id = entry["id"]
    title = entry.get("title", "")
    url = "https://www.youtube.com/watch?v=" + video_id
    print(i, "/", len(new_entries), title, flush=True)
    try:
        with tempfile.TemporaryDirectory() as folder:
            tmpl = os.path.join(folder, "audio.%(ext)s")
            dl_opts = {
                "format": "bestaudio/best",
                "outtmpl": tmpl,
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "extractor_args": {
                    "youtube": {
                        "player_client": ["android_vr", "tv", "web_safari", "mweb"],
                    }
                },
            }
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                ydl.extract_info(url, download=True)
            downloaded = [
                os.path.join(folder, n)
                for n in os.listdir(folder)
                if os.path.getsize(os.path.join(folder, n)) > 10000
            ]
            if not downloaded:
                print("  منزلش، تخطي", flush=True)
                continue
            fps = fingerprints(max(downloaded, key=os.path.getsize))
            if not fps:
                print("  مفيش بصمة، تخطي", flush=True)
                continue
            db.append({
                "title": title,
                "youtube_link": url,
                "fingerprints": fps,
            })
            added += 1
            with open("fingerprints.json", "w", encoding="utf-8") as f:
                json.dump(db, f, ensure_ascii=False)
            print("  اتضاف، الاجمالي:", len(db), flush=True)
    except Exception as e:
        print("  مشكلة:", str(e)[:150], flush=True)

print("خلصنا، اتضاف:", added, "الاجمالي:", len(db), flush=True)
