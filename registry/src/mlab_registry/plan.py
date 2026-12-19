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


@dataclass
class Plan:
    year: int
    partial: bool
    create: list[Row] = field(default_factory=list)
    move: list[tuple[Person, Row]] = field(default_factory=list)        # active, class changed
    keep: list[tuple[Person, Row]] = field(default_factory=list)        # active, same class
    reactivate: list[tuple[Person, Row]] = field(default_factory=list)  # former student, same name
    disable: list[Person] = field(default_factory=list)                 # active, missing from file
    review: list[ReviewItem] = field(default_factory=list)
    duplicates: int = 0                                                 # identical rows dropped

    @property
    def changes(self) -> int:
        return len(self.create) + len(self.move) + len(self.reactivate) + len(self.disable)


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

    for row in unique:
        key = name_key(row.given, row.surname)
        current = active.get(row.number)
        if current is not None:
            if name_key(current.given, current.surname) != key:
                plan.review.append(ReviewItem(
                    row, f"{row.number} numarası aktif öğrenci {current.username} ({current.full_name})"
                         f" ile aynı: ad değişikliği mi, yeniden kullanılan numara mı?", current))
            elif current.klass == row.klass:
                plan.keep.append((current, row))
            else:
                plan.move.append((current, row))
            continue
        returning = [p for p in former[row.number] if name_key(p.given, p.surname) == key]
        if returning:
            plan.reactivate.append((max(returning, key=lambda p: p.created_year), row))
        else:
            plan.create.append(row)  # new student, or a reused number of a former student

    if not partial:
        seen = set(by_number)
        plan.disable = [p for p in active.values() if p.number not in seen]
    return plan
