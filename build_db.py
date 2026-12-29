import yt_dlp, librosa, numpy as np, json, os, re, glob, urllib.request, zipfile, stat, subprocess, gc
import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

for k in list(os.environ):
    if k.startswith("FADEHOST") or k in ("NODE_OPTIONS", "NODE_PATH"):
        del os.environ[k]

ORIGINAL_CHANNEL = "https://www.youtube.com/@mohoobada/videos"
MAIN_CHANNELS = {
    "https://www.youtube.com/@mohoobada/videos",
    "https://www.youtube.com/@telawaatmoobada/videos",
    "https://www.youtube.com/@shiekh_muhammad_obada/videos",
}
CHANNEL_URLS = [
    "https://www.youtube.com/@mohoobada/videos",
    "https://www.youtube.com/@telawaatmoobada/videos",
    "https://www.youtube.com/@shiekh_muhammad_obada/videos",
    "https://www.youtube.com/@obadatopics/videos",
    "https://www.youtube.com/@mokhbton/videos",
    "https://www.youtube.com/@ramadan_ajman/videos",
    "https://www.youtube.com/@mazamiralquran9109/videos",
    "https://www.youtube.com/@islamicaffairs_shj/videos",
]
SHEIKH = re.compile(
    r"محمد\s*عباد[ةه]|(mohamed|mohammad|muhammad|mohammed)\s*(obada|abada|ebada|obadah)",
    re.I,
)
MIN_SECONDS = 120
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

OPTS = {'js_runtimes': {'deno': {}}, 'remote_components': {'ejs:github'}, 'ffmpeg_location': FFMPEG}
if os.path.exists("cookies.txt"):
    OPTS["cookiefile"] = "cookies.txt"

print("بجيب كل فيديوهات القنوات...")
videos = []
seen_ids = set()
for channel_url in CHANNEL_URLS:
    with yt_dlp.YoutubeDL({**OPTS, 'quiet': True, 'extract_flat': True}) as ydl:
        entries = ydl.extract_info(channel_url, download=False)['entries']
    kept = 0
    for v in entries:
        if not v or not v.get('id') or v['id'] in seen_ids:
            continue
        if channel_url not in MAIN_CHANNELS:
            if not SHEIKH.search(v.get('title') or ''):
                continue
            if (v.get('duration') or 0) < MIN_SECONDS:
                continue
        seen_ids.add(v['id'])
        v["_channel"] = channel_url
        videos.append(v)
        kept += 1
    print(f"{channel_url} : لقيت {len(entries)} فيديو، هناخد {kept}")

print(f"المجموع {len(videos)} فيديو")

db = []
if os.path.exists("fingerprints.json"):
    with open("fingerprints.json", encoding="utf-8") as f:
        db = json.load(f)
print(f"هنكمل من {len(db)}")

channel_by_link = {
    f"https://www.youtube.com/watch?v={v['id']}": v.get("_channel", "")
    for v in videos
}
for item in db:
    if not item.get("channel"):
        item["channel"] = channel_by_link.get(item["youtube_link"], "")

def norm_fps(fps):
    a = np.array(fps)[:, 1:]
    return a / (np.linalg.norm(a, axis=1, keepdims=True) + 1e-9)

def find_duplicate(new_fps, kept_items, kept_norms):
    new = norm_fps(new_fps)
    for item, old in zip(kept_items, kept_norms):
        sims = new @ old.T
        if (sims.max(axis=1) > 0.99).mean() > 0.8:
            return item["title"]
    return None

print("بفلتر المكرر من القنوات التانية بس...", flush=True)
db.sort(key=lambda x: 0 if x.get("channel") == ORIGINAL_CHANNEL else 1)
kept_items = []
kept_norms = []
removed = 0
for item in db:
    if item.get("channel") != ORIGINAL_CHANNEL:
        dup = find_duplicate(item["fingerprints"], kept_items, kept_norms)
        if dup:
            removed += 1
            print(f"مكررة هتتشال: {item['title']} (نفس: {dup})", flush=True)
            continue
    kept_items.append(item)
    kept_norms.append(norm_fps(item["fingerprints"]))
db = kept_items
print(f"شلت {removed} مكررة، وبقى عندنا {len(db)}", flush=True)
with open("fingerprints.json", "w", encoding="utf-8") as f:
    json.dump(db, f, ensure_ascii=False)

done = {v["youtube_link"] for v in db}

SR = 22050
CHUNK = SR * 10
STEP = SR * 5

def fingerprint_file(path):
    proc = subprocess.Popen(
        [FFMPEG, "-v", "quiet", "-i", path, "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
        stdout=subprocess.PIPE
    )
    fingerprints = []
    buf = np.empty(0, dtype=np.float32)
    while True:
        raw = proc.stdout.read(STEP * 2)
        if not raw:
            break
        piece = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        buf = np.concatenate([buf, piece])
        while len(buf) >= CHUNK:
            mfcc = librosa.feature.mfcc(y=buf[:CHUNK], sr=SR)
            fingerprints.append(np.mean(mfcc, axis=1).tolist())
            buf = buf[STEP:]
        if len(piece) < STEP:
            break
    proc.wait()
    return fingerprints

for v in videos:
    link = f"https://www.youtube.com/watch?v={v['id']}"
    if link in done:
        continue
    title = v.get('title', '')
    print(f"بعمل بصمة لـ: {title}", flush=True)
    base = f"temp_{v['id']}"
    try:
        for old in glob.glob(base + ".*"):
            os.remove(old)
        with yt_dlp.YoutubeDL({
            **OPTS,
            'format': '249/139/250/140/bestaudio/best',
            'outtmpl': base + '.%(ext)s',
            'quiet': True,
            'noprogress': True,
            'concurrent_fragment_downloads': 8,
        }) as ydl2:
            ydl2.download([link])
        files = glob.glob(base + ".*")
        if not files:
            raise Exception("الملف منزلش")
        fingerprints = fingerprint_file(files[0])
        if not fingerprints:
            raise Exception("مفيش بصمات طلعت")
        if v.get("_channel") != ORIGINAL_CHANNEL:
            dup = find_duplicate(fingerprints, db, kept_norms)
            if dup:
                print(f"مكررة من: {dup}، هتخطاها", flush=True)
                done.add(link)
                continue
        db.append({"title": title, "youtube_link": link, "channel": v.get("_channel", ""), "fingerprints": fingerprints})
        kept_norms.append(norm_fps(fingerprints))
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
        gc.collect()

print(f"خلصت! بقى عندنا {len(db)} تلاوة مبصمة")
