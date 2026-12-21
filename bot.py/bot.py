import os, uuid, yt_dlp, requests, re, base64, subprocess, sqlite3
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

TOKEN = os.getenv("TELEGRAM_TOKEN")
GEMINI_KEY = os.getenv("GEMINI_API_KEY")

# ===== قاعدة البيانات =====
con = sqlite3.connect("bot.db", check_same_thread=False)
cur = con.cursor()
cur.execute("CREATE TABLE IF NOT EXISTS quran (surah TEXT, text TEXT)")
cur.execute("CREATE TABLE IF NOT EXISTS recitations (surah TEXT PRIMARY KEY, link TEXT)")
con.commit()

def preload():
    # خزن القرآن لو فاضي
    if cur.execute("SELECT COUNT(*) FROM quran").fetchone()[0] == 0:
        print("بخزن القرآن...")
        try:
            r = requests.get("https://api.alquran.cloud/v1/quran/quran-uthmani", timeout=60).json()
            for s in r['data']['surahs']:
                for a in s['ayahs']:
                    cur.execute("INSERT INTO quran VALUES (?,?)", (s['name'], a['text']))
            con.commit()
        except Exception as e:
            print(f"مشكلة في تخزين القرآن: {e}")
    #
