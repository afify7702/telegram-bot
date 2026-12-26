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

cookies = os.getenv("YT_COOKIES", "").strip()
print("في كوكيز:", bool(cookies), flush=True)

def download(url, folder):
    cookie_path = None
    if cookies:
        cookie_path = os.path.join(folder, "cookies.txt")
        with open(cookie_path, "w", encoding="utf-8") as f:
            f.write(cookies.replace("\\n", "\n"))
    clients = ["android_vr", "tv", "web_safari", "mweb", "ios", "android"]
    last_err = None
    for client_name in clients:
        for name in os.listdir(folder):
            if name.startswith("audio."):
                os.remove(os.path.join(folder, name))
        dl_opts = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(folder, "audio.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "retries": 1,
            "extractor_args": {
                "youtube": {
                    "player_client": [client_name],
                }
            },
        }
        if cookie_path:
            dl_opts["cookiefile"] = cookie_path
        try:
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                ydl.extract_info(url, download=True)
            files = [
                os.path.join(folder, n)
                for n in os.listdir(folder)
                if n.startswith("audio.")
                and os.path.getsize(os.path.join(folder, n)) > 10000
            ]
            if files:
                print("  نزل بعميل:", client_name, flush=True)
                return max(files, key=os.path.getsize)
        except Exception as e:
            last_err = e
    raise last_err or Exception("الملف منزلش")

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
            path = download(url, folder)
            fps = fingerprints(path)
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
