import os
import json
import glob
import shutil
import subprocess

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

def get_fingerprints(audio_path, max_chunks=12):
    proc = subprocess.Popen(
        [FFMPEG, "-v", "quiet", "-i", audio_path,
         "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
        stdout=subprocess.PIPE,
    )
    fingerprints = []
    buf = np.empty(0, dtype=np.float32)
    while len(fingerprints) < max_chunks:
        raw = proc.stdout.read(STEP * 2)
        if not raw:
            break
        piece = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        buf = np.concatenate([buf, piece])
        while len(buf) >= CHUNK and len(fingerprints) < max_chunks:
            mfcc = librosa.feature.mfcc(y=buf[:CHUNK], sr=SR)
            fingerprints.append(np.mean(mfcc, axis=1))
            buf = buf[STEP:]
        if len(piece) < STEP:
            break
    proc.kill()
    if not fingerprints:
        raise Exception("الملف اللي نزل مش صوت حقيقي")
    return fingerprints

def _norm(mat):
    mat = np.array(mat, dtype=np.float64)[:, 1:]
    mat = (mat - GLOBAL_MEAN) / GLOBAL_STD
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np
