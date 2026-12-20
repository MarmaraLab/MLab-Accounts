"""Printable password slips (ADR 0001): one HTML file per run, one page per class, in Turkish.

The file is the only place the initial passwords are written, so it is created mode 0600 in a
0700 directory. The admin prints it and deletes it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from html import escape
from itertools import groupby
from pathlib import Path

from mlab_registry.classes import class_order
from mlab_registry.names import sort_key


@dataclass(frozen=True)
class Slip:
    username: str
    password: str
    given: str
    surname: str
    klass: str


_CSS = """
@page { size: A4; margin: 10mm; }
body { font-family: "DejaVu Sans", Arial, sans-serif; color: #000; margin: 0; }
.screen { background: #fff3cd; border: 1px solid #e0c060; padding: 3mm; margin: 0 0 5mm; }
@media print { .screen { display: none; } }
section { break-after: page; }
section:last-of-type { break-after: auto; }
h1 { font-size: 11pt; font-weight: normal; margin: 0 0 3mm; }
.grid { display: grid; grid-template-columns: 1fr 1fr; }
.slip { border: 1px dashed #777; padding: 4mm 5mm; break-inside: avoid; font-size: 10pt; }
.name { font-size: 12pt; font-weight: bold; }
.meta { color: #444; font-size: 9pt; margin-bottom: 2mm; }
table { border-collapse: collapse; }
th { text-align: left; font-weight: normal; color: #444; padding: 0.5mm 4mm 0.5mm 0; }
td { font-family: "DejaVu Sans Mono", Consolas, monospace; font-size: 13pt; font-weight: bold; }
.note { font-size: 8.5pt; margin: 2mm 0 0; }
"""


def render(slips: list[Slip], school: str = "", web_url: str = "", file: bool = True) -> str:
    """The slips as a printable page. `file`: saved to disk by the command line, so the note on
    screen says to delete it; the dashboard opens it in a tab instead."""
    ordered = sorted(slips, key=lambda s: (class_order(s.klass), s.klass, sort_key(s.surname), sort_key(s.given)))
    meta_school = f"{escape(school)} · " if school else ""
    web = (f'<p class="note">Okul web uygulamaları: <b>{escape(web_url)}</b></p>' if web_url else "")
    parts = [
        '<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">',
        f"<title>Giriş kartları</title><style>{_CSS}</style></head><body>",
        '<p class="screen">Bu sayfayı yazdırın, kartları sınıflara dağıtın, sonra '
        + ("bu dosyayı silin. " if file else "sekmeyi kapatın. ")
        + "Geçici şifreler başka hiçbir yerde saklanmıyor.</p>",
    ]
    for klass, group in groupby(ordered, key=lambda s: s.klass):
        group = list(group)
        parts.append(f"<section><h1>{meta_school}{escape(klass)} · {len(group)} öğrenci</h1><div class=grid>")
        for s in group:
            parts.append(
                '<div class="slip">'
                f'<div class="name">{escape(s.given)} {escape(s.surname)}</div>'
                f'<div class="meta">{meta_school}{escape(s.klass)}</div>'
                f"<table><tr><th>Kullanıcı adı</th><td>{escape(s.username)}</td></tr>"
                f"<tr><th>Geçici şifre</th><td>{escape(s.password)}</td></tr></table>"
                '<p class="note">Okul bilgisayarında bu kullanıcı adı ve geçici şifreyle giriş yapın. '
                "İlk girişte kendi şifrenizi belirlemeniz istenecek: en az 7 karakter; büyük harf, "
                "küçük harf, rakam ve işaretten en az üçü. Şifrenizi kimseyle paylaşmayın.</p>"
                f"{web}</div>")
        parts.append("</div></section>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write(slips: list[Slip], directory: Path, label: str, school: str = "", web_url: str = "") -> Path:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}-{label}"
    for n in range(1, 100):
        path = directory / (f"{stamp}.html" if n == 1 else f"{stamp}-{n}.html")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f"{directory}/{stamp}*.html")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(render(slips, school, web_url))
    return path
