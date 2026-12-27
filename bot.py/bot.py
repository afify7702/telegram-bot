import os
import re
import gc
import json
import time
import math
import shutil
import asyncio
import tempfile
import subprocess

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

TOKEN = os.getenv("BOT_TOKEN", "حط_التوكن_هنا").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
SESSION_CACHE = {"value": TG_SESSION}
SR = 22050
CHUNK = SR * 10
STEP = SR * 5

try:
    with open("fingerprints.json", encoding="utf-8") as f:
        DB = json.load(f)
    print("Loaded", len(DB), flush=True)
except Exception as e:
    DB = []
    print("No DB:", e, flush=True)

if DB:
    count = 0
    total = None
    total_sq = None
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
    floor = np.median(vals) * 0.05
    vals = np.maximum(vals, floor)
    W = vecs @ np.diag(1.0 / np.sqrt(vals)) @ vecs.T
    MEAN = mean64.astype(np.float32)
    W = W.astype(np.float32)
    del total, total_sq, mean64, cov, vals, vecs
else:
    MEAN = None
    W = None

def norm(mat):
    mat = np.array(mat, dtype=np.float32)
    mat = mat[:, 1:]
    mat = (mat - MEAN) @ W
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(n, 1e-9)

def diff_norm(mat):
    d = np.diff(mat, axis=0)
    n = np.linalg.norm(d, axis=1, keepdims=True)
    return d / np.maximum(n, 1e-9)

DB_NORM = []
for item in DB:
    fps = item.get("fingerprints")
    if fps:
        arr = norm(fps)
        DB_NORM.append((
            arr.astype(np.float16),
            diff_norm(arr).astype(np.float16),
            item["youtube_link"],
            item.get("title", ""),
        ))
del DB
gc.collect()
print("Ready:", len(DB_NORM), flush=True)

async def tg_client():
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    client = TelegramClient(StringSession(SESSION_CACHE["value"] or None), API_ID, API_HASH)
    await client.connect()
    if not await client.is_user_authorized():
        await client.sign_in(bot_token=TOKEN)
        SESSION_CACHE["value"] = client.session.save()
        print("Session cached", flush=True)
    return client

async def tg_parallel(get_msg, out):
    client = await tg_client()
    try:
        msg = await get_msg(client)
        total = msg.file.size if msg.file else 0
        print("Size MB:", round(total / 1000000, 1), flush=True)
    finally:
        await client.disconnect()

    req = 524288
    parts = 8 if total > 8000000 else 1
    part_size = math.ceil(total / parts / req) * req
    ranges = []
    start = 0
    while start < total:
        ranges.append((start, min(total, start + part_size)))
        start += part_size
    print("Parts:", len(ranges), flush=True)

    async def download_part(index, start, end):
        c = await tg_client()
        try:
            part_msg = await get_msg(c)
            part_path = out + ".part" + str(index)
            need = end - start
            got = 0
            with open(part_path, "wb") as f:
                async for chunk in c.iter_download(part_msg.media, offset=start, request_size=req):
                    if got + len(chunk) > need:
                        chunk = chunk[:need - got]
                    f.write(chunk)
                    got += len(chunk)
                    if got >= need:
                        break
            return part_path
        finally:
            await c.disconnect()

    part_paths = await asyncio.gather(*[
        download_part(i, s, e) for i, (s, e) in enumerate(ranges)
    ])
    with open(out, "wb") as dst:
        for part_path in part_paths:
            with open(part_path, "rb") as f:
                shutil.copyfileobj(f, dst)
            os.remove(part_path)
    print("Downloaded MB:", round(os.path.getsize(out) / 1000000, 1), flush=True)
    return out

def tg_download(url, out):
    m = re.search(r"t\.me/([A-Za-z0-9_]+)/(\d+)", url)
    if not m:
        raise Exception("لينك تيليجرام مش مفهوم")
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    channel = m.group(1)
    msg_id = int(m.group(2))
    print("Telegram:", channel, msg_id, flush=True)

    async def get_msg(client):
        entity = await client.get_entity(channel)
        msg = await client.get_messages(entity, ids=msg_id)
        if not msg or not msg.media:
            raise Exception("ملقيتش فيديو في اللينك")
        return msg

    path = asyncio.run(tg_parallel(get_msg, out))
    if not path or not os.path.exists(out):
        raise Exception("الفيديو منزلش")
    return out

def tg_download_message(chat_id, message_id, out):
    if not API_ID
