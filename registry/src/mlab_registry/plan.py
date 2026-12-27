"""Turn an import file plus the registry's current state into a plan (ADR 0001 / 0004 matching).

Pure: reads nothing and changes nothing. apply.py carries a plan out.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from mlab_registry.db import Person
from mlab_registry.names import name_key
from mlab_registry.sources import Row


@dataclass(frozen=True)
class ReviewItem:
    row: Row
    reason: str
    person: Person | None = None
    kind: str = "name"      # "number": the person's name under a number that isn't theirs
    missing: bool = False   # the person's own number isn't in a full list


@dataclass
class Plan:
    year: int
    partial: bool
    create: list[Row] = field(default_factory=list)
    move: list[tuple[Person, Row]] = field(default_factory=list)        # active, class changed
    keep: list[tuple[Person, Row]] = field(default_factory=list)        # active, same class
    reactivate: list[tuple[Person, Row]] = field(default_factory=list)  # former student, same name
    disable: list[Person] = field(default_factory=list)                 # active, missing from file
    replace: list[tuple[Person, Row]] = field(default_factory=list)     # former student whose number is now another's
    review: list[ReviewItem] = field(default_factory=list)
    duplicates: int = 0                                                 # identical rows dropped

    @property
    def changes(self) -> int:
        return len(self.create) + len(self.move) + len(self.reactivate) + len(self.disable)

    @property
    def confirm(self) -> int:
        """Accounts it disables or deletes: what the admin types to go on."""
        return len(self.disable) + len(self.replace)


def make_plan(rows: list[Row], people: list[Person], year: int, partial: bool = False) -> Plan:
    """people: everyone in the registry, with .klass loaded for `year`."""
    plan = Plan(year, partial)

    by_number: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        by_number[row.number].append(row)

    unique: list[Row] = []
    for number, group in by_number.items():
        distinct = {(name_key(r.given, r.surname), r.klass) for r in group}
        if len(distinct) == 1:
            unique.append(group[0])
            plan.duplicates += len(group) - 1
        else:
            for r in group:
                plan.review.append(ReviewItem(r, f"{number} numarası farklı bilgilerle {len(group)} kez geçiyor"))

    active = {p.number: p for p in people if p.status == "active"}
    former: dict[str, list[Person]] = defaultdict(list)
    for p in people:
        if p.status == "left":
            former[p.number].append(p)

    # Whoever isn't in the file under their own number and name may be there under another number.
    listed = {(r.number, name_key(r.given, r.surname)) for r in rows}
    elsewhere: dict[str, list[Person]] = defaultdict(list)
    for p in people:
        key = name_key(p.given, p.surname)
        if (p.number, key) not in listed:
            elsewhere[key].append(p)
    renumbered: set[str] = set()

    for row in unique:
        key = name_key(row.given, row.surname)
        current = active.get(row.number)
        if current is not None and name_key(current.given, current.surname) == key:
            (plan.keep if current.klass == row.klass else plan.move).append((current, row))
            continue
        returning = [p for p in former[row.number] if name_key(p.given, p.surname) == key]
        if returning and current is None:
            plan.reactivate.append((max(returning, key=lambda p: p.created_year), row))
            continue
        same_name = [p for p in elsewhere[key] if p.number != row.number]
        if len(same_name) == 1:
            person = same_name[0]
            renumbered.add(person.id)
            holder = f"; {row.number} numarası şimdi {current.full_name} adlı öğrencide" if current else ""
            plan.review.append(ReviewItem(
                row, f"{row.full_name} zaten {person.number} numarasıyla kayıtlı: numarası mı değişti,"
                     f" aynı adlı başka bir öğrenci mi?{holder}", person, "number",
                missing=not partial and person.status == "active" and person.number not in by_number))
        elif current is not None:
            plan.review.append(ReviewItem(
                row, f"{row.number} numarası aktif öğrenci {current.full_name}"
                     f" ile aynı: ad değişikliği mi, yeniden kullanılan numara mı?", current))
        elif kept := next((p for p in former[row.number] if p.keep_files), None):
            plan.review.append(ReviewItem(
                row, f"{row.number} numarası, dosyaları saklanan eski öğrenci {kept.full_name} ile aynı", kept))
        else:
            plan.create.append(row)  # a new student, perhaps with a former student's number
            plan.replace += [(p, row) for p in former[row.number]]

    if not partial:
        seen = set(by_number)
        plan.disable = [p for p in active.values() if p.number not in seen and p.id not in renumbered]
    return plan
