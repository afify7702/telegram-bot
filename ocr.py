#!/usr/bin/env python3
"""OCR for thumbnails / video frames (Arabic title cards on reels).

Engine: tesseract (ara+eng) when installed; otherwise returns ""
gracefully — OCR is supporting evidence, never a hard dependency.
Frames: ffmpeg extracts stills; PIL upscales + binarizes for OCR.
"""
import os
import shutil
import subprocess
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))


# reuse Ahmed bot's RapidOCR venv (same machine); Basil tesseract
# extraction under thikra/telegram-bot/ocr is the fallback engine
OCR_PY = os.environ.get("OCR_PY", "")  # optional RapidOCR venv python
OCR_RUN = os.path.join(BASE, "ocr_run.py")


def engine():
    if os.path.exists(OCR_PY):
        return "rapidocr-ar"
    if shutil.which("tesseract"):
        try:
            out = subprocess.check_output(["tesseract", "--list-langs"],
                                          timeout=10,
                                          stderr=subprocess.STDOUT).decode()
            langs = [l.strip() for l in out.splitlines()[1:] if l.strip()]
            if "ara" in langs:
                return "tesseract-ara"
            return "tesseract"
        except Exception:
            return "tesseract"
    return None


def _prep(src, dst):
    """Upscale small images, grayscale + autocontrast for OCR."""
    try:
        from PIL import Image, ImageOps
        im = Image.open(src).convert("L")
        if im.width < 1200:
            scale = 1200 / max(1, im.width)
            im = im.resize((1200, int(im.height * scale)))
        im = ImageOps.autocontrast(im)
        im.save(dst)
        return dst
    except Exception:
        return src


def ocr_images(paths):
    """Batch OCR (one model load). Returns list of texts."""
    paths = [p for p in paths if p and os.path.exists(p)]
    if not paths:
        return []
    if engine() == "rapidocr-ar":
        try:
            import json as _json
            out = subprocess.check_output(
                [OCR_PY, OCR_RUN] + paths,
                timeout=180, stderr=subprocess.DEVNULL)
            return _json.loads(out.decode("utf-8", "ignore")
                               .strip().splitlines()[-1])
        except Exception as e:
            print("rapidocr failed:", type(e).__name__, flush=True)
            return [""] * len(paths)
    return [ocr_image(p) for p in paths]


def ocr_image(path):
    eng = engine()
    if not eng or not path or not os.path.exists(path):
        return ""
    if eng == "rapidocr-ar":
        res = ocr_images([path])
        return res[0] if res else ""
    lang = "ara+eng" if eng == "tesseract-ara" else "eng"
    texts = []
    os.makedirs(os.path.join(BASE, "tmp"), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="ocr-", dir=os.path.join(BASE, "tmp"))
    try:
        prepped = _prep(path, os.path.join(tmp, "prep.png"))
        for psm in ("6", "11"):
            try:
                out = subprocess.check_output(
                    ["tesseract", prepped, "stdout", "-l", lang,
                     "--psm", psm], timeout=60,
                    stderr=subprocess.DEVNULL).decode("utf-8", "ignore")
                if out.strip():
                    texts.append(out.strip())
            except Exception:
                pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # dedupe lines across psm modes
    seen, lines = set(), []
    for t in texts:
        for line in t.splitlines():
            line = line.strip()
            if len(line) > 2 and line not in seen:
                seen.add(line)
                lines.append(line)
    return " ".join(lines)


def ocr_url(url):
    if not url or not engine():
        return ""
    import urllib.request
    os.makedirs(os.path.join(BASE, "tmp"), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="ocr-", dir=os.path.join(BASE, "tmp"))
    try:
        path = os.path.join(tmp, "thumb.jpg")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r, open(path, "wb") as f:
            f.write(r.read(5_000_000))
        return ocr_image(path)
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ocr_frames(video_path, duration=None):
    """OCR text from up to 3 frames (start/middle/end) of a clip file.
    Returns '' for audio-only files or when no OCR engine exists."""
    if not engine() or not video_path or not os.path.exists(video_path):
        return ""
    # does the file have a video stream?
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0",
             video_path], timeout=20).decode()
        if "video" not in out:
            return ""
    except Exception:
        return ""
    if not duration:
        try:
            out = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries",
                 "format=duration", "-of", "csv=p=0", video_path],
                timeout=20).decode().strip()
            duration = float(out)
        except Exception:
            duration = 60
    os.makedirs(os.path.join(BASE, "tmp"), exist_ok=True)
    os.makedirs(os.path.join(BASE, "tmp"), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="ocr-", dir=os.path.join(BASE, "tmp"))
    texts = []
    try:
        for frac in (0.08, 0.5, 0.9):
            frame = os.path.join(tmp, f"f{int(frac*100)}.jpg")
            try:
                subprocess.check_call(
                    ["ffmpeg", "-v", "error", "-nostdin", "-y",
                     "-ss", str(max(0.5, duration * frac)), "-i", video_path,
                     "-frames:v", "1", "-q:v", "3", frame], timeout=30)
                if os.path.exists(frame) and os.path.getsize(frame) > 100:
                    texts.append(frame)
            except Exception:
                pass
        # OCR while frames still exist (Ahmed copy deleted tmp first)
        frame_texts = ocr_images(texts) if texts else []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    seen, words = set(), []
    for w in " ".join(frame_texts).split():
        if w not in seen:
            seen.add(w)
            words.append(w)
    return " ".join(words)
