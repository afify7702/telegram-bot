import os
import re
import json
import html
import shutil
import asyncio
import tempfile
import subprocess
import urllib.request

import yt_dlp
import numpy as np
import librosa
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا")
SR = 22050
CHUNK = SR * 10
STEP = SR * 5

try:
    f = open("fingerprints.json", encoding="utf-8")
    DB = json.load(f)
    f.close()
    print("Loaded", len(DB), flush=True)
except Exception as e:
    DB = []
    print("No DB:", e, flush=True)

if DB:
    rows = []
    for item in DB:
        fps = item.get("fingerprints")
        if fps:
            arr = np.array(fps, dtype=np.float64)
            rows.append(arr[:, 1:])
    all_rows = np.vstack(rows)
    MEAN = all_rows.mean(axis=0)
    centered = all_rows - MEAN
    cov = centered.T @ centered
    cov /= len(all_rows)
    vals, vecs = np.linalg.eigh(cov)
    floor = np.median(vals) * 0.05
    vals = np.maximum(vals, floor)
    W = vecs @ np.diag(1.0 / np.sqrt(vals))
    W = W @ vecs.T
    MEAN = MEAN.astype(np.float32)
    W = W.astype(np.float32)
    del rows, all_rows, centered, cov
else:
    MEAN = None
    W = None

def norm(mat):
    mat = np.array(mat, dtype=np.float32)
    mat = mat[:, 1:]
    mat = (mat - MEAN) @ W
    n = np.linalg.norm(mat, axis=1)
    n = n.reshape(-1, 1)
    return mat / np.maximum(n, 1e-9)

def diff_norm(mat):
    d = np.diff(mat, axis=0)
    n = np.linalg.norm(d, axis=
