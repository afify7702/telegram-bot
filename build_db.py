import yt_dlp, librosa, numpy as np, json, os, re, glob, urllib.request, zipfile, stat, subprocess, threading
import imageio_ffmpeg
from concurrent.futures import ThreadPoolExecutor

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
if os.path.exists("fingerprints.json"):
    with open("fingerprints.json", encoding="utf-8") as f:
        db = json.load(f)
done = {v["youtube_link"] for v in db}
print(f"هنكمل من {len(db)}")

lock = threading.Lock()

def process(v):
    link = f"https://www.youtube.com/watch?v={v['id']}"
    if link in done:
        return
    title = v.get('title', '')
    print(f"بعمل بصمة لـ: {title}", flush=True)
    base = f"temp_{v['id']}"
    try:
        for old in glob.glob(base + ".*"):
            os.remove(old)
        with yt_dlp.YoutubeDL({
            **OPTS,
            'format': '249/139/250/140/bestaudio',
            'outtmpl': base + '.%(ext)s',
            'quiet': True,
            'noprogress': True,
            'concurrent_fragment_downloads': 4,
        }) as ydl2:
            ydl2.download([link])
        files = [f for f in glob.glob(base + ".*") if not f.endswith(".wav")]
        if not files:
            raise Exception("الملف منزلش")
        subprocess.run([FFMPEG, "-y", "-i", files[0], "-ar", "22050", "-ac", "1", base + ".wav"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        y, sr = librosa.load(base + ".wav", sr=22050)
        mfcc = librosa.feature.mfcc(y=y, sr=sr)
        frames_per_chunk = int(sr * 10 / 512)
        fingerprints = []
        for start in range(0, mfcc.shape[1] - frames_per_chunk + 1, frames_per_chunk // 2):
            fp = np.mean(mfcc[:, start:start + frames_per_chunk], axis=1).tolist()
            fingerprints.append(fp)
        del y, mfcc
        with lock:
            db.append({"title": title, "youtube_link": link, "fingerprints": fingerprints})
            done.add(link)
            with open("fingerprints.json", "w", encoding="utf-8") as f:
                json.dump(db, f, ensure_ascii=False)
            print(f"نجح، وبقى عندنا {len(db)} وعدد الحتت {len(fingerprints)}", flush=True)
    except Exception as e:
        print(f"فشل في {link}: {e}", flush=True)
    finally:
        for old in glob.glob(base + ".*"):
            try:
                os.remove(old)
            except:
                pass

with ThreadPoolExecutor(max_workers=3) as ex:
    list(ex.map(process, videos))

print(f"خلصت! نجح {len(db)} من {len(videos)}")
