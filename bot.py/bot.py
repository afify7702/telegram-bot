import os
import re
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

def get_fingerprints(audio_path, max_chunks=12, offset=0):
    skip = int(offset * SR)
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
        if skip > 0:
            drop = min(skip, len(piece))
            piece = piece[drop:]
            skip -= drop
            if len(piece) == 0:
                continue
        buf = np.concatenate([buf, piece])
        while len(buf) >= CHUNK and len(fingerprints) < max_chunks:
            mfcc = librosa.feature.mfcc(y=buf[:CHUNK], sr=SR)
            fingerprints.append(np.mean(mfcc, axis=1))
            buf = buf[STEP:]
        if len(piece) < STEP:
            break
    proc.kill()
    if not fingerprints and len(buf) >= SR * 3:
        padded = np.zeros(CHUNK, dtype=np.float32)
        padded[:len(buf)] = buf[:CHUNK]
        mfcc = librosa.feature.mfcc(y=padded, sr=SR)
        fingerprints.append(np.mean(mfcc, axis=1))
    if not fingerprints:
        size = os.path.getsize(audio_path) if os.path.exists(audio_path) else 0
        raise Exception(f"الملف اللي نزل مش صوت حقيقي، حجمه {size} بايت")
    return fingerprints

def get_fingerprint_sets(audio_path):
    return [get_fingerprints(audio_path, max_chunks=12, offset=o) for o in (0, 1.25, 2.5, 3.75)]

def _norm(mat):
    mat = np.array(mat, dtype=np.float64)[:, 1:]
    mat = (mat - GLOBAL_MEAN) / GLOBAL_STD
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.maximum(n, 1e-9)

def _diff_norm(mat):
    d = np.diff(mat, axis=0)
    n = np.linalg.norm(d, axis=1, keepdims=True)
    return d / np.maximum(n, 1e-9)

DB_NORM = []
for item in DB:
    if item.get("fingerprints"):
        DB_NORM.append((_norm(item["fingerprints"]), item["youtube_link"], item.get("title", "")))

DB_DIFF = [_diff_norm(old) for old, _, _ in DB_NORM]

def find_match(new_sets):
    if isinstance(new_sets[0][0], (int, float)):
        new_sets = [new_sets]
    best_per_item = {}
    for new_fps in new_sets:
        new = _norm(new_fps)
        new_d = _diff_norm(new)
        for idx, (old, link, title) in enumerate(DB_NORM):
            if len(old) < len(new):
                continue
            scores = np.zeros(len(old) - len(new) + 1)
            for k in range(len(new)):
                scores += old[k:k + len(scores)] @ new[k]
            scores /= len(new)
            if len(new_d) > 0:
                old_d = DB_DIFF[idx]
                dscores = np.zeros(len(scores))
                for k in range(len(new_d)):
                    dscores += old_d[k:k + len(scores)] @ new_d[k]
                dscores /= len(new_d)
                scores = 0.6 * scores + 0.4 * dscores
            s = float(scores.max())
            if idx not in best_per_item or s > best_per_item[idx][0]:
                best_per_item[idx] = (s, link, title)
    results = sorted(best_per_item.values(), reverse=True)
    if not results:
        return None, "", 0
    best = results[0]
    second = results[1][0] if len(results) > 1 else 0
    print(f"best={best[0]:.4f} second={second:.4f} title={best[2]}", flush=True)
    return best[1], best[2], best[0]

async def reply_result(msg, new_fps):
    link, title, score = find_match(new_fps)
    shown = min(99.99, 90 + score * 10)
    if link and score > 0.5:
        await msg.edit_text(f"لقيتها 👌\n{title}\nنسبة التطابق: {shown:.2f}%\n{link}")
    else:
        await msg.edit_text(f"ملقيتش نفس التلاوة دي عند الشيخ على يوتيوب. اقرب حاجة كانت {shown:.2f}%")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("ابعتلي لينك ريلز او فيديو للشيخ محمد عبادة، وانا هجيبلك نفس التلاوة على يوتيوب 👌")

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()

    if update.effective_chat.type != "private":
        mention = f"@{context.bot.username}".lower()
        replied_to_bot = (
            update.message.reply_to_message
            and update.message.reply_to_message.from_user
            and update.message.reply_to_message.from_user.id == context.bot.id
        )
        if mention not in text.lower() and not replied_to_bot:
            return

    m = re.search(r"https?://\S+", text)
    if not m:
        await update.message.reply_text("ابعت لينك ريلز او الفيديو نفسه")
        return
    text = m.group(0)

    if "t.me/" in text or "telegram.me/" in text:
        await update.message.reply_text("ده لينك تيليجرام، ابعت الفيديو نفسه او لينك الريلز من انستجرام")
        return
    if not DB:
        await update.message.reply_text("قاعدة البيانات لسه متبنتش، شغل build_db.py الاول")
        return

    msg = await update.message.reply_text("جاري البحث بالبصمة...")
    audio_file = None
    try:
        for old in glob.glob("reel_audio.*"):
            os.remove(old)
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': 'reel_audio.%(ext)s',
            'quiet': True,
            'noplaylist': True,
            'ffmpeg_location': FFMPEG,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(text, download=True)
            audio_file = ydl.prepare_filename(info)
        if not os.path.exists(audio_file):
            files = glob.glob("reel_audio.*")
            if not files:
                raise Exception("الملف منزلش")
            audio_file = files[0]
        new_fps = get_fingerprint_sets(audio_file)
    except Exception as e:
        await msg.edit_text(f"مقدرتش احمل الريلز او اطلع البصمة: {e}")
        return
    finally:
        if audio_file and os.path.exists(audio_file):
            os.remove(audio_file)

    await reply_result(msg, new_fps)

async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg_obj = update.message
    caption = (msg_obj.caption or "").strip()

    if update.effective_chat.type != "private":
        mention = f"@{context.bot.username}".lower()
        if mention not in caption.lower():
            return

    media = msg_obj.video or msg_obj.audio or msg_obj.voice or msg_obj.document
    if not media:
        return
    if not DB:
        await msg_obj.reply_text("قاعدة البيانات لسه متبنتش، شغل build_db.py الاول")
        return

    msg = await msg_obj.reply_text("جاري البحث بالبصمة...")
    audio_file = "reel_audio.mp4"
    try:
        tg_file = await context.bot.get_file(media.file_id)
        await tg_file.download_to_drive(audio_file)
        new_fps = get_fingerprint_sets(audio_file)
    except Exception as e:
        await msg.edit_text(f"مقدرتش اطلع البصمة من الفيديو: {e}")
        return
    finally:
        if os.path.exists(audio_file):
            os.remove(audio_file)

    await reply_result(msg, new_fps)

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_handler(MessageHandler(filters.VIDEO | filters.AUDIO | filters.VOICE | filters.Document.ALL, handle_media))
    print("Bot is running...", flush=True)
    app.run_polling()

if __name__ == "__main__":
    main()
