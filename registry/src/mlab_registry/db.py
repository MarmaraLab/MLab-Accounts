"""The registry's own state (ADR 0004): people, yearly enrollments, review items, staff
(ADR 0010) and an event log of who changed what.

No passwords are stored here. The file holds minors' names, so it is created mode 0600.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCHEMA_VERSION = 4
LEAVER_DAYS = 30  # how long a leaver's account is kept, until an account admin changes it (ADR 0030)

_SCHEMA = """
CREATE TABLE person (
    id            TEXT PRIMARY KEY,             -- registry UUID, never changes
    username      TEXT NOT NULL UNIQUE,         -- the school number (ADR 0030); {yy}-{number}[suffix] before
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

# Each later version's statements, in order. Version 2: staff accounts and who made each change.
_MIGRATIONS = {
    2: """
ALTER TABLE event ADD COLUMN by TEXT;                -- the account that made the change
CREATE TABLE staff (
    id          TEXT PRIMARY KEY,                    -- registry UUID, never changes
    username    TEXT NOT NULL UNIQUE COLLATE NOCASE, -- name.surname[n], never reused (ADR 0010)
    given_name  TEXT NOT NULL,
    surname     TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('teacher', 'admin')),
    accounts    INTEGER NOT NULL DEFAULT 0,          -- 1: also an account admin
    status      TEXT NOT NULL CHECK (status IN ('active', 'left')),
    left_on     TEXT,
    ad_guid     TEXT UNIQUE,
    ad_sid      TEXT UNIQUE,
    created_at  TEXT NOT NULL
);
""",
    3: """
ALTER TABLE person ADD COLUMN general_pcs INTEGER NOT NULL DEFAULT 0;   -- 1: may use general PCs (ADR 0029)
""",
    4: """
ALTER TABLE person ADD COLUMN keep_files INTEGER NOT NULL DEFAULT 0;    -- 1: files and account stay (ADR 0030)
-- 'name': the number is known under another name. 'number': the name is known under another number.
ALTER TABLE review ADD COLUMN kind TEXT NOT NULL DEFAULT 'name' CHECK (kind IN ('name', 'number'));
ALTER TABLE review ADD COLUMN missing INTEGER NOT NULL DEFAULT 0;       -- 1: a full list didn't have the person
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE account_change (                -- for the PC server, until it has carried it out
    id           TEXT PRIMARY KEY,
    at           TEXT NOT NULL,
    username     TEXT NOT NULL,
    new_username TEXT                        -- NULL: the account was deleted
);
-- The waiting period starts now for those who left before there was one.
UPDATE person SET left_on = date('now', 'localtime') WHERE status = 'left';
""",
}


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
    general_pcs: bool = False  # may use general PCs (ADR 0029)
    keep_files: bool = False   # neither files nor account are deleted (ADR 0030)

    @property
    def full_name(self) -> str:
        return f"{self.given} {self.surname}"

    @property
    def rid(self) -> int | None:
        return int(self.ad_sid.rsplit("-", 1)[1]) if self.ad_sid else None


@dataclass(frozen=True)
class StaffMember:
    id: str
    username: str
    given: str
    surname: str
    role: str          # teacher or admin
    accounts: bool     # also an account admin
    status: str
    left_on: str | None
    ad_sid: str | None
    created_at: str

    @property
    def full_name(self) -> str:
        return f"{self.given} {self.surname}"


@dataclass(frozen=True)
class HistoryItem:
    at: str
    by: str | None
    action: str
    username: str | None
    detail: str | None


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
    kind: str = "name"      # or "number": the same name under another number
    missing: bool = False   # a full import didn't have the person's own number


@dataclass(frozen=True)
class AccountChange:
    """A deleted or renamed account, for the PC server's records (ADR 0030)."""
    id: str
    at: str
    username: str
    new_username: str | None


def _role_text(role: str, accounts: bool) -> str:
    """How a staff role reads in the history, which the dashboard shows (in Turkish)."""
    return {"teacher": "öğretmen", "admin": "yönetici"}.get(role, role) + (", hesap yöneticisi" if accounts else "")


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
        # Who changes are recorded under: an account from the dashboard, "<user> (komut satırı)".
        self.actor: str | None = None
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"{path}: schema version {version}, this registry expects {SCHEMA_VERSION}")
        for target in range(version + 1, SCHEMA_VERSION + 1):
            # executescript commits first, so each step runs in its own explicit transaction.
            script = _SCHEMA if target == 1 else _MIGRATIONS[target]
            try:
                self.conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {target};\nCOMMIT;")
            except sqlite3.Error:
                if self.conn.in_transaction:
                    self.conn.rollback()
                raise

    def close(self) -> None:
        self.conn.close()

    # People -----------------------------------------------------------------------------

    def _person(self, row: sqlite3.Row) -> Person:
        return Person(row["id"], row["username"], row["school_number"], row["given_name"],
                      row["surname"], row["status"], row["created_year"], row["left_on"],
                      row["ad_guid"], row["ad_sid"], row["class"] if "class" in row.keys() else None,
                      bool(row["general_pcs"]), bool(row["keep_files"]))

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

    def number_holder(self, number: str) -> Person | None:
        """Whoever has the number, or the username it would give: disabled accounts too, active ones first."""
        row = self.conn.execute("SELECT * FROM person WHERE school_number = ? OR username = ? "
                                "ORDER BY status = 'active' DESC, created_at DESC", (number, number)).fetchone()
        return self._person(row) if row else None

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

    def set_general_pcs(self, person_id: str, allowed: bool) -> None:
        with self.conn:
            self.conn.execute("UPDATE person SET general_pcs = ? WHERE id = ?", (int(allowed), person_id))
            self._log("general pcs on" if allowed else "general pcs off", person_id, None)

    def set_keep_files(self, person_id: str, keep: bool) -> None:
        with self.conn:
            self.conn.execute("UPDATE person SET keep_files = ? WHERE id = ?", (int(keep), person_id))
            self._log("keep files on" if keep else "keep files off", person_id, None)

    def set_username(self, person: Person, username: str, number: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE person SET username = ?, school_number = ? WHERE id = ?",
                              (username, number, person.id))
            self._log("number", person.id, f"{person.username} → {username}")
            if username != person.username:
                self._account_change(person.username, username)

    def remove_person(self, person: Person) -> None:
        """Everything the registry has about them, names in the history and settled decisions included."""
        with self.conn:
            self.conn.execute("DELETE FROM enrollment WHERE person_id = ?", (person.id,))
            self.conn.execute("DELETE FROM event WHERE person_id = ?", (person.id,))
            self.conn.execute("DELETE FROM review WHERE resolved_at IS NOT NULL AND (person_id = ? OR school_number = ?)",
                              (person.id, person.number))
            self.conn.execute("UPDATE review SET person_id = NULL WHERE person_id = ?", (person.id,))
            self.conn.execute("DELETE FROM person WHERE id = ?", (person.id,))
            self._log("remove", None, person.username)
            self._account_change(person.username, None)

    # For the PC server (ADR 0030) -------------------------------------------------------

    def _account_change(self, username: str, new_username: str | None) -> None:
        self.conn.execute("INSERT INTO account_change (id, at, username, new_username) VALUES (?, ?, ?, ?)",
                          (uuid.uuid4().hex, _now(), username, new_username))

    def account_changes(self) -> list[AccountChange]:
        return [AccountChange(*row) for row in self.conn.execute(
            "SELECT id, at, username, new_username FROM account_change ORDER BY rowid")]

    def account_changes_done(self, ids: list[str]) -> None:
        with self.conn:
            self.conn.executemany("DELETE FROM account_change WHERE id = ?", [(i,) for i in ids])

    # The waiting period (ADR 0030) ------------------------------------------------------

    def leaver_days(self) -> int | None:
        """Days until a disabled account is deleted; None: never by itself."""
        row = self.conn.execute("SELECT value FROM setting WHERE key = 'leaver_days'").fetchone()
        if row is None:
            return LEAVER_DAYS
        return int(row["value"]) if row["value"] else None

    def set_leaver_days(self, days: int | None) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO setting VALUES ('leaver_days', ?) "
                              "ON CONFLICT (key) DO UPDATE SET value = excluded.value", ("" if days is None else str(days),))
            self._log("leaver days", None, "kapalı" if days is None else f"{days} gün")

    def leavers_due(self, today: date) -> list[Person]:
        """Disabled accounts whose waiting period is over, without those whose files are kept."""
        days = self.leaver_days()
        if days is None:
            return []
        last = (today - timedelta(days=days)).isoformat()
        return [p for p in self.people(status="left") if not p.keep_files and p.left_on and p.left_on <= last]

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
        """items: (number, given, surname, class, reason, person_id or None, kind, missing).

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
                    " person_id, kind, missing, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (year, *item, _now()))

    def open_reviews(self) -> list[Review]:
        rows = self.conn.execute("SELECT * FROM review WHERE resolved_at IS NULL ORDER BY id")
        return [Review(r["id"], r["year"], r["school_number"], r["given_name"], r["surname"],
                       r["class"], r["reason"], r["person_id"], r["kind"], bool(r["missing"])) for r in rows]

    def review(self, review_id: int) -> Review | None:
        return next((r for r in self.open_reviews() if r.id == review_id), None)

    def resolve_review(self, review_id: int, resolution: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE review SET resolved_at = ?, resolution = ? WHERE id = ?",
                              (_now(), resolution, review_id))

    # Events -----------------------------------------------------------------------------

    def _log(self, action: str, person_id: str | None, detail: str | None) -> None:
        self.conn.execute("INSERT INTO event (at, action, person_id, detail, by) VALUES (?, ?, ?, ?, ?)",
                          (_now(), action, person_id, detail, self.actor))

    def log(self, action: str, person_id: str | None = None, detail: str | None = None) -> None:
        with self.conn:
            self._log(action, person_id, detail)

    def history(self, limit: int = 200, person_id: str | None = None) -> list[HistoryItem]:
        """The newest changes first, with the student's or staff member's username."""
        rows = self.conn.execute(
            "SELECT e.at, e.by, e.action, e.detail, coalesce(p.username, s.username) AS username "
            "FROM event e LEFT JOIN person p ON p.id = e.person_id LEFT JOIN staff s ON s.id = e.person_id "
            "WHERE (? IS NULL OR e.person_id = ?) ORDER BY e.id DESC LIMIT ?", (person_id, person_id, limit))
        return [HistoryItem(r["at"], r["by"], r["action"], r["username"], r["detail"]) for r in rows]

    def last_event_id(self) -> int:
        return self.conn.execute("SELECT coalesce(max(id), 0) FROM event").fetchone()[0]

    def last_student_change(self) -> int:
        """The latest event that can change an import's plan: not a password reset, home folders or staff."""
        return self.conn.execute("SELECT coalesce(max(id), 0) FROM event "
                                 "WHERE action NOT IN ('reset', 'homes', 'general pcs on', 'general pcs off') AND action NOT LIKE 'staff %'").fetchone()[0]

    def enrollments(self, person_id: str) -> list[tuple[int, str]]:
        """(year, class), newest year first."""
        return [(r["year"], r["class"]) for r in self.conn.execute(
            "SELECT year, class FROM enrollment WHERE person_id = ? ORDER BY year DESC", (person_id,))]

    # Staff (ADR 0010) -------------------------------------------------------------------

    def _staff(self, row: sqlite3.Row) -> StaffMember:
        return StaffMember(row["id"], row["username"], row["given_name"], row["surname"], row["role"],
                           bool(row["accounts"]), row["status"], row["left_on"], row["ad_sid"],
                           row["created_at"])

    def staff(self) -> list[StaffMember]:
        return [self._staff(r) for r in self.conn.execute("SELECT * FROM staff ORDER BY username")]

    def staff_member(self, username: str) -> StaffMember | None:
        row = self.conn.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
        return self._staff(row) if row else None

    def staff_username_taken(self, username: str) -> bool:
        """Taken by staff or a student, now or ever: usernames are never reused."""
        return bool(self.conn.execute(
            "SELECT 1 FROM staff WHERE username = ? UNION SELECT 1 FROM person WHERE username = ?",
            (username, username)).fetchone())

    def add_staff(self, *, username: str, given: str, surname: str, role: str, accounts: bool,
                  ad_guid: str, ad_sid: str, action: str = "staff create") -> StaffMember:
        sid = str(uuid.uuid4())
        with self.conn:
            self.conn.execute(
                "INSERT INTO staff (id, username, given_name, surname, role, accounts, status, ad_guid,"
                " ad_sid, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
                (sid, username, given, surname, role, int(accounts), ad_guid, ad_sid, _now()))
            self._log(action, sid, _role_text(role, accounts))
        return self.staff_member(username)

    def update_staff(self, staff_id: str, *, role: str | None = None, accounts: bool | None = None,
                     status: str | None = None, given: str | None = None, surname: str | None = None) -> None:
        with self.conn:
            if role is not None or accounts is not None:
                row = self.conn.execute("SELECT role, accounts FROM staff WHERE id = ?", (staff_id,)).fetchone()
                role = role or row["role"]
                accounts = bool(row["accounts"]) if accounts is None else accounts
                self.conn.execute("UPDATE staff SET role = ?, accounts = ? WHERE id = ?",
                                  (role, int(accounts), staff_id))
                self._log("staff role", staff_id, _role_text(role, accounts))
            if status is not None:
                left_on = date.today().isoformat() if status == "left" else None
                self.conn.execute("UPDATE staff SET status = ?, left_on = ? WHERE id = ?",
                                  (status, left_on, staff_id))
                self._log("staff disable" if status == "left" else "staff reactivate", staff_id, None)
            if given is not None and surname is not None:
                self.conn.execute("UPDATE staff SET given_name = ?, surname = ? WHERE id = ?",
                                  (given, surname, staff_id))
                self._log("staff rename", staff_id, f"{given} {surname}")
