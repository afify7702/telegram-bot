#!/usr/bin/env python3
"""Shared Arabic text normalization for the Mohamed Ebada (عبادة القلب) bot.

One normalizer everywhere (catalog titles, descriptions, captions,
OCR, user queries, transcripts) so matching compares like with like.
"""
import re
import unicodedata

_DIACRITICS = re.compile(r"[ً-ٰٟۖ-ۭـ]")
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LETTERS = [("ة", "ه"), ("ى", "ي"), ("إ", "ا"), ("أ", "ا"), ("آ", "ا"),
            ("ؤ", "و"), ("ئ", "ي"), ("ٱ", "ا"), ("ء", "")]

# Words that carry no recitation-identifying signal (sheikh name, generic
# recitation words, function words, common religious filler).
STOP = {
    "الشيخ", "للشيخ", "محمد", "تلاوة", "تلاوه", "تلاوات",
    "تلاوة",
    "محاضره", "محاضرة", "مقطع", "ريلز", "reel", "shorts", "كامل",
    "الكامل", "مجالس", "رحمه", "الله", "اللهم", "صلي", "عليه", "وسلم",
    "من", "في", "الي", "على", "عن", "ان", "ما", "لا", "هو", "هي",
    "الذي", "التي", "هذا", "هذه", "ذلك", "كان", "يكون", "مع", "عند",
    "بعد", "قبل", "بين", "غير", "كل", "اي", "أي", "لما", "اذا", "إذا",
    "لو", "حتي", "حتى", "ثم", "او", "أو", "بل", "لكن", "قد", "لقد",
    "انه", "إن", "أن", "به", "بها", "فيه", "فيها", "له", "لها", "منه",
    "منها", "عليه", "عليها", "اليه", "إليه", "نحو", "لدي", "لدى",
    "يعني", "كده", "كدا", "علشان", "عشان", "بس", "طيب", "اه", "ايوه",
    "هو", "هي", "انا", "أنا", "انت", "أنت", "احنا", "نحن", "هم",
    "قال", "يقول", "قلت", "ربنا", "سبحانه", "تعالي", "تعالى",
    "سوره", "سورة", "ايات", "الايات", "الايه",
    "إنه", "انه", "official", "sheikh", "obada", "ebada",
    "mohoobada", "mohamed_obada", "مترجم", "هاديه",
}


def norm(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = _DIACRITICS.sub("", t).translate(_AR_DIGITS)
    for a, b in _LETTERS:
        t = t.replace(a, b)
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip().lower()


_VARIANTS = {"علشان": "عشان", "كدا": "كده", "دلوقت": "دلوقتي",
             "ازاى": "ازاي", "إزاي": "ازاي", "علشانك": "عشانك"}


def words(t):
    """All normalized words (stopwords kept) — for phrase matching.
    Dialect variants merged so whisper and YouTube captions compare
    equal (النهار ده = النهارده, علشان = عشان, كدا = كده)."""
    ws = [w for w in norm(t).split() if len(w) > 1 or w.isdigit()]
    ws = [_VARIANTS.get(w, w) for w in ws]
    out, i = [], 0
    while i < len(ws):
        if ws[i] == "النهار" and i + 1 < len(ws) and ws[i + 1] in ("ده", "دا"):
            out.append("النهارده")
            i += 2
        else:
            out.append(ws[i])
            i += 1
    return out


def content_words(t):
    """Normalized words minus stopwords — for keyword evidence."""
    return [w for w in words(t) if w not in STOP and len(w) > 2]


def stem(w):
    """Very light Arabic stemming for keyword scoring only (never for
    phrase matching): strip definite-article prefixes and a few
    common suffixes so الصبر/صبر, اليقين/يقينًا compare equal."""
    w = norm(w)
    for p in ("وال", "بال", "فال", "كال", "لل", "ال"):
        if w.startswith(p) and len(w) - len(p) >= 3:
            w = w[len(p):]
            break
    for s in ("هما", "كما", "ات", "ون", "ين", "ها", "هم", "هن", "كم",
              "نا", "ني", "ه", "ك", "ي"):
        if w.endswith(s) and len(w) - len(s) >= 3:
            w = w[:-len(s)]
            break
    return w


def stems(t):
    return [stem(w) for w in content_words(t)]


# Sheikh-name phrases stripped from titles. Bare «عبادة» is a common
# word (worship / a verse word) and is deliberately NOT stripped or
# treated as identity proof on its own: only «محمد عبادة» (with or
# without الشيخ), the channel names, and the Latin handles count.
_NAME_RE = re.compile(
    r"(?:تلاوات\s*)?(?:للشيخ|الشيخ)?\s*محمد\s*عباد[ةه]"
    r"(?:\s*حفظه?\s*الله)?|رحمه?\s*الله|حفظه?\s*الله"
    r"|mohamed[_ ]?obada|muhammad[_ ]?obada|mohamed[_ ]?ebada"
    r"|mohoobada|mohamed_obada",
    re.I)


def title_core(title):
    """Recitation title without sheikh-name phrases. Numbers that
    live in the name part are kept: they distinguish recitations."""
    parts = [p.strip() for p in re.split(r"[|｜]", title or "")]
    keep = []
    for part in parts:
        cleaned = _NAME_RE.sub(" ", part)
        cleaned = re.sub(r"[؟?!.,،:؛\"'«»()\[\]{}…\-–—_]", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        # drop leftover filler-only fragments
        if cleaned and norm(cleaned) not in ("من مجالس", "مجالس", "تلاوة", "تلاوة", "تلاوات",
                                             "الشيخ", "رحمه الله"):
            keep.append(cleaned)
        elif cleaned and any(ch.isdigit() for ch in cleaned):
            keep.append(cleaned)
    return " ".join(keep) if keep else (title or "")


# Identity proof patterns: full name / channel / handles only.
# Bare «عبادة» must never verify the sheikh by itself.
SHEIKH_PATTERNS = ("محمد عبادة", "محمد عباده", "الشيخ محمد عبادة",
                   "تلاوات الشيخ محمد عبادة", "mohamed obada",
                   "muhammad obada", "mohamed ebada", "mohoobada",
                   "mohamed_obada", "mohamed_obada_bot")


def mentions_sheikh(text):
    nt = norm(text)
    raw = (text or "").lower()
    return any(norm(p) in nt or p in raw for p in SHEIKH_PATTERNS)
