import yt_dlp, librosa, numpy as np, json, os, re, glob, urllib.request, zipfile, stat, subprocess
import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

for k in list(os.environ):
    if k.startswith("FADEHOST") or k in ("NODE_OPTIONS", "NODE_PATH"):
        del os.environ[k]

CHANNEL_URL = "https://www.youtube.com/@mohoobada/videos"
BUN_PATH = os.path.abspath("bun-linux-x64-baseline/bun")

if not os.path.exists(BUN_PATH):
    print("بنزل Bun...")
    urllib.request.urlretrieve(
        "https://github.com/oven-sh/bun/releases/download/bun-v1.3.14/bun-linux-x64-baseline.zip",
        "bun.zip"
    )
    with zipfile.ZipFile("bun.zip") as z:
        z.extractall(".")
    os.chmod(BUN_PATH, os.stat(BUN_PATH).st_mode | stat.S_IEXEC)
    print("Bun جاهز")

_ck = os.environ.get("YT_COOKIES", "").replace("\\n", "\n").strip()
if _ck:
    pattern = r"(#HttpOnly_)?(\.?[\w.-]+\.[a-z]{2,})\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)"
    lines = []
    for m in re.finditer(pattern, _ck):
        prefix = m.group(1) or ""
        lines.append(prefix + "\t".join(m.groups()[1:]))
    with open("cookies.txt", "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")
    print(f"الكوكيز جاهزة: {len(lines)} كوكي")

OPTS = {'js_runtimes': {'bun': {'path': BUN_PATH}}, 'ffmpeg_location': FFMPEG}
if os.path.exists("cookies.txt"):
    OPTS["cookiefile"] = "cookies.txt"

print("بجيب كل فيديوهات القناة...")
with yt_dlp.YoutubeDL({**OPTS, 'quiet': True, 'extract_flat': True}) as ydl:
    videos = ydl.extract_info(CHANNEL_URL, download=False)['entries']
    print(f"لقيت {len(videos)} فيديو")

db = []
for v in videos:
    link = f"https://www.youtube.com/watch?v={v['id']}"
    title = v.get('title', '')
    print(f"بعمل بصمة لـ: {title}")
    try:
        for old in glob.glob("temp_audio.*"):
            os.remove(old)
        with yt_dlp.YoutubeDL({
            **OPTS,
            'format': '139/249/140/251/bestaudio',
            'outtmpl': 'temp_audio.%(ext)s',
            'quiet': True,
            'noprogress': True,
        }) as ydl2:
            ydl2.download([link])
        files = [f for f in glob.glob("temp_audio.*") if not f.endswith(".wav")]
        if not files:
            raise Exception("الملف منزلش")
        subprocess.run([FFMPEG, "-y", "-i", files[0], "-ar", "22050", "-ac", "1", "temp_audio.wav"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        y, sr = librosa.load("temp_audio.wav", sr=22050)
        fingerprints = []
        step = sr * 10
        for start in range(0, len(y) - step + 1, step):
            chunk = y[start:start + step]
            fp = np.mean(librosa.feature.mfcc(y=chunk, sr=sr), axis=1).tolist()
            fingerprints.append(fp)
        db.append({"title": title, "youtube_link": link, "fingerprints": fingerprints})
        for old in glob.glob("temp_audio.*"):
            os.remove(old)
        with open("fingerprints.json", "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)
        print(f"نجح، وبقى عندنا {len(db)} وعدد الحتت {len(fingerprints)}")
    except Exception as e:
        print(f"فشل في {link}: {e}")
        continue

print(f"خلصت! نجح {len(db)} من {len(videos)}")
