"""Class (sınıf/şube) names: everything becomes "<grade>-<branch>", e.g. "9-A" or "HAZ-B"."""

from __future__ import annotations

import re

from mlab_registry.names import clean, sort_key, tr_upper

_LETTER = "A-ZÇĞİÖŞÜ"
_WORDS = re.compile(r"\b(ŞUBESİ|ŞUBE|SINIFI|SINIF|LİSTESİ|LİSTE)\b")
_CLASS = re.compile(rf"^(\d{{1,2}}|HAZIRLIK|HAZ)[\s./\-]*([{_LETTER}]{{1,2}})$")
# A class mentioned inside a longer title, e.g. "9. Sınıf / A Şubesi Öğrenci Listesi".
_IN_TITLE = re.compile(rf"\b(\d{{1,2}}|HAZIRLIK)\s*\.?\s*SINIF\w*\s*[/\-]?\s*([{_LETTER}])\s*ŞUBE")


def normalize_class(raw: object) -> str:
    """Parse "9-A", "9/A", "9 a", "9A", "09-A", "9. Sınıf / A Şubesi", "Hazırlık-B"."""
    text = _WORDS.sub(" ", tr_upper(clean(raw)))
    text = clean(text).strip(" ./-")
    m = _CLASS.match(text)
    if not m:
        raise ValueError(f"sınıf adı değil: {clean(raw)!r}")
    grade, branch = m.groups()
    grade = "HAZ" if grade.startswith("HAZ") else str(int(grade))
    if grade != "HAZ" and not 1 <= int(grade) <= 12:
        raise ValueError(f"geçersiz sınıf düzeyi: {clean(raw)!r}")
    return f"{grade}-{branch}"


def find_class_in_title(text: object) -> str | None:
    """Find a class in a sheet title line, or return None."""
    m = _IN_TITLE.search(tr_upper(clean(text)))
    if not m:
        return None
    return normalize_class(f"{m.group(1)}-{m.group(2)}")


def group_name(klass: str) -> str:
    """AD group for a class. Unicode branch letters are kept so "12-C" and "12-Ç" don't collide."""
    return f"class-{klass}"


def class_order(klass: str | None) -> tuple:
    """Sort key: preparatory (HAZ) first, then by grade number, then branch in Turkish order;
    no class last. "9-A" < "10-B", which plain text order gets wrong."""
    if not klass:
        return (99, ())
    grade, _, branch = klass.partition("-")
    return (0 if grade == "HAZ" else int(grade) if grade.isdigit() else 98, sort_key(branch))
