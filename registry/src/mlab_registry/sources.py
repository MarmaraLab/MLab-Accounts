"""Read student lists from CSV, XLSX or XLS exports (probably e-Okul; the exact layout is unverified).

Each sheet is scanned for a header row. Recognised columns (Turkish or English, any casing):
number, given name + surname (or one full-name column), and class. If there's no class column,
the class comes from a title line above the header ("9. Sınıf / A Şubesi ...") or from --class.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from mlab_registry.classes import find_class_in_title, normalize_class
from mlab_registry.names import ascii_fold, clean, split_full_name, tidy_name, tr_lower

HEADER_SCAN_ROWS = 30

_ALIASES = {
    "number": {"ogrenci no", "okul no", "no", "numara", "numarasi", "ogrenci numarasi",
               "okul numarasi", "student number", "student no", "number"},
    "given": {"adi", "ad", "ogrenci adi", "isim", "ismi", "first name", "given name"},
    "surname": {"soyadi", "soyad", "ogrenci soyadi", "soyisim", "soyismi", "last name", "surname"},
    "full": {"adi soyadi", "ad soyad", "ad soyadi", "adi ve soyadi", "ogrenci adi soyadi",
             "isim soyisim", "full name", "name"},
    "klass": {"sinif", "sinifi", "sube", "subesi", "sinif sube", "sinifi subesi", "sinif ve sube",
              "class"},
}


def header_key(cell: object) -> str:
    """'Öğrenci No' -> 'ogrenci no', 'Sınıfı/Şubesi' -> 'sinifi subesi', 'first_name' -> 'first name'."""
    text = ascii_fold(tr_lower(clean(cell)))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


@dataclass(frozen=True)
class Row:
    number: str
    given: str
    surname: str
    klass: str
    where: str  # "file, sheet, row" for messages

    @property
    def full_name(self) -> str:
        return f"{self.given} {self.surname}"


@dataclass
class ReadResult:
    rows: list[Row] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped: int = 0  # blank lines, footers ("Toplam: 30") and similar


def _cell_text(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return clean(value)


def _read_csv(path: Path) -> list[tuple[str, list[list[str]]]]:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1254"):  # cp1254: Turkish Windows/Excel
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError(f"{path.name}: not UTF-8 or Windows-1254 text")
    first = "\n".join(text.splitlines()[:10])
    delimiter = max(";,\t", key=first.count)
    rows = [[_cell_text(c) for c in r] for r in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return [(path.name, rows)]


def _read_xlsx(path: Path) -> list[tuple[str, list[list[str]]]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return [(ws.title, [[_cell_text(c) for c in r] for r in ws.iter_rows(values_only=True)])
                for ws in wb.worksheets]
    finally:
        wb.close()


def _read_xls(path: Path) -> list[tuple[str, list[list[str]]]]:
    import xlrd

    book = xlrd.open_workbook(str(path))
    return [(sh.name, [[_cell_text(c) for c in sh.row_values(i)] for i in range(sh.nrows)])
            for sh in book.sheets()]


def _find_header(rows: list[list[str]], names: bool = True) -> tuple[int, dict[str, int]] | None:
    """names: a header needs name columns too."""
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        cols: dict[str, int] = {}
        for j, cell in enumerate(row):
            key = header_key(cell)
            for field_name, aliases in _ALIASES.items():
                if key in aliases and field_name not in cols:
                    cols[field_name] = j
        has_name = "full" in cols or ("given" in cols and "surname" in cols)
        if "number" in cols and (has_name or not names):
            return i, cols
    return None


def _sheets(path: Path) -> list[tuple[str, list[list[str]]]]:
    suffix = path.suffix.lower()
    readers = {".csv": _read_csv, ".txt": _read_csv, ".xlsx": _read_xlsx, ".xlsm": _read_xlsx,
               ".xls": _read_xls}
    if suffix not in readers:
        raise ValueError(f"unsupported file type {suffix!r}: use .csv, .xlsx or .xls")
    return readers[suffix](path)


def read_numbers(path: str | Path) -> tuple[dict[str, str], list[str]]:
    """School numbers with their names ("" without a name column), and what couldn't be read (ADR 0030).
    For picking students the registry already knows: a number column is enough."""
    path, found, errors = Path(path), {}, []
    for sheet, rows in _sheets(path):
        header = _find_header(rows, names=False)
        if header is None:
            if any(any(r) for r in rows):
                errors.append(f"{path.name}, {sheet}: numara sütunu olan başlık satırı yok")
            continue
        at, cols = header
        columns = [cols[c] for c in (("full",) if "full" in cols else ("given", "surname")) if c in cols]
        if len(columns) == 1 and "full" not in cols:
            columns = []  # half a name can't be compared
        for i, row in enumerate(rows[at + 1:], start=at + 2):
            number = row[cols["number"]] if cols["number"] < len(row) else ""
            name = clean(" ".join(row[c] for c in columns if c < len(row)))
            if re.fullmatch(r"[0-9]{1,9}", number):
                found[str(int(number))] = name
            elif name and not re.search(r"\d", name):
                errors.append(f"{path.name}, {sheet}, satır {i}: {name!r} için geçersiz okul numarası {number!r}")
    return found, errors


def read_students(path: str | Path, default_class: str | None = None) -> ReadResult:
    path = Path(path)
    fallback = normalize_class(default_class) if default_class else None

    result = ReadResult()
    for sheet, rows in _sheets(path):
        found = _find_header(rows)
        if found is None:
            if any(any(c for c in r) for r in rows):
                result.errors.append(f"{path.name}, {sheet}: numara ve ad sütunu olan başlık satırı yok")
            continue
        header_at, cols = found
        sheet_class = None
        if "klass" not in cols:
            for r in rows[:header_at]:
                sheet_class = next((c for c in map(find_class_in_title, r) if c), None)
                if sheet_class:
                    break
            sheet_class = sheet_class or fallback
            if sheet_class is None:
                result.errors.append(f"{path.name}, {sheet}: sınıf sütunu yok, başlıkta da sınıf yok; sınıfı ayrıca girin (--class)")
                continue

        def get(row: list[str], name: str) -> str:
            j = cols.get(name)
            return row[j] if j is not None and j < len(row) else ""

        for i, row in enumerate(rows[header_at + 1:], start=header_at + 2):
            where = f"{path.name}, {sheet}, satır {i}"
            number = get(row, "number")
            if "full" in cols:
                full = get(row, "full")
            else:
                full = clean(f"{get(row, 'given')} {get(row, 'surname')}")
            if not re.fullmatch(r"[0-9]{1,9}", number):
                if number or full:
                    # Footers like "Toplam: 30" have no name; a name without a number is an error.
                    if full and not re.search(r"\d", full):
                        result.errors.append(f"{where}: {full!r} için geçersiz okul numarası {number!r}")
                    else:
                        result.skipped += 1
                else:
                    result.skipped += 1
                continue
            try:
                if "full" in cols:
                    given, surname = split_full_name(full)
                else:
                    given, surname = get(row, "given"), get(row, "surname")
                if not given or not surname:
                    raise ValueError("missing given name or surname")
                klass = normalize_class(get(row, "klass")) if "klass" in cols else sheet_class
            except ValueError as e:
                result.errors.append(f"{where}: {e}")
                continue
            result.rows.append(Row(str(int(number)), tidy_name(given), tidy_name(surname), klass, where))
    return result
