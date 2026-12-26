import os
import re
import gc
import json
import time
import math
import shutil
import asyncio
import tempfile
import threading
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

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
SESSION_PATH = "/data/session.txt" if os.path.isdir("/data") else "session.txt"
ENTITY_CACHE = {}
SR = 22050
TG_LOOP = None
TG_CLIENT = None
SEARCH_SEM = asyncio.Semaphore(2)
ACTIVE = {"count": 0}
try:
    with open("cache.json", encoding="utf-8") as f:
        CACHE = json.load(f)
except Exception:
    CACHE = {}

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print("Loaded", len(DB), flush=True)
except Exception as e:
    DB = []
    print("No DB:", e, flush=True)

if DB:
    count, total, total_sq = 0, None, None
    for item in DB:
        fps = item.get("fingerprints")
        if not fps:
            continue
        arr = np.array(fps, dtype=np.float64)[:, 1:]
        if total is None:
            total = np.zeros(arr.shape[1])
            total_sq = np.zeros((arr.shape[1], arr.shape[1]))
        count += len(arr)
        total += arr.sum(axis=0)
        total_sq += arr.T @ arr
    mean64 = total / count
    cov = total_sq / count - np.outer(mean64, mean64)
    vals, vecs = np.linalg.eigh(cov)
    vals = np.maximum(vals, np.median(vals) * 0.05)
    W = (vecs @ np.diag(1.0 / np.sqrt(vals)) @ vecs.T).astype(np.float32)
    MEAN = mean64.astype(np.float32)
    del total, total_sq, mean64, cov, vals, vecs
else:
    MEAN, W = None, None

def norm(mat):
    mat = np.array(mat, dtype=np.float32)[:, 1:]
    mat = (mat - MEAN) @ W
    return mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-9)

def diff_norm(mat):
    d = np.diff(mat, axis=0)
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)

DB_NORM = []
for item in DB:
    fps = item.get("fingerprints")
    if fps:
        title = item.get("title", "")
        is_full = "القرآن الكريم كامل" in title or "full version" in title.lower()
        arr = norm(fps)
        DB_NORM.append((arr.astype(np.float16), diff_norm(arr).astype(np.float16), item["youtube_link"], title, is_full))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

def ram_mb():
    try:
        with open("/proc/self/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 0
