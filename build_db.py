import yt_dlp, librosa, numpy as np, json, os, re, glob, urllib.request, zipfile, stat

CHANNEL_URL = "https://www.youtube.com/@mohoobada/videos"

if not os.path.exists("deno"):
    print("بنزل Deno...")
    try:
        urllib.request.urlretrieve(
            "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip",
            "deno.zip"
        )
        with zipfile.ZipFile("deno.zip") as z:
            z.extractall(".")
        os.chmod("deno", os.stat("deno").st_mode | stat.S_IEXEC)
        print("Deno جاهز")
    except Exception as e:
        print(f"Deno منزلش: {e}")

with open("deno_run.sh", "w") as f:
    f.write('#!/bin/sh\n')
    f.write('DENO="' + os.path.abspath("deno") + '"\n')
    f.write('case "$1" in\n')
    f.write('  run|eval) cmd="$1"; shift; exec "$DENO" "$cmd" --allow-all "$@" ;;\n')
    f.write('  *) exec "$DENO" "$@" ;;\n')
    f.write('esac\n')
os.chmod("deno_run.sh", 0o755)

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
else:
    print("تحذير: مفيش YT_COOKIES")

OPTS = {
    'js_runtimes': {'deno': {'path': os.path.abspath("deno_run.sh")}},
    'remote_components': ['ejs:github'],
}
if os.path.exists("cookies.txt"):
    OPTS["cookiefile"] = "cookies.txt"

print("بجيب كل فيديوهات القناة...")
with yt_dlp.YoutubeDL({**OPTS, 'quiet': True, 'extract_flat': True}) as ydl:
    info = ydl.extract_info(CHANNEL_URL, download=False)
    videos = info['entries']
    print(f"لقيت {len(videos)} فيديو")

db = []
for v in videos:
    link = f"https://www.youtube.com/watch?v={v['id']}"
    title = v.get('title', '')
    print(f"بعمل بصمة لـ: {title}")

    try:
        for old in glob.glob("temp_audio.*"):
            os.remove(old)

        with yt_dlp.YoutubeDL({**OPTS, 'format': 'bestaudio/best', 'outtmpl': 'temp_audio.%(ext)s', 'quiet': True}) as ydl2:
            ydl2.download([link])

        files = glob.glob("temp_audio.*")
        if not files:
            raise Exception("الملف منزلش")

        y, sr = librosa.load(files[0], sr=22050, duration=30)
        fingerprint = np.mean(librosa.feature.mfcc(y=y, sr=sr), axis=1).tolist()

        db.append({"title": title, "youtube_link": link, "fingerprint": fingerprint})
        os.remove(files[0])

        with open("fingerprints.json", "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False)
        print(f"نجح، وبقى عندنا {len(db)}")

    except Exception as e:
        print(f"فشل في {link}: {e}")
        continue

with open("fingerprints.json", "w", encoding="utf-8") as f:
    json.dump(db, f, ensure_ascii=False)

print(f"خلصت! نجح {len(db)} من {len(videos)}")
