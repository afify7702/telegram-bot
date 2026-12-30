"""Aggregate usage counter: hashed user id + date only, no content."""
import hashlib, json, os
from datetime import datetime
from zoneinfo import ZoneInfo
BASE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "usage.jsonl")
def record(bot, msg):
    try:
        uid = str((msg.get("from") or {}).get("id") or "")
        if not uid: return
        row = {"b": bot, "d": datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat(),
               "u": hashlib.sha256(uid.encode()).hexdigest()[:16]}
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:
        pass
