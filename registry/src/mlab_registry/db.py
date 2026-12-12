"""The registry's own state (ADR 0004): people, yearly enrollments, review items, an event log.

No passwords are stored here. The file holds minors' names, so it is created mode 0600.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from string import ascii_lowercase

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE person (
    id            TEXT PRIMARY KEY,             -- registry UUID, never changes
    username      TEXT NOT NULL UNIQUE,         -- {yy}-{number}[suffix], never reused (ADR 0001)
    school_number TEXT NOT NULL,
    given_name    TEXT NOT NULL,
    surname       TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('active', 'left')),
    created_year  INTEGER NOT NULL,
    left_on       TEXT,                          -- date the account was disabled
    ad_guid       TEXT UNIQUE,
    ad_sid        TEXT UNIQUE,
    created_at    TEXT NOT NULL
);
CREATE INDEX person_number ON person (school_number);

CREATE TABLE enrollment (
    person_id TEXT NOT NULL REFERENCES person (id),
    year      INTEGER NOT NULL,                  -- school year by its first calendar year
    class     TEXT NOT NULL,
    PRIMARY KEY (person_id, year)
);

CREATE TABLE review (
    id            INTEGER PRIMARY KEY,
    year          INTEGER NOT NULL,
    school_number TEXT NOT NULL,
    given_name    TEXT NOT NULL,
    surname       TEXT NOT NULL,
    class         TEXT NOT NULL,
    reason        TEXT NOT NULL,
    person_id     TEXT REFERENCES person (id),   -- the existing person it conflicts with, if any
    created_at    TEXT NOT NULL,
    resolved_at   TEXT,
    resolution    TEXT
);

CREATE TABLE event (
    id        INTEGER PRIMARY KEY,
    at        TEXT NOT NULL,
    action    TEXT NOT NULL,
    person_id TEXT,
    detail    TEXT
);
"""


@dataclass(frozen=True)
class Person:
    id: str
    username: str
    number: str
    given: str
    surname: str
    status: str
    created_year: int
    left_on: str | None
    ad_guid: str | None
    ad_sid: str | None
    klass: str | None = None  # class in the year it was loaded for, if enrolled

    @property
    def full_name(self) -> str:
        return f"{self.given} {self.surname}"

    @property
    def rid(self) -> int | None:
        return int(self.ad_sid.rsplit("-", 1)[1]) if self.ad_sid else None


@dataclass(frozen=True)
class Review:
    id: int
    year: int
    number: str
    given: str
    surname: str
    klass: str
    reason: str
    person_id: str | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.exists():
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            with self.conn:
                self.conn.executescript(_SCHEMA)
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise RuntimeError(f"{path}: schema version {version}, this registry expects {SCHEMA_VERSION}")

    def close(self) -> None:
        self.conn.close()

    # People -----------------------------------------------------------------------------

    def _person(self, row: sqlite3.Row) -> Person:
        return Person(row["id"], row["username"], row["school_number"], row["given_name"],
                      row["surname"], row["status"], row["created_year"], row["left_on"],
                      row["ad_guid"], row["ad_sid"], row["class"] if "class" in row.keys() else None)

    def people(self, year: int | None = None, status: str | None = None) -> list[Person]:
        sql = ("SELECT p.*, e.class FROM person p "
               "LEFT JOIN enrollment e ON e.person_id = p.id AND e.year = ?")
        args: list = [year]
        if status:
            sql += " WHERE p.status = ?"
            args.append(status)
        return [self._person(r) for r in self.conn.execute(sql + " ORDER BY p.username", args)]

    def person(self, *, username: str | None = None, id: str | None = None,
               year: int | None = None) -> Person | None:
        col, value = ("username", username) if username else ("id", id)
        row = self.conn.execute(
            "SELECT p.*, e.class FROM person p LEFT JOIN enrollment e "
            f"ON e.person_id = p.id AND e.year = ? WHERE p.{col} = ?", (year, value)).fetchone()
        return self._person(row) if row else None

    def next_username(self, year: int, number: str) -> str:
        """`{yy}-{number}`; if a person already has it (number reused in the same year), add b, c, ..."""
        base = f"{year % 100:02d}-{number}"
        for suffix in ["", *ascii_lowercase[1:]]:
            name = base + suffix
            if len(name) > 20:  # sAMAccountName limit
                break
            if not self.conn.execute("SELECT 1 FROM person WHERE username = ?", (name,)).fetchone():
                return name
        raise RuntimeError(f"no free username for {base}")

    def add_person(self, *, username: str, number: str, given: str, surname: str, year: int,
                   ad_guid: str, ad_sid: str) -> Person:
        pid = str(uuid.uuid4())
        with self.conn:
            self.conn.execute(
                "INSERT INTO person (id, username, school_number, given_name, surname, status,"
                " created_year, ad_guid, ad_sid, created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
                (pid, username, number, given, surname, year, ad_guid, ad_sid, _now()))
            self._log("create", pid, username)
        return self.person(id=pid)

    def set_status(self, person_id: str, status: str) -> None:
        left_on = date.today().isoformat() if status == "left" else None
        with self.conn:
            self.conn.execute("UPDATE person SET status = ?, left_on = ? WHERE id = ?",
                              (status, left_on, person_id))
            self._log("disable" if status == "left" else "reactivate", person_id, None)

    def set_name(self, person_id: str, given: str, surname: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE person SET given_name = ?, surname = ? WHERE id = ?",
                              (given, surname, person_id))
            self._log("rename", person_id, f"{given} {surname}")

    def enroll(self, person_id: str, year: int, klass: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO enrollment (person_id, year, class) VALUES (?, ?, ?)"
                " ON CONFLICT (person_id, year) DO UPDATE SET class = excluded.class",
                (person_id, year, klass))

    def class_members(self, year: int) -> dict[str, list[Person]]:
        members: dict[str, list[Person]] = {}
        for p in self.people(year, status="active"):
            if p.klass:
                members.setdefault(p.klass, []).append(p)
        return members

    # Reviews ----------------------------------------------------------------------------

    def record_reviews(self, year: int, items: list[tuple], replace: bool) -> None:
        """items: (number, given, surname, class, reason, person_id or None).

        replace=True (full import): the file is the whole picture, so open items for the year
        are replaced. Otherwise items are added unless an identical one is already open.
        """
        with self.conn:
            if replace:
                self.conn.execute("DELETE FROM review WHERE year = ? AND resolved_at IS NULL", (year,))
            for item in items:
                if not replace and self.conn.execute(
                        "SELECT 1 FROM review WHERE resolved_at IS NULL AND year = ? AND school_number = ?"
                        " AND given_name = ? AND surname = ? AND class = ?", (year, *item[:4])).fetchone():
                    continue
                self.conn.execute(
                    "INSERT INTO review (year, school_number, given_name, surname, class, reason,"
                    " person_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (year, *item, _now()))

    def open_reviews(self) -> list[Review]:
        rows = self.conn.execute("SELECT * FROM review WHERE resolved_at IS NULL ORDER BY id")
        return [Review(r["id"], r["year"], r["school_number"], r["given_name"], r["surname"],
                       r["class"], r["reason"], r["person_id"]) for r in rows]

    def review(self, review_id: int) -> Review | None:
        return next((r for r in self.open_reviews() if r.id == review_id), None)

    def resolve_review(self, review_id: int, resolution: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE review SET resolved_at = ?, resolution = ? WHERE id = ?",
                              (_now(), resolution, review_id))

    # Events -----------------------------------------------------------------------------

    def _log(self, action: str, person_id: str | None, detail: str | None) -> None:
        self.conn.execute("INSERT INTO event (at, action, person_id, detail) VALUES (?, ?, ?, ?)",
                          (_now(), action, person_id, detail))

    def log(self, action: str, person_id: str | None = None, detail: str | None = None) -> None:
        with self.conn:
            self._log(action, person_id, detail)
