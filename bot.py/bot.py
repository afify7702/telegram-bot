import os
import re
import json
import time
import math
import base64
import shutil
import asyncio
import tempfile
import subprocess
import urllib.request

import yt_dlp
import numpy as np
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

TOKEN = os.getenv("BOT_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip()
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
SESSION_CACHE = {"value": TG_SESSION}

QUERY_SECONDS = 30          # how much of the clip we fingerprint
INDEX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.npz")

USERS_FILE = "/data/users.json" if os.path.isdir("/data") else "users.json"
CACHE_FILE = "/data/cache.json" if os.path.isdir("/data") else "cache.json"
try:
    with open(USERS_FILE, encoding="utf-8") as f:
        USERS = set(json.load(f))
except Exception:
    USERS = set()
try:
    with open(CACHE_FILE, encoding="utf-8") as f:
        CACHE = json.load(f)
except Exception:
    CACHE = {}

SURAHS = ["الفاتحة","البقرة","آل عمران","النساء","المائدة","الأنعام","الأعراف","الأنفال","التوبة","يونس","هود","يوسف","الرعد","إبراهيم","الحجر","النحل","الإسراء","الكهف","مريم","طه","الأنبياء","الحج","المؤمنون","النور","الفرقان","الشعراء","النمل","القصص","العنكبوت","الروم","لقمان","السجدة","الأحزاب","سبأ","فاطر","يس","الصافات","ص","الزمر","غافر","فصلت","الشورى","الزخرف","الدخان","الجاثية","الأحقاف","محمد","الفتح","الحجرات","ق","الذاريات","الطور","النجم","القمر","الرحمن","الواقعة","الحديد","المجادلة","الحشر","الممتحنة","الصف","الجمعة","المنافقون","التغابن","الطلاق","التحريم","الملك","القلم","الحاقة","المعارج","نوح","الجن","المزمل","المدثر","القيامة","الإنسان","المرسلات","النبأ","النازعات","عبس","التكوير","الانفطار","المطففين","الانشقاق","البروج","الطارق","الأعلى","الغاشية","الفجر","البلد","الشمس","الليل","الضحى","الشرح","التين","العلق","القدر","البينة","الزلزلة","العاديات","القارعة","التكاثر","العصر","الهمزة","الفيل","قريش","الماعون","الكوثر","الكافرون","النصر","المسد","الإخلاص","الفلق","الناس"]

def clean_ar(t):
    t = re.sub(r"[ًٌٍَُِّْٰـ]", "", t or "")
    t = re.sub(r"[أإآ]", "ا", t)
    return t.replace("ة", "ه").replace("ى", "ي")

def surah_of(text):
    ct = clean_ar(text)
    found = ""
    for name in SURAHS:
        if clean_ar(name) in ct and len(name) > len(found):
            found = name
    return found

def detect_surah(src):
    """Ask Gemini which surah this clip is. Returns '' when unavailable."""
    if not GEMINI_KEY or not src:
        print("Verse check skipped: no GEMINI_API_KEY", flush=True)
        return ""
    try:
        clip = os.path.join(os.path.dirname(src), "verse.mp3")
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", src, "-t", "20",
                        "-ac", "1", "-ar", "16000", "-b:a", "32k", clip],
                       check=True, timeout=40)
        with open(clip, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        body = json.dumps({"contents": [{"parts": [
            {"text": "اسمع التلاوة وحدد اسم السورة فقط، كلمة أو كلمتين، من غير أي شرح. لو مش متأكد اكتب: مش عارف"},
            {"inline_data": {"mime_type": "audio/mp3", "data": b64}},
        ]}]}).encode()
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
            % (GEMINI_MODEL, GEMINI_KEY),
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        surah = surah_of(text)
        print("Verse check:", text.strip(), "->", surah, flush=True)
        return surah
    except Exception as e:
        print("Verse check failed:", e, flush=True)
        return ""

def remember(update):
    if update.effective_user:
        uid = update.effective_user.id
        if uid not in USERS:
            USERS.add(uid)
            try:
                with open(USERS_FILE, "w", encoding="utf-8") as f:
                    json.dump(sorted(USERS), f)
            except Exception as e:
                print("Users save failed:", e, flush=True)

def cache_put(key, result):
    if not key or not result:
        return
    CACHE[key] = list(result)
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(CACHE, f, ensure_ascii=False)
    except Exception as e:
        print("Cache save failed:", e, flush=True)


# ============================================================================
# landmark fingerprint engine (fp_index, inlined)
# ============================================================================

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fp_index.py -- standalone landmark audio fingerprint index (Shazam style).

Identifies a short clip against a database of longer recordings by hashing
spectral landmarks ("peaks") and voting on time-aligned hash matches.

Dependencies: python3 + numpy only.  Anything ffmpeg can decode is read by
shelling out to the ffmpeg binary; there is no librosa/scipy requirement.

Typical use
-----------
    import fp_index

    idx = fp_index.FingerprintIndex.load("index.npz")     # once, at startup
    audio = fp_index.load_audio("clip.wav", max_seconds=30)
    for c in idx.query(audio, top_k=3):
        ok = (c.aligned_count >= fp_index.ACCEPT_MIN_ALIGNED and
              c.margin_over_second >= fp_index.ACCEPT_MIN_MARGIN)
        print(c.video_id, c.aligned_count, c.offset, round(c.margin_over_second, 2), ok)
"""

import json
import os
import subprocess

import numpy as np

# ============================================================================
# TUNABLE THRESHOLDS -- everything you are likely to want to change lives here
# ============================================================================

# ---- the acceptance rule (used by the bot's fast path) ---------------------
# ACCEPT_MIN_ALIGNED: how many hashes must agree on one (video, time offset)
#   bin.  Raise it -> fewer false positives, more "not found" on genuinely
#   short/noisy clips.  Lower it -> catches weaker clips, admits more junk.
#   This is an absolute count, so it is calibrated for a ~30 s query; a 10 s
#   query produces roughly a third of the votes.
ACCEPT_MIN_ALIGNED = 30
# ACCEPT_MIN_MARGIN: how far the winner must lead the best *other* recording,
#   as a ratio (winner_count / runner_up_count).  Raise it -> the winner must
#   be unambiguous, which is what kills "99% match" false positives; lower it
#   -> more matches when several recitations share a passage (same surah read
#   by different reciters).  1.0 accepts any winner at all.
ACCEPT_MIN_MARGIN = 3.0

# ---- analysis --------------------------------------------------------------
SAMPLE_RATE = 16000     # Hz, mono. Everything (index and query) uses this.
N_FFT = 1024            # 64 ms window
HOP = 256               # 16 ms per frame

# ---- peak picking ----------------------------------------------------------
PEAK_TIME_RADIUS = 16   # frames; local max over +/-256 ms
PEAK_FREQ_RADIUS = 8    # bins;  local max over +/-125 Hz
PEAK_BAND_COUNT = 6     # log-spaced bands, each with its own amplitude floor
PEAK_BAND_DB = 22.0     # a peak must be within this many dB of its band's max
PEAK_MIN_DB = -80.0     # absolute floor (audio is normalised to peak 1.0)
MAX_PEAKS_PER_SEC = 45  # cap on kept peaks, per band, per second

# ---- hashing / pairing -----------------------------------------------------
FAN_OUT = 8             # peaks each landmark is paired with
MIN_DT = 1              # frames ahead (16 ms)
MAX_DT = 60             # frames ahead (~0.96 s)
FREQ_ZONE_BINS = 96     # pairing only within +/-1500 Hz (keeps hashes specific)

# ---- index storage ---------------------------------------------------------
INDEX_VERSION = 1
_KEY_BITS = 21                       # offset bits per video id in the vote key
_KEY_SPAN = 1 << _KEY_BITS
_KEY_OFFSET = 1 << (_KEY_BITS - 1)   # +/- 1,048,576 frames = +/- 4.6 hours

# ============================================================================
# audio loading
# ============================================================================


FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "ffmpeg")


def load_audio(path, max_seconds=None, start_seconds=0.0, sr=SAMPLE_RATE):
    """Decode any ffmpeg-readable file to float32 mono at `sr` Hz.

    max_seconds / start_seconds let you grab only the head of a long file
    without decoding all of it.
    """
    cmd = [FFMPEG_BIN, "-nostdin", "-loglevel", "error", "-threads", "1"]
    if start_seconds:
        cmd += ["-ss", "%.3f" % float(start_seconds)]
    cmd += ["-i", str(path)]
    if max_seconds:
        cmd += ["-t", "%.3f" % float(max_seconds)]
    cmd += ["-vn", "-ac", "1", "-ar", str(int(sr)), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(
            "ffmpeg failed on %s: %s" % (path, proc.stderr.decode("utf-8", "replace")[-800:])
        )
    y = np.frombuffer(proc.stdout, dtype="<f4")
    return np.ascontiguousarray(y, dtype=np.float32)


# ============================================================================
# spectrogram + peak picking
# ============================================================================


def _frame_signal(y, n_fft, hop):
    """(n_frames, n_fft) view of the signal, without scipy."""
    if y.shape[0] < n_fft:
        y = np.pad(y, (0, n_fft - y.shape[0]))
    n_frames = 1 + (y.shape[0] - n_fft) // hop
    try:  # numpy >= 1.20
        frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop][:n_frames]
    except AttributeError:  # very old numpy
        s0, s1 = y.strides
        frames = np.lib.stride_tricks.as_strided(
            y, shape=(n_frames, n_fft), strides=(s1 * hop, s1), writeable=False
        )
    return frames


def spectrogram_db(y, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    """Log-magnitude spectrogram, shape (n_freq_bins, n_frames), peak-normalised."""
    y = np.asarray(y, dtype=np.float32)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 0:
        y = y / peak
    window = np.hanning(n_fft).astype(np.float32)
    frames = _frame_signal(y, n_fft, hop) * window
    spec = np.abs(np.fft.rfft(frames, axis=1))
    db = 20.0 * np.log10(spec + 1e-10)
    return np.ascontiguousarray(db.T.astype(np.float32))


def _max_filter_axis(a, radius, axis):
    """Separable sliding maximum along one axis (rectangular window)."""
    if radius <= 0:
        return a
    n = a.shape[axis]
    pad = [(0, 0)] * a.ndim
    pad[axis] = (radius, radius)
    p = np.pad(a, pad, mode="constant", constant_values=-np.inf)
    out = a.copy()
    for r in range(1, radius + 1):
        s1 = [slice(None)] * a.ndim
        s2 = [slice(None)] * a.ndim
        s1[axis] = slice(radius - r, radius - r + n)
        s2[axis] = slice(radius + r, radius + r + n)
        out = np.maximum(out, np.maximum(p[tuple(s1)], p[tuple(s2)]))
    return out


def _band_index(n_freq_bins, sr, n_fft, bands=PEAK_BAND_COUNT):
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)[:n_freq_bins]
    lo, hi = 100.0, min(7800.0, sr / 2.0 * 0.98)
    edges = np.geomspace(lo, hi, bands + 1)
    idx = np.searchsorted(edges, freqs, side="right") - 1
    return np.clip(idx, 0, bands - 1)


def find_peaks(db, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    """Return (freq_bins, frames) of spectral landmarks, sorted by frame."""
    if db.shape[1] == 0:
        return np.zeros(0, np.int32), np.zeros(0, np.int32)

    band = _band_index(db.shape[0], sr, n_fft)

    # per-band amplitude floor, relative to that band's loudest point
    thr = np.full(db.shape[0], -np.inf, dtype=np.float32)
    for b in range(PEAK_BAND_COUNT):
        m = band == b
        if not m.any():
            continue
        thr[m] = float(db[m].max()) - PEAK_BAND_DB

    local_max = _max_filter_axis(db, PEAK_FREQ_RADIUS, 0)
    local_max = _max_filter_axis(local_max, PEAK_TIME_RADIUS, 1)
    mask = (db >= local_max) & (db > thr[:, None]) & (db > PEAK_MIN_DB)

    f_idx, t_idx = np.nonzero(mask)
    if f_idx.size == 0:
        return np.zeros(0, np.int32), np.zeros(0, np.int32)
    mags = db[f_idx, t_idx]

    # cap peaks per band per second, keeping the loudest
    seconds = max(db.shape[1] * hop / float(sr), 1e-6)
    limit = max(1, int(MAX_PEAKS_PER_SEC * seconds))
    keep = np.zeros(f_idx.shape[0], dtype=bool)
    fb = band[f_idx]
    for b in range(PEAK_BAND_COUNT):
        m = fb == b
        if not m.any():
            continue
        idx = np.nonzero(m)[0]
        if idx.size > limit:
            idx = idx[np.argsort(-mags[idx], kind="stable")[:limit]]
        keep[idx] = True

    f_idx = f_idx[keep].astype(np.int32)
    t_idx = t_idx[keep].astype(np.int32)
    order = np.argsort(t_idx, kind="stable")
    return f_idx[order], t_idx[order]


# ============================================================================
# landmark hashing
# ============================================================================


def hashes_from_peaks(f_idx, t_idx, fan_out=FAN_OUT, min_dt=MIN_DT,
                      max_dt=MAX_DT, freq_zone=FREQ_ZONE_BINS):
    """Pair each peak with peaks ahead of it; pack (f1, f2, dt) into uint64."""
    n = t_idx.shape[0]
    if n < 2:
        return np.zeros(0, np.uint64), np.zeros(0, np.uint32)

    t_idx = t_idx.astype(np.int64)
    f_idx = f_idx.astype(np.int64)

    out_h = []
    out_t = []
    for i in range(n):
        t1 = t_idx[i]
        lo = int(np.searchsorted(t_idx, t1 + min_dt, side="left"))
        hi = int(np.searchsorted(t_idx, t1 + max_dt, side="right"))
        if hi <= lo:
            continue
        f2 = f_idx[lo:hi]
        ok = np.abs(f2 - f_idx[i]) <= freq_zone
        if not ok.any():
            continue
        pos = np.nonzero(ok)[0][:fan_out] + lo
        dt = t_idx[pos] - t1
        h = (f_idx[i] & 1023) | ((f_idx[pos] & 1023) << 10) | ((dt & 63) << 20)
        out_h.append(h.astype(np.uint64))
        out_t.append(np.full(pos.shape[0], t1, dtype=np.uint32))

    if not out_h:
        return np.zeros(0, np.uint64), np.zeros(0, np.uint32)
    return np.concatenate(out_h), np.concatenate(out_t)


def fingerprint(audio, sr=SAMPLE_RATE, n_fft=N_FFT, hop=HOP):
    """audio -> (hashes uint64, frames uint32)."""
    db = spectrogram_db(audio, sr=sr, n_fft=n_fft, hop=hop)
    f_idx, t_idx = find_peaks(db, sr=sr, n_fft=n_fft, hop=hop)
    return hashes_from_peaks(f_idx, t_idx)


# ============================================================================
# index
# ============================================================================

from collections import namedtuple

Candidate = namedtuple("Candidate", ["video_id", "aligned_count", "offset", "margin_over_second"])


class FingerprintIndex(object):
    """Sorted hash array + parallel (video_id, time) arrays, queried by vote."""

    def __init__(self, hashes=None, video_ids=None, times=None,
                 video_keys=None, titles=None, sr=SAMPLE_RATE, hop=HOP, n_fft=N_FFT):
        self.hashes = np.asarray(hashes if hashes is not None else [], dtype=np.uint64)
        self.video_ids = np.asarray(video_ids if video_ids is not None else [], dtype=np.uint32)
        self.times = np.asarray(times if times is not None else [], dtype=np.uint32)
        self.video_keys = list(video_keys) if video_keys is not None else []
        self.titles = list(titles) if titles is not None else []
        self.sr = int(sr)
        self.hop = int(hop)
        self.n_fft = int(n_fft)
        self._sorted = bool(self.hashes.size == 0 or np.all(self.hashes[1:] >= self.hashes[:-1]))
        self._checked_size = -1

    # ---- construction ------------------------------------------------------
    def add_hashes(self, hashes, times, video_key, title=""):
        """Append pre-computed (hashes, frames) for one recording."""
        h = np.asarray(hashes, dtype=np.uint64)
        t = np.asarray(times, dtype=np.uint32)
        if h.size == 0:
            return 0
        if h.size != t.size:
            raise ValueError("hashes/times length mismatch")
        if video_key in self.video_keys:
            vid = self.video_keys.index(video_key)
        else:
            vid = len(self.video_keys)
            self.video_keys.append(str(video_key))
            self.titles.append(str(title or ""))
        self.hashes = np.concatenate([self.hashes, h])
        self.video_ids = np.concatenate([self.video_ids, np.full(h.size, vid, dtype=np.uint32)])
        self.times = np.concatenate([self.times, t])
        self._sorted = False
        self._checked_size = -1
        return int(h.size)

    def add_audio(self, audio, video_key, title=""):
        """Fingerprint one recording and append it. Returns hashes added."""
        h, t = fingerprint(audio, sr=self.sr, n_fft=self.n_fft, hop=self.hop)
        return self.add_hashes(h, t, video_key, title=title)

    def add_file(self, path, video_key=None, title="", max_seconds=None):
        key = video_key if video_key is not None else os.path.basename(str(path))
        audio = load_audio(path, max_seconds=max_seconds, sr=self.sr)
        return self.add_audio(audio, key, title=title)

    def _ensure_sorted(self):
        """Cheap self-heal: a caller that edited the arrays by hand still queries right."""
        if self._sorted and self._checked_size == self.hashes.size:
            return self
        if self.hashes.size > 1 and not np.all(self.hashes[1:] >= self.hashes[:-1]):
            self._sorted = False
        if not self._sorted:
            self.finalize()
        self._checked_size = self.hashes.size
        return self

    def finalize(self):
        if not self._sorted:
            order = np.argsort(self.hashes, kind="stable")
            self.hashes = self.hashes[order]
            self.video_ids = self.video_ids[order]
            self.times = self.times[order]
            self._sorted = True
        self._checked_size = self.hashes.size
        return self

    def merge(self, other):
        """Absorb another index, remapping its video ids."""
        if other is None or other.hashes.size == 0:
            return self
        remap = {}
        for i, key in enumerate(other.video_keys):
            if key in self.video_keys:
                remap[i] = self.video_keys.index(key)
            else:
                remap[i] = len(self.video_keys)
                self.video_keys.append(key)
                self.titles.append(other.titles[i] if i < len(other.titles) else "")
        lut = np.array([remap[i] for i in range(len(other.video_keys))], dtype=np.uint32)
        self.hashes = np.concatenate([self.hashes, other.hashes])
        self.video_ids = np.concatenate([self.video_ids, lut[other.video_ids.astype(np.int64)]])
        self.times = np.concatenate([self.times, other.times])
        self._sorted = False
        self._checked_size = -1
        return self

    @classmethod
    def build_from_files(cls, paths, video_keys=None, titles=None,
                         max_seconds=None, progress=True):
        idx = cls()
        paths = list(paths)
        for i, p in enumerate(paths):
            key = None
            if video_keys is not None:
                key = video_keys[i] if i < len(video_keys) else None
            title = titles[i] if titles is not None and i < len(titles) else ""
            n = idx.add_file(p, video_key=key, title=title, max_seconds=max_seconds)
            if progress:
                print("[fp_index] %d/%d %s -> %d hashes" % (i + 1, len(paths), key or p, n))
        return idx.finalize()

    # ---- persistence -------------------------------------------------------
    def save(self, path):
        self._ensure_sorted()
        meta = json.dumps({"version": INDEX_VERSION, "sr": self.sr,
                           "hop": self.hop, "n_fft": self.n_fft})
        np.savez(
            path,
            hashes=self.hashes.astype(np.uint64),
            video_ids=self.video_ids.astype(np.uint32),
            times=self.times.astype(np.uint32),
            video_keys=np.array(self.video_keys, dtype="<U512"),
            titles=np.array(self.titles, dtype="<U512"),
            meta=np.array([meta]),
        )
        return path

    @classmethod
    def load(cls, path):
        d = np.load(path, allow_pickle=False)
        meta = json.loads(str(d["meta"][0]))
        return cls(
            hashes=d["hashes"],
            video_ids=d["video_ids"],
            times=d["times"],
            video_keys=[str(x) for x in d["video_keys"]],
            titles=[str(x) for x in d["titles"]] if "titles" in d.files else [],
            sr=meta.get("sr", SAMPLE_RATE),
            hop=meta.get("hop", HOP),
            n_fft=meta.get("n_fft", N_FFT),
        )

    # ---- lookup ------------------------------------------------------------
    def __len__(self):
        return int(self.hashes.size)

    @property
    def n_videos(self):
        return len(self.video_keys)

    def query(self, audio, top_k=3, sr=None):
        """Rank recordings against `audio`; returns list of Candidate, best first.

        Candidate.offset is the position (seconds) inside the database
        recording where the query appears; margin_over_second is
        winner_votes / runner_up_votes.
        """
        sr = self.sr if sr is None else sr
        if self.hashes.size == 0 or audio is None or len(audio) < self.n_fft:
            return []
        self._ensure_sorted()
        q_h, q_t = fingerprint(audio, sr=sr, n_fft=self.n_fft, hop=self.hop)
        if q_h.size == 0:
            return []

        left = np.searchsorted(self.hashes, q_h, side="left")
        right = np.searchsorted(self.hashes, q_h, side="right")
        counts = right - left
        total = int(counts.sum())
        if total == 0:
            return []

        q_idx = np.repeat(np.arange(q_h.shape[0], dtype=np.int64), counts)
        starts = np.repeat(left.astype(np.int64), counts)
        offsets = np.arange(total, dtype=np.int64) - np.repeat(np.cumsum(counts) - counts, counts)
        rows = starts + offsets

        db_t = self.times[rows].astype(np.int64)
        vid = self.video_ids[rows].astype(np.int64)
        delta = q_t[q_idx].astype(np.int64) - db_t

        # keep the vote key inside one video slot (guards recordings > 4.6 h)
        keep = (delta > -_KEY_OFFSET) & (delta < _KEY_OFFSET)
        if not keep.all():
            vid, delta = vid[keep], delta[keep]
            if vid.size == 0:
                return []

        key = vid * _KEY_SPAN + (delta + _KEY_OFFSET)
        uniq, cnt = np.unique(key, return_counts=True)

        bins_vid = uniq >> _KEY_BITS
        bins_delta = (uniq & (_KEY_SPAN - 1)) - _KEY_OFFSET

        order = np.lexsort((-cnt, bins_vid))
        sv = bins_vid[order]
        first = np.ones(sv.shape[0], dtype=bool)
        first[1:] = sv[1:] != sv[:-1]
        best = order[first]                      # one best bin per video
        best = best[np.argsort(-cnt[best], kind="stable")]

        out = []
        for rank, b in enumerate(best[:max(1, int(top_k))]):
            if rank == 0:
                second = int(cnt[best[1]]) if best.shape[0] > 1 else 0
            else:
                second = int(cnt[best[0]])
            vid_id = int(bins_vid[b])
            key_str = self.video_keys[vid_id] if vid_id < len(self.video_keys) else str(vid_id)
            out.append(Candidate(
                video_id=key_str,
                aligned_count=int(cnt[b]),
                offset=round(float(-bins_delta[b]) * self.hop / float(sr), 3),
                margin_over_second=round(float(cnt[b]) / float(max(second, 1)), 3),
            ))
        return out

    def query_file(self, path, top_k=3, max_seconds=30, start_seconds=0.0):
        audio = load_audio(path, max_seconds=max_seconds,
                           start_seconds=start_seconds, sr=self.sr)
        return self.query(audio, top_k=top_k)

    def accepts(self, cand):
        """Apply the two acceptance thresholds to one Candidate."""
        return (cand.aligned_count >= ACCEPT_MIN_ALIGNED
                and cand.margin_over_second >= ACCEPT_MIN_MARGIN)

    def title_of(self, video_key):
        try:
            i = self.video_keys.index(video_key)
        except ValueError:
            return ""
        return self.titles[i] if i < len(self.titles) else ""


__all__ = [
    "FingerprintIndex", "Candidate", "fingerprint", "load_audio", "spectrogram_db",
    "find_peaks", "hashes_from_peaks",
    "ACCEPT_MIN_ALIGNED", "ACCEPT_MIN_MARGIN", "SAMPLE_RATE", "N_FFT", "HOP",
]


# the bot's own ffmpeg resolution wins over the engine default
FFMPEG_BIN = FFMPEG

# ============================================================================
# index builder  (python3 bot.py --build)
# ============================================================================

import argparse
import sys

DEFAULT_DB = "fingerprints.json"
DEFAULT_OUT = "index.npz"
DEFAULT_SECONDS = 60      # only the head of each recording is downloaded
SAVE_EVERY = 5            # write index.npz after this many new items
YTDLP = "yt-dlp"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def normalize_link(link):
    """Stable identity for a link, so http/https, youtu.be and ?t= all match."""
    s = str(link or "").strip()
    if not s:
        return ""
    s = s.split("#")[0]
    base, _, query = s.partition("?")
    base = base.rstrip("/")
    low = base.lower()
    if "youtu.be/" in low:
        vid = base.rsplit("/", 1)[-1]
        if vid:
            return "https://www.youtube.com/watch?v=" + vid
    if "youtube.com" in low and "/shorts/" in low:
        vid = base.rsplit("/", 1)[-1]
        if vid:
            return "https://www.youtube.com/watch?v=" + vid
    keep = []
    for part in query.split("&"):
        if part.startswith("v=") or part.startswith("list="):
            keep.append(part)
    base = base.replace("http://", "https://")
    if base.startswith("https://youtube.com"):
        base = base.replace("https://youtube.com", "https://www.youtube.com")
    if base.startswith("https://m.youtube.com"):
        base = base.replace("https://m.youtube.com", "https://www.youtube.com")
    if keep:
        return base + "?" + "&".join(keep)
    return base


def is_youtube(link):
    low = str(link).lower()
    return "youtube.com" in low or "youtu.be" in low


def load_db(path):
    """Read fingerprints.json. Returns a list of dicts with link/title/channel."""
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    if isinstance(raw, dict):
        # some builds store {video_id: item} or {"items": [...]}
        if "items" in raw and isinstance(raw["items"], list):
            rows = raw["items"]
        else:
            rows = []
            for key, val in raw.items():
                if isinstance(val, dict):
                    val = dict(val)
                    val.setdefault("video_id", key)
                    rows.append(val)
    elif isinstance(raw, list):
        rows = raw
    else:
        raise SystemExit("fingerprints.json: unsupported top level type %r" % type(raw))

    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        link = row.get("youtube_link") or row.get("link") or row.get("url") or ""
        if isinstance(link, (list, tuple)):
            link = link[0] if link else ""
        items.append({
            "link": str(link).strip(),
            "title": str(row.get("title") or ""),
            "channel": str(row.get("channel") or ""),
            "video_id": str(row.get("video_id") or ""),
        })
    return items


def find_ffmpeg():
    """ffmpeg on PATH, else imageio-ffmpeg's bundled binary, else None."""
    p = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
    if p and os.path.exists(p):
        return p
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.exists(p):
            return p
    except Exception:
        pass
    return None


def ytdlp_command(url, workdir, seconds, ytdlp=YTDLP, cookies=None, ffmpeg=None):
    cmd = [
        ytdlp,
        "-f", "ba/worst",           # audio-only stream, smallest available
        "-S", "+size,+abr",         # ...and sort ascending by size, then bitrate
        "--no-playlist",
        "--no-warnings",
        "--no-progress",
        "--retries", "2",
        "--socket-timeout", "20",
        "-o", os.path.join(workdir, "%(id)s.%(ext)s"),
    ]
    if is_youtube(url):
        # download only the first N seconds instead of the whole video
        cmd += ["--download-sections", "*0-%d" % int(seconds)]
    if cookies:
        cmd += ["--cookies", cookies]
    if ffmpeg:
        cmd += ["--ffmpeg-location", ffmpeg]
    cmd.append(url)
    return cmd


def download_audio(url, workdir, seconds=DEFAULT_SECONDS, ytdlp=YTDLP,
                   cookies=None, timeout=300, ffmpeg=None):
    """Download the cheapest audio stream into workdir; return its path."""
    os.makedirs(workdir, exist_ok=True)
    cmd = ytdlp_command(url, workdir, seconds, ytdlp=ytdlp, cookies=cookies,
                        ffmpeg=ffmpeg)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)
    files = [os.path.join(workdir, f) for f in os.listdir(workdir)]
    files = [f for f in files if not f.endswith(".part") and os.path.isfile(f)]
    if proc.returncode != 0 or not files:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        tail = " | ".join(err[-3:]) if err else "no output"
        raise RuntimeError("yt-dlp failed: %s" % tail[:400])
    files.sort(key=os.path.getsize, reverse=True)
    return files[0]


def fingerprint_url(url, workdir, seconds=DEFAULT_SECONDS, ytdlp=YTDLP,
                    cookies=None, ffmpeg=None):
    """Download -> decode 16 kHz mono (head only) -> fingerprint."""
    path = download_audio(url, workdir, seconds=seconds, ytdlp=ytdlp,
                          cookies=cookies, ffmpeg=ffmpeg)
    audio = load_audio(path, max_seconds=seconds, sr=SAMPLE_RATE)
    if audio.size < SAMPLE_RATE:
        raise RuntimeError("decoded less than 1 s of audio")
    return fingerprint(audio)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def build_main(argv=None):
    ap = argparse.ArgumentParser(description="Build index.npz from fingerprints.json")
    ap.add_argument("--db", default=DEFAULT_DB, help="path to fingerprints.json")
    ap.add_argument("--out", default=DEFAULT_OUT, help="path to index.npz")
    ap.add_argument("--seconds", type=int, default=DEFAULT_SECONDS,
                    help="seconds of each recording to download/fingerprint")
    ap.add_argument("--limit", type=int, default=0, help="stop after N new items")
    ap.add_argument("--save-every", type=int, default=SAVE_EVERY)
    ap.add_argument("--ytdlp", default=YTDLP)
    ap.add_argument("--cookies", default=None, help="cookies.txt for yt-dlp")
    ap.add_argument("--tmpdir", default=None, help="where downloads go (default: temp)")
    ap.add_argument("--dry-run", action="store_true",
                    help="parse the DB and list what would be downloaded, then exit")
    args = ap.parse_args(argv)

    # ffmpeg: PATH first, then imageio-ffmpeg's bundled binary
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        FFMPEG_BIN = ffmpeg
        print("[build] ffmpeg: %s" % ffmpeg)
    else:
        print("[build] WARNING: no ffmpeg found; yt-dlp sections and decoding will fail")

    # cookies: --cookies, else a cookies.txt sitting next to the script
    if not args.cookies:
        for cand in ("cookies.txt", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")):
            if os.path.exists(cand):
                args.cookies = cand
                print("[build] cookies: %s" % cand)
                break

    # db: if fingerprints.json is missing but fingerprints.zip is there, unpack it
    if not os.path.exists(args.db):
        zpath = os.path.splitext(args.db)[0] + ".zip"
        if os.path.exists(zpath):
            import zipfile
            with zipfile.ZipFile(zpath) as z:
                name = [n for n in z.namelist() if n.endswith(".json")][0]
                with open(args.db, "wb") as out:
                    out.write(z.read(name))
            print("[build] unpacked %s -> %s" % (zpath, args.db))

    items = load_db(args.db)
    print("[build] %s: %d entries" % (args.db, len(items)))
    no_link = [i for i in items if not i["link"]]
    if no_link:
        print("[build] WARNING: %d entries have no youtube_link and cannot be indexed"
              % len(no_link))

    # de-duplicate on the normalised link, keep the first spelling
    seen = set()
    uniq = []
    for it in items:
        key = normalize_link(it["link"])
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    print("[build] %d unique links (%d duplicates/blank dropped)"
          % (len(uniq), len(items) - len(uniq)))

    if os.path.exists(args.out):
        idx = FingerprintIndex.load(args.out)
        print("[build] resuming: index.npz already holds %d hashes for %d recordings"
              % (len(idx), idx.n_videos))
    else:
        idx = FingerprintIndex()

    have = set(normalize_link(k) for k in idx.video_keys)
    todo = [it for it in uniq if normalize_link(it["link"]) not in have]
    print("[build] %d already indexed, %d to do" % (len(uniq) - len(todo), len(todo)))
    if args.limit:
        todo = todo[:args.limit]
        print("[build] --limit: doing %d this run" % len(todo))

    if args.dry_run:
        for it in todo[:20]:
            print("  would fetch %s  (%s)" % (it["link"], it["title"][:60]))
        if len(todo) > 20:
            print("  ... and %d more" % (len(todo) - 20))
        return 0

    tmp_root = args.tmpdir or tempfile.mkdtemp(prefix="fpbuild-")
    os.makedirs(tmp_root, exist_ok=True)
    failed = []
    added = 0

    def save():
        idx.finalize()
        idx.save(args.out)
        print("[build] saved %s: %d hashes, %d recordings"
              % (args.out, len(idx), idx.n_videos))

    try:
        for n, it in enumerate(todo, 1):
            link = it["link"]
            workdir = os.path.join(tmp_root, "item-%05d" % n)
            try:
                print("[build] %d/%d %s" % (n, len(todo), link))
                hashes, times = fingerprint_url(link, workdir, seconds=args.seconds,
                                                ytdlp=args.ytdlp, cookies=args.cookies,
                                                ffmpeg=ffmpeg)
                if hashes.size == 0:
                    raise RuntimeError("no landmarks found (silence or too short?)")
                idx.add_hashes(hashes, times, link, title=it["title"])
                added += 1
                print("[build]    -> %d hashes" % hashes.size)
            except Exception as exc:                      # keep going, record it
                failed.append((link, str(exc)[:300]))
                print("[build]    !! %s" % str(exc)[:300])
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
                if added and added % max(1, args.save_every) == 0:
                    save()
                    added = 0
    except KeyboardInterrupt:
        print("\n[build] interrupted -- saving what we have")
    finally:
        save()
        if not args.tmpdir:
            shutil.rmtree(tmp_root, ignore_errors=True)

    if failed:
        log = os.path.splitext(args.out)[0] + "_failed.txt"
        with open(log, "w", encoding="utf-8") as fh:
            for link, err in failed:
                fh.write("%s\t%s\n" % (link, err))
        print("[build] %d failures written to %s" % (len(failed), log))
    print("[build] done: %d hashes over %d recordings" % (len(idx), idx.n_videos))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# ============================================================================
# index (built once by build_index.py)
# ============================================================================

_IDX = None

def get_index():
    global _IDX
    if _IDX is None:
        if not os.path.exists(INDEX_PATH):
            raise RuntimeError("الفهرس لسه ما اتبناش على السيرفر (index.npz مش موجود)")
        t0 = time.time()
        _IDX = FingerprintIndex.load(INDEX_PATH)
        print("Index ready: %d hashes / %d recordings in %.2fs"
              % (len(_IDX), _IDX.n_videos, time.time() - t0), flush=True)
    return _IDX


# ============================================================================
# telegram download (one client for the whole file)
# ============================================================================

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
    """Stream the whole media object through a single client."""
    client = await tg_client()
    try:
        msg = await get_msg(client)
        if not msg or not msg.media:
            raise Exception("ملقيتش ميديا في الرسالة")
        total = msg.file.size if msg.file else 0
        print("Size MB:", round(total / 1000000, 1), flush=True)
        got = 0
        with open(out, "wb") as f:
            async for chunk in client.iter_download(msg.media, request_size=524288):
                f.write(chunk)
                got += len(chunk)
    finally:
        await client.disconnect()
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
    if not API_ID or not API_HASH:
        raise Exception("API_ID او API_HASH مش موجودين")
    print("Telegram message:", chat_id, message_id, flush=True)

    async def get_msg(client):
        entity = await client.get_entity(chat_id)
        msg = await client.get_messages(entity, ids=message_id)
        if not msg or not msg.media:
            raise Exception("ملقيتش فيديو في الرسالة")
        return msg

    return asyncio.run(tg_parallel(get_msg, out))


# ============================================================================
# youtube: cheapest audio only, first QUERY_SECONDS when possible
# ============================================================================

def _bun_path():
    p = os.path.abspath("bun-linux-x64-baseline/bun")
    return p if os.path.exists(p) else None


def _cookie_file(folder):
    ck = os.getenv("YT_COOKIES", "").replace("\\n", "\n").strip()
    if not ck:
        return None
    if os.path.exists(ck):
        return ck
    pattern = r"(#HttpOnly_)?(\.?[\w.-]+\.[a-z]{2,})\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)"
    lines = []
    for m in re.finditer(pattern, ck):
        lines.append((m.group(1) or "") + "\t".join(m.groups()[1:]))
    path = os.path.join(folder, "cookies.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n")
    print("Cookies ready:", len(lines), flush=True)
    return path


def _yt_opts(folder, sections):
    base = os.path.join(folder, "input")
    opts = {
        "format": "ba[abr<=64]/ba[abr<=96]/ba/worst",
        "outtmpl": base + ".%(ext)s",
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "ffmpeg_location": FFMPEG,
        "concurrent_fragment_downloads": 8,
    }
    bun = _bun_path()
    if bun:
        opts["js_runtimes"] = {"bun": {"path": bun}}
    cookie = _cookie_file(folder)
    if cookie:
        opts["cookiefile"] = cookie
    if sections:
        opts["download_ranges"] = lambda info, ydl=None: [
            {"start_time": 0, "end_time": QUERY_SECONDS}]
    return opts


def download(url, folder):
    """Return a local audio file: 30 s of the cheapest stream when possible."""
    if "t.me/" in url:
        return tg_download(url, os.path.join(folder, "input.mp4"))
    import glob
    try:
        with yt_dlp.YoutubeDL(_yt_opts(folder, True)) as ydl:
            ydl.download([url])
    except Exception as e:
        print("Section download failed, full audio fallback:", e, flush=True)
        with yt_dlp.YoutubeDL(_yt_opts(folder, False)) as ydl:
            ydl.download([url])
    files = [p for p in glob.glob(os.path.join(folder, "input.*")) if os.path.getsize(p) > 5000]
    if not files:
        raise Exception("الملف منزلش")
    print("Downloaded:", os.path.basename(max(files, key=os.path.getsize)), flush=True)
    return max(files, key=os.path.getsize)


# ============================================================================
# matching
# ============================================================================

def confidence_percent(votes, margin):
    """Honest confidence: 0 when there is no evidence, ~72 at the threshold."""
    if votes <= 0:
        return 0.0
    base = 60.0 + 40.0 * (1.0 - math.exp(-votes / 80.0))
    factor = min(1.0, max(0.0, margin) / 3.0)
    return round(min(99.9, base * (0.85 + 0.15 * factor)), 2)


def match_audio(path):
    """Fingerprint the head of the file and rank the index. No scan, no MFCC."""
    idx = get_index()
    audio = load_audio(path, max_seconds=QUERY_SECONDS)
    if audio.size < SAMPLE_RATE * 3:
        raise Exception("الصوت قصير اوي")
    cands = idx.query(audio, top_k=3)
    if not cands:
        return {"link": "", "title": "", "votes": 0, "margin": 0.0,
                "percent": 0.0, "cands": [], "surah": ""}
    best = cands[0]
    result = {
        "link": best.video_id,
        "title": idx.title_of(best.video_id) or "",
        "votes": int(best.aligned_count),
        "margin": float(best.margin_over_second),
        "percent": confidence_percent(best.aligned_count, best.margin_over_second),
        "cands": [{"link": c.video_id, "title": idx.title_of(c.video_id) or "",
                   "votes": int(c.aligned_count), "margin": float(c.margin_over_second)}
                  for c in cands],
        "surah": "",
    }
    if best.aligned_count < ACCEPT_MIN_ALIGNED or best.margin_over_second < ACCEPT_MIN_MARGIN:
        # not settled by the fingerprint: let the surah check pick, if it can
        surah = detect_surah(path)
        result["surah"] = surah
        if surah:
            for c in result["cands"]:
                if surah_of(c["title"]) == surah:
                    result["link"] = c["link"]
                    result["title"] = c["title"]
                    result["votes"] = c["votes"]
                    result["margin"] = c["margin"]
                    result["percent"] = 85.0
                    print("Verse settled it:", c["title"], flush=True)
                    return result
        result["link"] = ""
        result["title"] = ""
    return result


def process_file(src, folder):
    t0 = time.time()
    result = match_audio(src)
    print("Time match:", round(time.time() - t0, 2), flush=True)
    return result


def process(url):
    with tempfile.TemporaryDirectory() as folder:
        t0 = time.time()
        src = download(url, folder)
        print("Time download:", round(time.time() - t0, 1), flush=True)
        return process_file(src, folder)


# ============================================================================
# replies
# ============================================================================

async def reply_result(update, result):
    msg = update.effective_message
    if not msg:
        return
    if result.get("link"):
        extra = ""
        if result.get("surah"):
            extra = "\n(تأكيد السورة: سورة %s)" % result["surah"]
        await msg.reply_text(
            "لقيتها ✅\n%s\nنسبة الثقة: %.2f%%%s\n%s"
            % (result.get("title", ""), result.get("percent", 0.0), extra, result["link"]))
        return
    cands = result.get("cands") or []
    if not cands:
        await msg.reply_text("لم أجد هذه التلاوة في قناة الشيخ ❌")
        return
    lines = ["مش متأكد من التلاوة. أقرب الاحتمالات:"]
    for c in cands[:3]:
        lines.append("- %s\n  %s  (%d صوت)" % (c["title"] or c["link"], c["link"], c["votes"]))
    await msg.reply_text("\n".join(lines))


def cached_ok(result):
    return bool(result) and result[0] and result[2] >= ACCEPT_MIN_ALIGNED


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg:
        return
    await msg.reply_text("أهلاً بك في بوت الشيخ محمد عبادة\nابعت لينك يوتيوب أو تيليجرام، أو ابعت الفيديو نفسه، وأنا أجيبلك لينكه الأصلي على يوتيوب.")


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    if not update.effective_user or update.effective_user.id != ADMIN_ID:
        return
    msg = update.effective_message
    if not msg:
        return
    try:
        idx = get_index()
        info = "الفهرس: %d بصمة / %d تلاوة" % (len(idx), idx.n_videos)
    except Exception:
        info = "الفهرس مش مبني"
    await msg.reply_text("عدد المستخدمين: %d\n%s" % (len(USERS), info))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg or not msg.text:
        return
    m = re.search(r"https?://\S+", msg.text.strip())
    if not m:
        await msg.reply_text("ابعت لينك أو فيديو.")
        return
    url = m.group(0)
    cache_key = "v3:" + url
    if cache_key in CACHE and cached_ok(CACHE[cache_key]):
        print("Cache hit:", url, flush=True)
        await reply_result(update, {"link": CACHE[cache_key][0], "title": CACHE[cache_key][1],
                                    "percent": CACHE[cache_key][4] if len(CACHE[cache_key]) > 4 else 0.0,
                                    "surah": "", "cands": []})
        return
    await msg.reply_text("جاري البحث... 🔍")
    try:
        result = await asyncio.to_thread(process, url)
        if result.get("link"):
            cache_put(cache_key, [result["link"], result["title"], result["votes"],
                                  result["margin"], result["percent"]])
        await reply_result(update, result)
    except Exception as e:
        print("Error:", e, flush=True)
        await msg.reply_text("حصلت مشكلة: " + str(e))


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remember(update)
    msg = update.effective_message
    if not msg:
        return
    media = msg.video or msg.document or msg.audio or msg.voice or msg.video_note
    if not media:
        return
    key = getattr(media, "file_unique_id", None)
    if key and key in CACHE and cached_ok(CACHE[key]):
        print("Cache hit:", key, flush=True)
        await reply_result(update, {"link": CACHE[key][0], "title": CACHE[key][1],
                                    "percent": CACHE[key][4] if len(CACHE[key]) > 4 else 0.0,
                                    "surah": "", "cands": []})
        return
    print("Received media MB:", round((getattr(media, "file_size", 0) or 0) / 1000000, 1), flush=True)
    await msg.reply_text("جاري البحث... 🔍")
    try:
        with tempfile.TemporaryDirectory() as folder:
            src = os.path.join(folder, "input.mp4")
            t0 = time.time()
            await asyncio.to_thread(tg_download_message, msg.chat_id, msg.message_id, src)
            print("Time download:", round(time.time() - t0, 1), flush=True)
            result = await asyncio.to_thread(process_file, src, folder)
        if key and result.get("link"):
            cache_put(key, [result["link"], result["title"], result["votes"],
                            result["margin"], result["percent"]])
        await reply_result(update, result)
    except Exception as e:
        print("Error:", e, flush=True)
        await msg.reply_text("حصلت مشكلة: " + str(e))


def run_bot():
    if not TOKEN:
        raise ValueError("BOT_TOKEN مش موجود")
    try:
        get_index()
    except Exception as e:
        print("INDEX NOT BUILT:", e, flush=True)
    app = Application.builder(
