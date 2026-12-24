import os
import re
import json
import glob
import html
import shutil
import subprocess
import urllib.request

import yt_dlp
import numpy as np
import librosa
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_الجديد_هنا")

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print(f"Loaded {len(DB)} fingerprints", flush=True)
except Exception as e:
    DB = []
    print(f"No fingerprints.json yet: {e}", flush=True)

if DB:
    _all = np.concatenate(
        [np.array(item["fingerprints"], dtype=np.float64)[:, 1:] for item in DB if item.get("fingerprints")],
        axis=0,
    )
    GLOBAL_MEAN = _all.mean(axis=0)
    GLOBAL_STD = _all.std(axis=0) + 1e-9
    del _all
else:
    GLOBAL_MEAN = None
    GLOBAL_STD = None

SR = 22050
CHUNK = SR * 10
STEP = SR * 5

def download_telegram_video(url, out_path):
    clean = url.split("?")[0].rstrip("/")
    embed_url = clean + "?embed=1"
    req = urllib.request.Request(embed_url, headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    patterns = [
        r'property="og:video" content="([^"]+)"',
        r'<video[^>]+src="([^"]+)"',
        r'"video_url":"([^"]+)"',
    ]
    video_url = None
    for pat in patterns:
        m = re.search(pat, page)
        if m:
            video_url = html.unescape(m.group(1)).replace("\\/", "/")
            break
    if not video_url:
        raise Exception("ملقيتش فيديو في لينك التيليجرام ده، اتاكد ان القناة عامة والبوست فيه فيديو")
    req = urllib.request.Request(video_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(out_path, "wb") as f:
        shutil.copyfileobj(r, f)
    return out_path

def get_fingerprints(audio_path, max_chunks=12):
    proc = subprocess.Popen(
        [FFMPEG, "-v", "quiet", "-i", audio_path,
         "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
        stdout=subprocess.PIPE,
    )
    fingerprints = []
    buf = np.empty(0, dtype=np.float32)
    while len(fingerprints) < max_chunks:
        raw = proc
