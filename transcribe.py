#!/usr/bin/env python3
"""Transcribe first ~200s (a full short) with faster-whisper."""
import os
import subprocess
import sys
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE, "whisper-model")


def main(path):
    os.makedirs(os.path.join(BASE,"tmp"),exist_ok=True)
    fd,wav=tempfile.mkstemp(suffix=".wav",dir=os.path.join(BASE,"tmp")); os.close(fd)
    try:
        subprocess.check_call(
            ["ffmpeg", "-v", "error", "-nostdin", "-y", "-t", "200", "-i", path,
             "-ac", "1", "-ar", "16000", wav], timeout=60)
        import wave
        import numpy as np
        with wave.open(wav) as w:
            audio = np.frombuffer(w.readframes(w.getnframes()),
                                  dtype=np.int16).astype(np.float32) / 32768.0
        from faster_whisper import WhisperModel
        # base model: small took >174s (timeout, empty transcript)
        # on a 58s clip on this 1.5-CPU VM while base took 2.8s with
        # a usable transcript (kQF5DfvBmHY, 2026-12-28)
        _mp = os.path.join(MODEL_DIR, "base")
        model = WhisperModel(_mp if os.path.isdir(_mp) else "base",
                             device="cpu", compute_type="int8",
                             cpu_threads=2)
        # vad_filter=True A/B-tested better on a real recitation clip
        # (exact phrases preserved); an initial_prompt degraded it
        segments, _ = model.transcribe(
            audio, language="ar", beam_size=5, vad_filter=True,
            condition_on_previous_text=False)
        print(" ".join(s.text.strip() for s in segments))
    finally:
        if os.path.exists(wav):
            os.remove(wav)


if __name__ == "__main__":
    main(sys.argv[1])
