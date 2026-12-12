"""Initial passwords for slips (ADR 0001): two words + two digits, e.g. "kalem-deniz-47".

At ~27 bits this is ample for a password that must be changed at first logon, behind AD's
account lockout. It passes AD's default complexity rule (lowercase, digits and "-").
"""

from __future__ import annotations

import math
import re
import secrets
from functools import cache
from importlib import resources

from mlab_registry.names import ascii_fold, tr_lower


@cache
def words() -> tuple[str, ...]:
    text = resources.files("mlab_registry").joinpath("words.txt").read_text(encoding="utf-8")
    result = tuple(w for w in (line.strip() for line in text.splitlines()) if w and not w.startswith("#"))
    bad = [w for w in result if not re.fullmatch(r"[a-z]{3,8}", w)]
    if bad or len(set(result)) != len(result):
        raise RuntimeError(f"words.txt: invalid or duplicate entries {bad[:5]}")
    return result


def entropy_bits() -> float:
    n = len(words())
    return math.log2(n * (n - 1) * 100)


def forbidden_tokens(*names: str) -> set[str]:
    """Tokens AD's complexity check forbids inside a password: each 3+ character part of the
    account name and display name (split on spaces, commas, periods, dashes, underscores, #, tabs)."""
    tokens = set()
    for name in names:
        for part in re.split(r"[\s,.\-_#]+", tr_lower(name)):
            if len(part) >= 3:
                tokens.update({part, ascii_fold(part)})
    return tokens


def generate(*avoid_names: str) -> str:
    """A new password that contains no forbidden token of the given names."""
    forbidden = forbidden_tokens(*avoid_names)
    pool = words()
    while True:
        first, second = secrets.choice(pool), secrets.choice(pool)
        if first == second:
            continue
        password = f"{first}-{second}-{secrets.randbelow(100):02d}"
        if not any(token in password for token in forbidden):
            return password
