"""Turkish-aware text handling.

Plain str.lower()/upper() get Turkish wrong: "I".lower() is "i" (should be "ı") and "İ".lower()
is "i̇" (i plus a combining dot). Everything here maps I/ı and İ/i explicitly first.
"""

from __future__ import annotations

import re
import unicodedata

_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})
_TR_UPPER = str.maketrans({"i": "İ", "ı": "I"})
_TO_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜâîûÂÎÛ", "cgiosuCGIOSUaiuAIU")
_ALPHABET = "abcçdefgğhıijklmnoöprsştuüvyz"
_ORDER = {ch: i for i, ch in enumerate(_ALPHABET)}


def tr_lower(s: str) -> str:
    return s.translate(_TR_LOWER).lower()


def tr_upper(s: str) -> str:
    return s.translate(_TR_UPPER).upper()


def clean(s: object) -> str:
    """NFC-normalize, turn any whitespace (including NBSP) into single spaces, and trim."""
    text = unicodedata.normalize("NFC", "" if s is None else str(s))
    return re.sub(r"\s+", " ", text).strip()


def title_tr(s: str) -> str:
    """Turkish title case: "IŞIL ÇELİK" -> "Işıl Çelik", "ayşe-nur" -> "Ayşe-Nur"."""
    out, start = [], True
    for ch in s:
        if ch.isalpha():
            out.append(tr_upper(ch) if start else tr_lower(ch))
            start = False
        else:
            out.append(ch)
            start = ch in " -"
    return "".join(out)


def tidy_name(s: object) -> str:
    """Clean a name part; fix all-caps or all-lowercase input to Turkish title case.

    Mixed-case input is kept as given (ADR 0001: names are stored as the school gives them).
    """
    text = clean(s)
    if text and (text == tr_upper(text) or text == tr_lower(text)):
        return title_tr(text)
    return text


def ascii_fold(s: str) -> str:
    """Explicit Turkish transliteration, then drop any other accents."""
    text = unicodedata.normalize("NFKD", s.translate(_TO_ASCII))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def name_key(given: str, surname: str) -> str:
    """Comparison key for matching people across imports: casing and spacing don't matter."""
    return tr_lower(clean(f"{given} {surname}"))


def split_full_name(full: str) -> tuple[str, str]:
    """Split "Ayşe Nur Yılmaz" into ("Ayşe Nur", "Yılmaz"). The last word is the surname."""
    parts = clean(full).split(" ")
    if len(parts) < 2:
        raise ValueError(f"cannot split {full!r} into given name and surname")
    return " ".join(parts[:-1]), parts[-1]


def sort_key(s: str) -> tuple:
    """Sort in Turkish alphabetical order (ç after c, ı before i, ...)."""
    return tuple(_ORDER.get(ch, 100 + ord(ch)) for ch in tr_lower(s))


STAFF_USERNAME_MAX = 20  # sAMAccountName


def staff_username_base(given: str, surname: str) -> str:
    """`name.surname` (ADR 0010): the first given name and the whole surname, lowercase ASCII,
    with spaces, hyphens and apostrophes dropped. "Ayşe Nur", "Kaya-Öztürk" -> "ayse.kayaozturk"."""
    first = ascii_fold(tr_lower(clean(given))).split(" ")[0]
    last = ascii_fold(tr_lower(clean(surname)))
    first, last = re.sub(r"[^a-z]", "", first), re.sub(r"[^a-z]", "", last)
    if not first or not last:
        raise ValueError(f"can't make a username from {clean(given)!r} {clean(surname)!r}")
    return f"{first}.{last}"


def staff_username_candidates(given: str, surname: str):
    """`ahmet.yilmaz`, then `ahmet.yilmaz2`, `ahmet.yilmaz3`, ...: each cut to 20 characters by
    shortening the surname, so the number is kept."""
    base = staff_username_base(given, surname)
    for n in range(1, 1000):
        suffix = "" if n == 1 else str(n)
        name = base[:STAFF_USERNAME_MAX - len(suffix)] + suffix
        first, _, last = name.partition(".")
        if not last or not last.rstrip("0123456789"):  # nothing of the surname left
            raise ValueError(f"the name {base!r} is too long for a username")
        yield name
