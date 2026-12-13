"""The server's state: rooms and their offline secrets, PCs, queued commands, agent events.

Room secrets open a room's PCs during an outage, and PC status names the students signed in, so
the file is created mode 0600. Events are pruned after MLAB_PCS_EVENT_DAYS.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE room (
    name       TEXT PRIMARY KEY,
    secret     TEXT NOT NULL,                -- base32 TOTP secret (ADR 0005)
    created_at TEXT NOT NULL,
    rotated_at TEXT
);

CREATE TABLE pc (
    name           TEXT PRIMARY KEY,         -- NetBIOS computer name, upper case
    principal      TEXT,                     -- NAME$@REALM, set at the first check-in
    room           TEXT REFERENCES room (name) ON DELETE SET NULL,
    first_seen     TEXT,
    last_seen      TEXT,
    agent_version  TEXT,
    config_version TEXT,
    address        TEXT,
    status         TEXT                      -- JSON: sessions, Wi-Fi, offline mode
);

CREATE TABLE command (
    id           TEXT PRIMARY KEY,
    pc           TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('maintenance', 'end-maintenance', 'wipe')),
    until        TEXT,
    created_at   TEXT NOT NULL,
    delivered_at TEXT
);
CREATE INDEX command_pending ON command (pc, delivered_at);

CREATE TABLE event (
    id          TEXT PRIMARY KEY,            -- the agent's id, so a resent event is stored once
    pc          TEXT NOT NULL,
    at          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    data        TEXT,
    received_at TEXT NOT NULL
);
CREATE INDEX event_pc_at ON event (pc, at);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Room:
    name: str
    secret: str
    created_at: str
    rotated_at: str | None


@dataclass(frozen=True)
class Pc:
    name: str
    principal: str | None
    room: str | None
    first_seen: str | None
    last_seen: str | None
    agent_version: str | None
    config_version: str | None
    address: str | None
    status: dict[str, Any] | None


@dataclass(frozen=True)
class Event:
    id: str
    pc: str
    at: str
    kind: str
    data: dict[str, Any]


class Database:
    def __init__(self, path: Path):
        self.path = path
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with self.connect() as conn:
                conn.executescript(_SCHEMA)
                conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
                conn.execute("PRAGMA journal_mode=WAL")
        with self.connect() as conn:
            version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            if version is None or int(version[0]) != SCHEMA_VERSION:
                raise RuntimeError(f"{path}: unexpected schema version {version and version[0]}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """One connection per transaction: safe from the web server's worker threads."""
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # --- Rooms ---------------------------------------------------------------------------

    def add_room(self, name: str, secret: str, now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO room (name, secret, created_at) VALUES (?, ?, ?)", (name, secret, iso(now)))

    def rotate_room(self, name: str, secret: str, now: datetime) -> bool:
        with self.connect() as conn:
            cur = conn.execute("UPDATE room SET secret = ?, rotated_at = ? WHERE name = ?", (secret, iso(now), name))
            return cur.rowcount == 1

    def remove_room(self, name: str) -> bool:
        with self.connect() as conn:
            return conn.execute("DELETE FROM room WHERE name = ?", (name,)).rowcount == 1

    def room(self, name: str) -> Room | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM room WHERE name = ?", (name,)).fetchone()
        return Room(**row) if row else None

    def rooms(self) -> list[tuple[Room, int]]:
        """Each room with its number of PCs."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT room.*, (SELECT count(*) FROM pc WHERE pc.room = room.name) AS pcs "
                "FROM room ORDER BY name").fetchall()
        return [(Room(r["name"], r["secret"], r["created_at"], r["rotated_at"]), r["pcs"]) for r in rows]

    # --- PCs -----------------------------------------------------------------------------

    def assign(self, pc: str, room: str | None) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO pc (name, room) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET room = excluded.room",
                         (pc, room))

    def pc(self, name: str) -> Pc | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM pc WHERE name = ?", (name,)).fetchone()
        return _pc(row) if row else None

    def pcs(self) -> list[Pc]:
        with self.connect() as conn:
            return [_pc(r) for r in conn.execute("SELECT * FROM pc ORDER BY room, name")]

    def record_checkin(self, pc: str, principal: str, now: datetime, agent_version: str,
                       config_version: str | None, address: str | None, status: dict[str, Any],
                       events: list[Event]) -> tuple[Room | None, list[dict[str, Any]]]:
        """Stores a check-in and hands out queued commands, in one transaction.

        Returns the PC's room (None if unassigned) and its commands, now marked delivered.
        """
        t = iso(now)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO pc (name, principal, first_seen, last_seen, agent_version, config_version, address, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (name) DO UPDATE SET "
                "principal = excluded.principal, first_seen = coalesce(pc.first_seen, excluded.first_seen), "
                "last_seen = excluded.last_seen, agent_version = excluded.agent_version, "
                "config_version = excluded.config_version, address = excluded.address, status = excluded.status",
                (pc, principal, t, t, agent_version, config_version, address, json.dumps(status, ensure_ascii=False)))
            conn.executemany(
                "INSERT OR IGNORE INTO event (id, pc, at, kind, data, received_at) VALUES (?, ?, ?, ?, ?, ?)",
                [(e.id, pc, e.at, e.kind, json.dumps(e.data, ensure_ascii=False), t) for e in events])
            room_row = conn.execute(
                "SELECT room.* FROM pc JOIN room ON room.name = pc.room WHERE pc.name = ?", (pc,)).fetchone()
            commands = conn.execute(
                "SELECT id, kind, until FROM command WHERE pc = ? AND delivered_at IS NULL ORDER BY created_at",
                (pc,)).fetchall()
            conn.executemany("UPDATE command SET delivered_at = ? WHERE id = ?", [(t, c["id"]) for c in commands])
        return (Room(**room_row) if room_row else None,
                [{k: c[k] for k in ("id", "kind", "until") if c[k] is not None} for c in commands])

    # --- Commands and events ---------------------------------------------------------------

    def add_command(self, pc: str, kind: str, now: datetime, until: datetime | None = None) -> str:
        command_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("INSERT INTO command (id, pc, kind, until, created_at) VALUES (?, ?, ?, ?, ?)",
                         (command_id, pc, kind, iso(until) if until else None, iso(now)))
        return command_id

    def events(self, pc: str | None = None, limit: int = 50) -> list[Event]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM event WHERE (? IS NULL OR pc = ?) ORDER BY at DESC LIMIT ?", (pc, pc, limit)).fetchall()
        return [Event(r["id"], r["pc"], r["at"], r["kind"], json.loads(r["data"] or "{}")) for r in rows]

    def prune_events(self, before: datetime) -> int:
        with self.connect() as conn:
            return conn.execute("DELETE FROM event WHERE received_at < ?", (iso(before),)).rowcount


def _pc(row: sqlite3.Row) -> Pc:
    return Pc(row["name"], row["principal"], row["room"], row["first_seen"], row["last_seen"],
              row["agent_version"], row["config_version"], row["address"],
              json.loads(row["status"]) if row["status"] else None)
