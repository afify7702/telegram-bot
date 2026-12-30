#!/usr/bin/env python3
"""Scale layer: canonical link keys, persistent result cache (sqlite),
per-user rate limits, in-flight coalescing, fair heavy-job queue.

Millions of users will mostly send the same viral clips: cache hits and
coalesced duplicates never touch download/fingerprint/transcription.
"""
import hashlib, json, os, re, sqlite3, threading, time
import urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "result-cache.sqlite3")
_lock = threading.Lock()
_conn = None

def _db():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DB, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY,"
                      " payload TEXT, ts REAL, ttl REAL)")
        _conn.commit()
    return _conn

def canonical_key(url):
    u = (url or "").strip()
    m = re.search(r"(?:youtube\.com/(?:shorts/|watch\?v=|live/|embed/)|youtu\.be/)([\w-]{6,})", u)
    if m: return "yt:" + m.group(1)
    m = re.search(r"instagram\.com/(?:reel|p|tv)/([\w-]+)", u)
    if m: return "ig:" + m.group(1)
    m = re.search(r"tiktok\.com/.*?/video/(\d+)", u)
    if m: return "tt:" + m.group(1)
    m = re.search(r"facebook\.com/(?:reel/|watch/?\?v=|share/[rv]/|.*?/videos/)(\w+)", u)
    if m: return "fb:" + m.group(1)
    m = re.search(r"soundcloud\.com/([\w-]+/[\w-]+)", u)
    if m: return "sc:" + m.group(1)
    p = urllib.parse.urlparse(u)
    clean = urllib.parse.urlunparse((p.scheme, p.netloc.lower(),
                                     p.path.rstrip("/"), "", "", ""))
    return "url:" + hashlib.sha256(clean.encode()).hexdigest()[:32]

def cache_get(key):
    try:
        with _lock:
            row = _db().execute("SELECT payload,ts,ttl FROM cache WHERE k=?",
                                (key,)).fetchone()
        if row and time.time() - row[1] < row[2]:
            return json.loads(row[0])
    except Exception as e:
        print("cache get failed:", type(e).__name__, flush=True)
    return None

def cache_put(key, payload, ttl=30 * 86400):
    try:
        with _lock:
            c = _db()
            c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?,?)",
                      (key, json.dumps(payload, ensure_ascii=False),
                       time.time(), ttl))
            # bound growth: drop expired occasionally
            if int(time.time()) % 97 == 0:
                c.execute("DELETE FROM cache WHERE ts+ttl<?", (time.time(),))
            c.commit()
    except Exception as e:
        print("cache put failed:", type(e).__name__, flush=True)

def cache_delete(key):
    try:
        with _lock:
            _db().execute("DELETE FROM cache WHERE k=?", (key,))
            _db().commit()
    except Exception:
        pass


# ---- per-user token buckets (abuse / fairness) ----
_buckets = {}
_buckets_lock = threading.Lock()

def allow(chat_id, kind):
    """heavy: 6 links / 5 min burst 3; light: 40 / min burst 15."""
    cap, rate = (3.0, 6 / 300) if kind == "heavy" else (15.0, 40 / 60)
    now = time.time()
    with _buckets_lock:
        if len(_buckets) > 200_000:  # bound memory under flood
            _buckets.clear()
        b = _buckets.get((chat_id, kind), (cap, now))
        tokens = min(cap, b[0] + (now - b[1]) * rate)
        if tokens < 1:
            _buckets[(chat_id, kind)] = (tokens, now)
            return False
        _buckets[(chat_id, kind)] = (tokens - 1, now)
        return True

# ---- in-flight coalescing: same link, many users, one job ----
_inflight = {}
_inflight_lock = threading.Lock()

def coalesce_begin(key):
    """Returns (is_leader, event, holder). Followers wait on event then
    read holder['payload']."""
    with _inflight_lock:
        cur = _inflight.get(key)
        if cur:
            return False, cur[0], cur[1]
        ev, holder = threading.Event(), {}
        _inflight[key] = (ev, holder)
        return True, ev, holder

def coalesce_finish(key, payload):
    with _inflight_lock:
        cur = _inflight.pop(key, None)
    if cur:
        cur[1]["payload"] = payload
        cur[0].set()

# ---- fair queue for heavy jobs: FIFO, max 1 queued per user ----
class FairQueue:
    def __init__(self, slots=1, max_waiting=60):
        self.slots, self.max_waiting = slots, max_waiting
        self.cond = threading.Condition()
        self.queue, self.running = [], 0

    def acquire(self, chat_id, timeout=600):
        """True if slot granted; False if queue full / already queued /
        timed out (caller replies 'busy, retry')."""
        ticket = object()
        deadline = time.time() + timeout
        with self.cond:
            if any(c == chat_id for c, _ in self.queue):
                return False
            if len(self.queue) >= self.max_waiting and self.running >= self.slots:
                return False
            self.queue.append((chat_id, ticket))
            while True:
                idx = next(i for i, (_, t) in enumerate(self.queue)
                           if t is ticket)
                if idx < self.slots and self.running < self.slots:
                    self.queue.pop(idx)
                    self.running += 1
                    self.cond.notify_all()
                    return True
                left = deadline - time.time()
                if left <= 0:
                    self.queue = [(c, t) for c, t in self.queue
                                  if t is not ticket]
                    self.cond.notify_all()
                    return False
                self.cond.wait(timeout=min(left, 30))

    def release(self):
        with self.cond:
            self.running = max(0, self.running - 1)
            self.cond.notify_all()

    def waiting(self):
        with self.cond:
            return len(self.queue)
