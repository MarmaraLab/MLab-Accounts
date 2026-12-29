"""The server's state: rooms and their offline secrets, PCs, queued commands, agent events, the app
catalog and what each PC has installed.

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
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 25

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

# Each entry upgrades the schema from that version to the next. A new database gets _SCHEMA and
# then every step.
_MIGRATIONS = {
    1: """
CREATE TABLE app (
    id         TEXT PRIMARY KEY,             -- winget package ID (ADR 0007)
    name       TEXT NOT NULL,
    version    TEXT NOT NULL,
    sha256     TEXT NOT NULL,                -- the installer, kept in MLAB_PCS_APPS_DIR
    type       TEXT NOT NULL CHECK (type IN ('msi', 'exe')),
    args       TEXT NOT NULL,
    detect     TEXT,                         -- installed-programs key that shows it's installed
    source_url TEXT NOT NULL,
    added_at   TEXT NOT NULL
);

CREATE TABLE pc_app (                        -- each PC's installed-programs list, as last reported
    pc        TEXT NOT NULL,
    key       TEXT NOT NULL,                 -- the registry key's name: winget's product code
    name      TEXT NOT NULL,
    version   TEXT,
    publisher TEXT,
    PRIMARY KEY (pc, key)
);
""",
    2: """
ALTER TABLE pc ADD COLUMN role TEXT NOT NULL DEFAULT 'lab' CHECK (role IN ('lab', 'teacher'));
""",
    3: """
CREATE TABLE activity (                       -- the activity log (ADR 0008), off unless switched on
    id          TEXT PRIMARY KEY,             -- the agent's id, so a resent entry is stored once
    pc          TEXT NOT NULL,
    account     TEXT NOT NULL,                -- DOMAIN\\name, as Windows reports it
    at          TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('sign-in', 'sign-out', 'app-open', 'app-close', 'web')),
    name        TEXT NOT NULL,                -- the app or site
    detail      TEXT,                         -- the app's file, or the app a site was opened in
    received_at TEXT NOT NULL
);
CREATE INDEX activity_account_at ON activity (account, at);
CREATE INDEX activity_pc_at ON activity (pc, at);
CREATE INDEX activity_received ON activity (received_at);

CREATE TABLE activity_lookup (                -- who looked at the activity log, and for what
    at     TEXT NOT NULL,
    by     TEXT NOT NULL,
    query  TEXT NOT NULL,
    rows   INTEGER NOT NULL
);
""",
    4: """
CREATE TABLE setting (                        -- what the dashboard changes (ADR 0009): the activity log's switch
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE room_teacher (                   -- which teachers see which rooms in the dashboard
    room    TEXT NOT NULL REFERENCES room (name) ON DELETE CASCADE,
    account TEXT NOT NULL COLLATE NOCASE,     -- the AD account name, without the domain
    PRIMARY KEY (room, account)
);

CREATE TABLE web_session (                    -- dashboard sign-ins: the cookie holds the ID, this table its hash
    id_hash    TEXT PRIMARY KEY,
    account    TEXT NOT NULL,
    name       TEXT NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('admin', 'teacher')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE change (                         -- every change made from the dashboard or the command line
    at     TEXT NOT NULL,
    by     TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL
);
""",
    5: """
DROP TABLE web_session;
CREATE TABLE web_session (                    -- rebuilt for account admins (ADR 0010): open sessions end, browsers sign in again
    id_hash    TEXT PRIMARY KEY,
    account    TEXT NOT NULL,
    name       TEXT NOT NULL,
    role       TEXT CHECK (role IN ('admin', 'teacher')),   -- NULL: no lab PC role
    accounts   INTEGER NOT NULL DEFAULT 0,                    -- 1: an account admin
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
""",
    6: """
-- 1: signed in with a password through Authelia (ADR 0012), so signing out ends its session too
ALTER TABLE web_session ADD COLUMN password INTEGER NOT NULL DEFAULT 0;
""",
    7: """
-- The room's Veyon private key, PEM (ADR 0006). The server makes one for each room
ALTER TABLE room ADD COLUMN veyon_key TEXT;
""",
    8: """
CREATE TABLE program (                        -- what a room action may start (ADR 0016): a list admins keep
    id       INTEGER PRIMARY KEY AUTOINCREMENT,   -- never reused, so an old page can't start another program
    name     TEXT NOT NULL UNIQUE COLLATE NOCASE,
    command  TEXT NOT NULL,                   -- the command line Veyon runs as the signed-in student
    added_at TEXT NOT NULL
);

CREATE TABLE message (                        -- room messages' texts (ADR 0016), kept MESSAGE_DAYS
    id   INTEGER PRIMARY KEY AUTOINCREMENT,   -- never reused: a change entry points at it
    at   TEXT NOT NULL,
    by   TEXT NOT NULL COLLATE NOCASE,        -- the sender's account
    room TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX message_at ON message (at);

-- A room message's entry points at its text, which goes after MESSAGE_DAYS
ALTER TABLE change ADD COLUMN message INTEGER;
""",
    9: """
CREATE TABLE win_update (                     -- Windows updates agents reported (ADR 0018)
    id         TEXT PRIMARY KEY,              -- Windows Update's own ID, the same on every PC
    title      TEXT NOT NULL,                 -- in the language of the first PC that reported it
    kb         TEXT,
    build      TEXT,                          -- the Windows build a monthly update brings
    published  TEXT,
    security   INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL,                 -- the wait starts here
    state      TEXT,                          -- released or held, NULL while nobody decided
    reason     TEXT,                          -- why the server held it
    decided_at TEXT
);

CREATE TABLE pc_update (                      -- what each PC lacks, as last reported
    pc        TEXT NOT NULL,
    update_id TEXT NOT NULL,
    PRIMARY KEY (pc, update_id)
);

ALTER TABLE pc ADD COLUMN build TEXT;
ALTER TABLE pc ADD COLUMN build_since TEXT;

-- Set when the agent restarts the PC for updates, until its next check-in
ALTER TABLE pc ADD COLUMN update_restart_at TEXT;
ALTER TABLE pc ADD COLUMN update_restart_ids TEXT
""",
    10: """
CREATE TABLE pc_program (                     -- each PC's Start menu, as last reported (ADR 0016)
    pc      TEXT NOT NULL,
    name    TEXT NOT NULL,
    command TEXT NOT NULL,
    PRIMARY KEY (pc, command)
);
""",
    11: """
CREATE TABLE shared_file (                    -- files admins share (ADR 0025), kept in MLAB_PCS_FILES_DIR
    id         TEXT PRIMARY KEY,              -- random: whoever has a public file's link has the file
    name       TEXT NOT NULL,
    size       INTEGER NOT NULL,
    access     TEXT NOT NULL CHECK (access IN ('public', 'staff', 'admins')),
    by         TEXT NOT NULL,
    added_at   TEXT NOT NULL,
    expires_at TEXT,                          -- NULL: until it's deleted
    complete   INTEGER NOT NULL DEFAULT 0,    -- 0 while it's being uploaded
    downloads  INTEGER NOT NULL DEFAULT 0
);
""",
    12: """
CREATE TABLE profile (                        -- what staff keep about themselves (ADR 0026)
    account       TEXT PRIMARY KEY COLLATE NOCASE,
    second_factor INTEGER NOT NULL DEFAULT 0,  -- 1: a password alone doesn't let them in. Authelia holds the secret
    photo         BLOB,                        -- a small JPEG
    photo_at      TEXT
);
""",
    13: """
-- 1: the person or an admin set second_factor here. What Authelia still has then no longer counts
ALTER TABLE profile ADD COLUMN decided INTEGER NOT NULL DEFAULT 0;

-- 1: must turn a second factor on before anything else (MLAB_PCS_OIDC_MFA)
ALTER TABLE web_session ADD COLUMN limited INTEGER NOT NULL DEFAULT 0
""",
    14: """
CREATE TABLE student_flag (                   -- what staff flagged about a student (ADR 0027), kept until it's cleared
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    account  TEXT NOT NULL COLLATE NOCASE,
    at       TEXT NOT NULL,
    by       TEXT NOT NULL,
    note     TEXT NOT NULL DEFAULT '',
    activity TEXT,                            -- the activity log entry it's a copy of: the log's own is deleted in time
    pc       TEXT,
    seen_at  TEXT,
    kind     TEXT,
    name     TEXT,
    detail   TEXT,
    UNIQUE (account, activity)
)
""",
    15: """
-- The connected app it's for (ADR 0028), empty for the dashboard
ALTER TABLE web_session ADD COLUMN app TEXT NOT NULL DEFAULT ''
""",
    16: """
-- A third role, 'general' (ADR 0029). SQLite can't change a column's CHECK, so the column is made again.
ALTER TABLE pc RENAME COLUMN role TO old_role;
ALTER TABLE pc ADD COLUMN role TEXT NOT NULL DEFAULT 'lab' CHECK (role IN ('lab', 'teacher', 'general'));
UPDATE pc SET role = old_role;
ALTER TABLE pc DROP COLUMN old_role
""",
    17: """
CREATE TABLE account_change (                 -- students' accounts deleted or renamed (ADR 0030), as the registry listed them
    id           TEXT PRIMARY KEY,
    at           TEXT NOT NULL,
    username     TEXT NOT NULL COLLATE NOCASE,
    new_username TEXT                         -- NULL: deleted
)
""",
    18: """
CREATE TABLE remote_command (                 -- commands and SSH an admin asked of a PC (ADR 0032), kept REMOTE_DAYS
    id           TEXT PRIMARY KEY,
    pc           TEXT NOT NULL,
    by           TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('run', 'ssh-open', 'ssh-close')),
    script       TEXT NOT NULL,               -- ssh-open: the public key that may come in
    seconds      INTEGER NOT NULL,            -- how long it may run, or SSH stay open
    created_at   TEXT NOT NULL,
    until        TEXT NOT NULL,               -- not picked up by then: never
    delivered_at TEXT,
    finished_at  TEXT,
    exit_code    INTEGER,
    output       TEXT,
    truncated    INTEGER NOT NULL DEFAULT 0,
    error        TEXT
);
CREATE INDEX remote_command_pc ON remote_command (pc, created_at);
-- 1: signed in with a second factor
ALTER TABLE web_session ADD COLUMN strong INTEGER NOT NULL DEFAULT 0
""",
    19: """
CREATE TABLE pc_admin (                       -- Windows administrators of PCs (ADR 0034), staff only
    account TEXT NOT NULL COLLATE NOCASE,
    scope   TEXT NOT NULL,                    -- pc, room or all
    target  TEXT NOT NULL,                    -- the PC's or the room's name, empty for all
    at      TEXT NOT NULL,
    PRIMARY KEY (account, scope, target)
)
""",
    20: """
CREATE TABLE wallpaper (                      -- pictures for PCs (ADR 0035), their files in wallpapers.Gallery's folder
    id       TEXT PRIMARY KEY,                -- the JPEG's SHA-256
    name     TEXT NOT NULL,
    size     INTEGER NOT NULL,
    by       TEXT NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE wallpaper_use (                  -- who gets which
    scope     TEXT NOT NULL CHECK (scope IN ('all', 'role', 'room', 'pc')),
    target    TEXT NOT NULL,                  -- the role, the room's or the PC's name, empty for all
    wallpaper TEXT NOT NULL REFERENCES wallpaper (id) ON DELETE CASCADE,
    PRIMARY KEY (scope, target)
)
""",
    21: """
CREATE TABLE pin (                            -- apps people pinned on the start page (ADR 0037)
    account  TEXT NOT NULL COLLATE NOCASE,
    app      TEXT NOT NULL,
    position INTEGER NOT NULL,
    at       TEXT NOT NULL,
    PRIMARY KEY (account, app)
)
""",
    22: """
ALTER TABLE web_session RENAME TO web_session_22;
CREATE TABLE web_session (                    -- rebuilt for students (ADR 0038), whose sessions are never for the dashboard
    id_hash    TEXT PRIMARY KEY,
    account    TEXT NOT NULL,
    name       TEXT NOT NULL,
    role       TEXT CHECK (role IN ('admin', 'teacher') OR (role = 'student' AND app != '')),
    accounts   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    password   INTEGER NOT NULL DEFAULT 0,
    limited    INTEGER NOT NULL DEFAULT 0,
    app        TEXT NOT NULL DEFAULT '',
    strong     INTEGER NOT NULL DEFAULT 0
);
INSERT INTO web_session (id_hash, account, name, role, accounts, created_at, expires_at, password, limited, app, strong)
    SELECT id_hash, account, name, role, accounts, created_at, expires_at, password, limited, app, strong FROM web_session_22;
DROP TABLE web_session_22
""",
    23: """
DROP TABLE web_session;
CREATE TABLE device (                         -- a sign-in in one browser (ADR 0039), rebuilt from what sessions had: everyone signs in once more
    id           TEXT PRIMARY KEY,
    account      TEXT NOT NULL COLLATE NOCASE,
    name         TEXT NOT NULL,
    role         TEXT CHECK (role IN ('admin', 'teacher', 'student')),   -- NULL: only manages accounts
    accounts     INTEGER NOT NULL DEFAULT 0,
    label        TEXT NOT NULL,               -- the browser and system
    kept         INTEGER NOT NULL DEFAULT 0,  -- 1: stays signed in
    password     INTEGER NOT NULL DEFAULT 0,  -- 1: through Authelia, so signing out ends its session too
    limited      INTEGER NOT NULL DEFAULT 0,  -- 1: must turn a second factor on before anything else
    created_at   TEXT NOT NULL,
    used_at      TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    code_at      TEXT,                        -- when a second factor was last given here
    password_set TEXT NOT NULL DEFAULT '',    -- AD's pwdLastSet then: another value ends the sign-in
    checked_at   TEXT NOT NULL                -- when AD was last asked about them
);
CREATE INDEX device_account ON device (account);
CREATE TABLE web_session (                    -- a device's cookie for one site: it holds the ID, this table its hash
    id_hash    TEXT PRIMARY KEY,
    device     TEXT NOT NULL REFERENCES device (id) ON DELETE CASCADE,
    app        TEXT NOT NULL,                 -- empty for the dashboard, or the start page or a connected app
    created_at TEXT NOT NULL
);
CREATE INDEX web_session_device ON web_session (device)
""",
    24: """
CREATE TABLE passkey (                        -- passkeys that count (ADR 0039): Authelia has the keys and checks them, but only this says whose are still wanted
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    account    TEXT NOT NULL COLLATE NOCASE,
    public     INTEGER NOT NULL,              -- 1: for the sign-in page's public address, 0: for the one inside. Browsers keep them apart
    name       TEXT NOT NULL,                 -- the browser and system it was made in
    kid        TEXT NOT NULL,                 -- its ID, by which Authelia's list is compared with this one
    password_set TEXT NOT NULL,               -- AD's pwdLastSet then: another password ends it, as it ends the sign-ins
    created_at TEXT NOT NULL
);
CREATE INDEX passkey_account ON passkey (account)
""",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(t: str) -> datetime:
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Room:
    name: str
    secret: str
    created_at: str
    rotated_at: str | None
    veyon_key: str | None = None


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
    role: str = "lab"                        # lab, teacher (the teacher's PC in a room) or general (ADR 0029)
    build: str | None = None                 # Windows' build, such as 26300.10251
    build_since: str | None = None


@dataclass(frozen=True)
class WinUpdate:
    id: str
    title: str
    kb: str | None
    build: str | None
    published: str | None
    security: bool
    first_seen: str = ""
    state: str | None = None                 # released, held, or None: nobody decided
    reason: str | None = None


@dataclass(frozen=True)
class App:
    id: str
    name: str
    version: str
    sha256: str
    type: str
    args: str
    detect: str | None
    source_url: str
    added_at: str


@dataclass(frozen=True)
class InstalledApp:
    key: str
    name: str
    version: str | None
    publisher: str | None


@dataclass(frozen=True)
class AppProgress:
    """A PC's latest install event for one app."""
    pc: str
    app: str            # the winget ID, as the agent sent it
    version: str
    kind: str           # app-installing, app-installed or app-failed
    error: str | None


@dataclass(frozen=True)
class Event:
    id: str
    pc: str
    at: str
    kind: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Activity:
    id: str
    pc: str
    account: str
    at: str
    kind: str
    name: str
    detail: str | None = None


@dataclass(frozen=True)
class Flag:
    id: int
    account: str
    at: str
    by: str
    note: str
    activity: str | None = None
    pc: str | None = None
    seen_at: str | None = None
    kind: str | None = None
    name: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ActivityLookup:
    at: str
    by: str
    query: str
    rows: int


STRONG = timedelta(hours=12)                 # how long a second factor counts for what needs one (ADR 0039)


@dataclass(frozen=True)
class Device:
    """A sign-in in one browser (ADR 0039)."""
    id: str
    account: str
    name: str
    role: str | None
    accounts: bool
    label: str
    kept: bool
    password: bool
    limited: bool
    created_at: str
    used_at: str
    expires_at: str
    code_at: str | None
    password_set: str
    checked_at: str


@dataclass(frozen=True)
class Passkey:
    id: int
    account: str
    public: bool
    name: str
    kid: str
    password_set: str
    created_at: str


@dataclass(frozen=True)
class WebSession:
    """A device's cookie at one site, with whose device it is."""
    account: str
    name: str
    role: str | None                         # admin, teacher, student, or None: no lab PC role
    accounts: bool                           # an account admin (ADR 0010)
    password: bool                           # signed in with a password through Authelia (ADR 0012)
    limited: bool                            # must turn a second factor on before anything else (ADR 0026)
    strong: bool                             # gave a second factor within STRONG
    device: str
    kept: bool
    used_at: str
    checked_at: str

    @property
    def master(self) -> bool:
        """Both a lab PC admin and an account admin: may do what else takes a shell on the server (ADR 0026)."""
        return self.role == "admin" and self.accounts


@dataclass(frozen=True)
class Change:
    at: str
    by: str
    action: str
    detail: str
    message: int | None = None               # a room message's text, while it's kept (ADR 0016)


@dataclass(frozen=True)
class Program:
    """A program a room action may start (ADR 0016)."""
    id: int
    name: str
    command: str
    added_at: str


@dataclass(frozen=True)
class Message:
    """A room message's text (ADR 0016). Not in repr: texts are never logged."""
    id: int
    at: str
    by: str
    room: str
    text: str = field(repr=False)


# Lookups of the activity log, and the record of changes, are kept for a year.
LOOKUP_DAYS = 365
# Room messages' texts, so the school can check what was sent: a message can name a student (ADR 0016).
MESSAGE_DAYS = 7


@dataclass(frozen=True)
class SharedFile:
    id: str
    name: str
    size: int
    access: str
    by: str
    added_at: str
    expires_at: str | None
    complete: bool = False
    downloads: int = 0


@dataclass(frozen=True)
class RemoteCommand:
    """What an admin asked of a PC (ADR 0032)."""
    id: str
    pc: str
    by: str
    kind: str
    script: str
    seconds: int
    created_at: str
    until: str
    delivered_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    output: str | None = None
    truncated: bool = False
    error: str | None = None


@dataclass(frozen=True)
class AgentRollout:
    """Who gets the server's agent (ADR 0017)."""
    test_pcs: tuple[str, ...] = ()
    released: str | None = None      # the hash of the exe every PC may have


@dataclass(frozen=True)
class Wallpaper:
    """A picture admins can give to PCs (ADR 0035)."""
    id: str                          # the JPEG's SHA-256
    name: str
    size: int
    by: str
    added_at: str


class Database:
    def __init__(self, path: Path):
        self.path = path
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with self.connect() as conn:
                conn.executescript(_SCHEMA)
                conn.execute("INSERT INTO meta VALUES ('schema_version', '1')")
                conn.execute("PRAGMA journal_mode=WAL")
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            version = int(row[0]) if row else None
            if version is None or version > SCHEMA_VERSION:
                raise RuntimeError(f"{path}: unexpected schema version {version}")
        while version < SCHEMA_VERSION:
            # One transaction per migration, with its version bump: Python's sqlite3 runs CREATE
            # TABLE outside its implicit transactions, so a failed migration would leave half its
            # tables behind and fail again at every start.
            conn = sqlite3.connect(path, timeout=10, isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                if int(conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]) == version:
                    for statement in _MIGRATIONS[version].split(";"):
                        if statement.strip():
                            conn.execute(statement)
                    conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(version + 1),))
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()
            version += 1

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

    def add_room(self, name: str, secret: str, now: datetime, veyon_key: str | None = None) -> bool:
        """False if there's one with this name already."""
        with self.connect() as conn:
            return conn.execute("INSERT INTO room (name, secret, created_at, veyon_key) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT (name) DO NOTHING", (name, secret, iso(now), veyon_key)).rowcount == 1

    def set_room_veyon_key(self, name: str, private_pem: str) -> bool:
        with self.connect() as conn:
            return conn.execute("UPDATE room SET veyon_key = ? WHERE name = ?", (private_pem, name)).rowcount == 1

    def rooms_without_veyon_key(self) -> list[str]:
        with self.connect() as conn:
            return [r[0] for r in conn.execute("SELECT name FROM room WHERE veyon_key IS NULL ORDER BY name")]

    def rotate_room(self, name: str, secret: str, now: datetime) -> bool:
        with self.connect() as conn:
            cur = conn.execute("UPDATE room SET secret = ?, rotated_at = ? WHERE name = ?", (secret, iso(now), name))
            return cur.rowcount == 1

    def remove_room(self, name: str) -> bool:
        with self.connect() as conn:
            conn.execute("DELETE FROM pc_admin WHERE scope = 'room' AND target = ?", (name,))
            conn.execute("DELETE FROM wallpaper_use WHERE scope = 'room' AND target = ?", (name,))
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
        return [(Room(r["name"], r["secret"], r["created_at"], r["rotated_at"], r["veyon_key"]), r["pcs"]) for r in rows]

    # --- PCs -----------------------------------------------------------------------------

    def assign(self, pc: str, room: str | None) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO pc (name, room) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET room = excluded.room",
                         (pc, room))

    def set_role(self, pc: str, role: str) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO pc (name, role) VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET role = excluded.role",
                         (pc, role))

    def forget(self, pc: str) -> bool:
        """Removes a PC, its installed-programs list and its undelivered commands. Its events stay,
        as history. A PC that checks in again comes back, in no room."""
        with self.connect() as conn:
            conn.execute("DELETE FROM pc_app WHERE pc = ?", (pc,))
            conn.execute("DELETE FROM pc_program WHERE pc = ?", (pc,))
            conn.execute("DELETE FROM pc_update WHERE pc = ?", (pc,))
            conn.execute("DELETE FROM command WHERE pc = ? AND delivered_at IS NULL", (pc,))
            conn.execute("DELETE FROM remote_command WHERE pc = ?", (pc,))
            conn.execute("DELETE FROM pc_admin WHERE scope = 'pc' AND target = ?", (pc,))
            conn.execute("DELETE FROM wallpaper_use WHERE scope = 'pc' AND target = ?", (pc,))
            return conn.execute("DELETE FROM pc WHERE name = ?", (pc,)).rowcount == 1

    def pc(self, name: str) -> Pc | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM pc WHERE name = ?", (name,)).fetchone()
        return _pc(row) if row else None

    def pcs(self) -> list[Pc]:
        with self.connect() as conn:
            return [_pc(r) for r in conn.execute("SELECT * FROM pc ORDER BY room, name")]

    def record_checkin(self, pc: str, principal: str, now: datetime, agent_version: str,
                       config_version: str | None, address: str | None, status: dict[str, Any],
                       events: list[Event], installed: list[InstalledApp] | None = None,
                       activity: list[Activity] | None = None,
                       ) -> tuple[Room | None, list[dict[str, Any]]]:
        """Stores a check-in and hands out queued commands, in one transaction.

        `installed` replaces the PC's installed-programs list; None keeps the last one (agents
        send it only when it changed). Returns the PC's room (None if unassigned) and its
        commands, now marked delivered.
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
            conn.executemany(
                "INSERT OR IGNORE INTO activity (id, pc, account, at, kind, name, detail, received_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(a.id, pc, a.account, a.at, a.kind, a.name, a.detail, t)
                 for a in self._after_changes(conn, activity or [])])
            if installed is not None:
                conn.execute("DELETE FROM pc_app WHERE pc = ?", (pc,))
                conn.executemany(
                    "INSERT OR IGNORE INTO pc_app (pc, key, name, version, publisher) VALUES (?, ?, ?, ?, ?)",
                    [(pc, a.key, a.name, a.version, a.publisher) for a in installed])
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

    # --- Remote commands (ADR 0032) --------------------------------------------------------

    def add_remote(self, pc: str, by: str, kind: str, script: str, seconds: int, now: datetime, until: datetime) -> str:
        command_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("INSERT INTO remote_command (id, pc, by, kind, script, seconds, created_at, until) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (command_id, pc, by, kind, script, seconds, iso(now), iso(until)))
        return command_id

    def take_remote(self, pc: str, now: datetime) -> list[RemoteCommand]:
        """Those waiting for this PC, now marked as handed out: each is handed out once."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM remote_command WHERE pc = ? AND delivered_at IS NULL AND finished_at IS NULL "
                                "AND until >= ? ORDER BY rowid LIMIT 10", (pc, iso(now))).fetchall()
            conn.executemany("UPDATE remote_command SET delivered_at = ? WHERE id = ?", [(iso(now), r["id"]) for r in rows])
        return [_remote(r) for r in rows]

    def finish_remote(self, pc: str, command_id: str, now: datetime, exit_code: int | None = None, output: str = "",
                      truncated: bool = False, error: str | None = None) -> bool:
        """Only what was asked of this very PC, and only once."""
        with self.connect() as conn:
            return conn.execute(
                "UPDATE remote_command SET finished_at = ?, exit_code = ?, output = ?, truncated = ?, error = ? "
                "WHERE id = ? AND pc = ? AND delivered_at IS NOT NULL AND finished_at IS NULL",
                (iso(now), exit_code, output, int(truncated), error, command_id, pc)).rowcount == 1

    def ssh_ended(self, pc: str, now: datetime, error: str | None) -> None:
        """SSH closed or couldn't be opened. The PC tells of it as an event, about the last one asked of it."""
        with self.connect() as conn:
            conn.execute("UPDATE remote_command SET finished_at = ?, error = ? WHERE finished_at IS NULL AND id = ("
                         "SELECT id FROM remote_command WHERE pc = ? AND kind = 'ssh-open' AND delivered_at IS NOT NULL "
                         "ORDER BY rowid DESC LIMIT 1)", (iso(now), error, pc))

    def remote_since(self, pc: str, since: datetime) -> bool:
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM remote_command WHERE pc = ? AND max(created_at, coalesce(finished_at, '')) > ? "
                                "LIMIT 1", (pc, iso(since))).fetchone() is not None

    def remote(self, pc: str, limit: int = 20) -> list[RemoteCommand]:
        """Newest first."""
        with self.connect() as conn:
            return [_remote(r) for r in conn.execute(
                "SELECT * FROM remote_command WHERE pc = ? ORDER BY rowid DESC LIMIT ?", (pc, limit))]

    def prune_remote(self, before: datetime) -> int:
        with self.connect() as conn:
            return conn.execute("DELETE FROM remote_command WHERE created_at < ?", (iso(before),)).rowcount

    def events(self, pc: str | None = None, limit: int = 50) -> list[Event]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM event WHERE (? IS NULL OR pc = ?) ORDER BY at DESC LIMIT ?", (pc, pc, limit)).fetchall()
        return [Event(r["id"], r["pc"], r["at"], r["kind"], json.loads(r["data"] or "{}")) for r in rows]

    def app_progress(self) -> list[AppProgress]:
        """Each PC's latest install event for each app: what its agent is doing, or last did, with it."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT pc, app, version, kind, error FROM ("
                "  SELECT pc, kind, json_extract(data, '$.id') AS app, json_extract(data, '$.version') AS version,"
                "    json_extract(data, '$.error') AS error,"
                "    row_number() OVER (PARTITION BY pc, lower(json_extract(data, '$.id'))"
                "                       ORDER BY at DESC, received_at DESC) AS n"
                "  FROM event WHERE kind IN ('app-installing', 'app-installed', 'app-failed')"
                ") WHERE n = 1 AND app IS NOT NULL").fetchall()
        return [AppProgress(r["pc"], r["app"], r["version"] or "", r["kind"], r["error"]) for r in rows]

    # --- Activity log (ADR 0008) -------------------------------------------------------------

    def activity(self, account: str | None = None, pc: str | None = None, since: datetime | None = None,
                 until: datetime | None = None, kinds: set[str] | None = None, limit: int = 500,
                 pcs: list[str] | None = None) -> list[Activity]:
        """The newest `limit` entries that match, oldest first. `account` matches DOMAIN\\name or name;
        `pcs`, when given, limits them to those PCs."""
        where, params = [], []
        if account:
            where.append("(lower(account) = lower(?) OR lower(account) LIKE '%\\' || lower(?))")
            params += [account, account]
        if pc:
            where.append("pc = ?")
            params.append(pc)
        if pcs is not None:
            where.append(f"pc IN ({', '.join('?' * len(pcs))})" if pcs else "0")
            params += pcs
        if since:
            where.append("at >= ?")
            params.append(iso(since))
        if until:
            where.append("at < ?")
            params.append(iso(until))
        if kinds is not None:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})" if kinds else "0")
            params += sorted(kinds)
        sql = ("SELECT id, pc, account, at, kind, name, detail FROM activity"
               + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY at DESC, rowid DESC LIMIT ?")
        with self.connect() as conn:
            rows = conn.execute(sql, [*params, limit]).fetchall()
        return [Activity(*row) for row in reversed(rows)]

    def activity_entry(self, entry_id: str) -> Activity | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, pc, account, at, kind, name, detail FROM activity WHERE id = ?",
                               (entry_id,)).fetchone()
        return Activity(*row) if row else None

    # Deleted and renamed accounts (ADR 0030) ------------------------------------------------

    def change_account(self, change_id: str, at: datetime, username: str, new_username: str | None) -> bool:
        """Deletes or renames what's kept under the username, up to `at`: later entries are the next holder's.
        False if it was done before."""
        with self.connect() as conn:
            if not conn.execute("INSERT OR IGNORE INTO account_change VALUES (?, ?, ?, ?)",
                                (change_id, iso(at), username, new_username)).rowcount:
                return False
            mine = "(lower(account) = lower(?) OR lower(account) LIKE '%\\' || lower(?)) AND at <= ?"
            if new_username is None:
                conn.execute(f"DELETE FROM activity WHERE {mine}", (username, username, iso(at)))
                conn.execute("DELETE FROM student_flag WHERE account = ? AND at <= ?", (username, iso(at)))
                conn.execute("DELETE FROM pc_admin WHERE account = ? AND at <= ?", (username, iso(at)))
                conn.execute("DELETE FROM pin WHERE account = ? AND at <= ?", (username, iso(at)))
                conn.execute("DELETE FROM change WHERE by = ? COLLATE NOCASE AND at <= ?", (username, iso(at)))
            else:
                conn.execute("UPDATE activity SET account = substr(account, 1, length(account) - length(?)) || ? "
                             f"WHERE {mine}", (username, new_username, username, username, iso(at)))
                conn.execute("UPDATE student_flag SET account = ? WHERE account = ? AND at <= ?",
                             (new_username, username, iso(at)))
                conn.execute("UPDATE OR REPLACE pc_admin SET account = ? WHERE account = ? AND at <= ?",
                             (new_username, username, iso(at)))
                conn.execute("UPDATE OR REPLACE pin SET account = ? WHERE account = ? AND at <= ?",
                             (new_username, username, iso(at)))
                conn.execute("UPDATE change SET by = ? WHERE by = ? COLLATE NOCASE AND at <= ?", (new_username, username, iso(at)))
            # In connected apps and on the start page (ADR 0038): under the new name they sign in again.
            conn.execute("DELETE FROM device WHERE account = ? AND created_at <= ?", (username, iso(at)))
            # Authelia knows them by the old name, which may be someone else's by the time one is used.
            conn.execute("DELETE FROM passkey WHERE account = ? AND created_at <= ?", (username, iso(at)))
        return True

    def changed_accounts(self) -> list[str]:
        """Usernames deleted or renamed that still have log entries, in the order it happened: whoever was signed
        in then keeps being reported under the old name."""
        with self.connect() as conn:
            names = [name for name, in conn.execute(
                "SELECT username FROM account_change GROUP BY username ORDER BY max(at), max(rowid)")]
            logged = {account.rpartition("\\")[2].lower() for account, in conn.execute("SELECT DISTINCT account FROM activity")}
        # A rename can bring entries under a later name, so those are looked at too.
        return names if logged & {name.lower() for name in names} else []

    def finish_change(self, username: str) -> int:
        """Applies the username's last change to what came after it. Only for a name no account has now."""
        with self.connect() as conn:
            row = conn.execute("SELECT new_username FROM account_change WHERE username = ? ORDER BY at DESC, rowid DESC",
                               (username,)).fetchone()
            if row is None:
                return 0
            mine = "lower(account) = lower(?) OR lower(account) LIKE '%\\' || lower(?)"
            if row[0] is None:
                return conn.execute(f"DELETE FROM activity WHERE {mine}", (username, username)).rowcount
            return conn.execute("UPDATE activity SET account = substr(account, 1, length(account) - length(?)) || ? "
                                f"WHERE {mine}", (username, row[0], username, username)).rowcount

    @staticmethod
    def _after_changes(conn: sqlite3.Connection, entries: list[Activity]) -> list[Activity]:
        """What a PC sent late, from before an account was deleted or renamed: dropped, or under the new name."""
        changes = conn.execute("SELECT at, username, new_username FROM account_change ORDER BY at, rowid").fetchall()
        if not changes:
            return entries
        kept = []
        for entry in entries:
            domain, slash, name = entry.account.rpartition("\\")
            for at, username, new_username in changes:
                if name.casefold() == username.casefold() and entry.at <= at:
                    name = new_username
                    if name is None:
                        break
            if name is not None:
                kept.append(replace(entry, account=domain + slash + name))
        return kept

    # Flags on students (ADR 0027) ---------------------------------------------------------

    def flags(self) -> list[Flag]:
        """Everyone's, newest first."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, account, at, by, note, activity, pc, seen_at, kind, name, detail "
                                "FROM student_flag ORDER BY id DESC").fetchall()
        return [Flag(*row) for row in rows]

    def add_flag(self, account: str, now: datetime, by: str, note: str, seen: Activity | None, most: int) -> str | None:
        """None when it's added, else why not: "full" or "there"."""
        with self.connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM student_flag WHERE account = ?", (account,)).fetchone()[0] >= most:
                return "full"
            copy = (seen.id, seen.pc, seen.at, seen.kind, seen.name, seen.detail) if seen else (None,) * 6
            added = conn.execute("INSERT OR IGNORE INTO student_flag (account, at, by, note, activity, pc, seen_at, kind, name, "
                                 "detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (account, iso(now), by, note, *copy)).rowcount
        return None if added else "there"

    def clear_flags(self, account: str | None = None, flag_id: int | None = None) -> int:
        """One entry, all of a student's, or everyone's. Returns how many are gone."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM student_flag WHERE (? IS NULL OR account = ?) AND (? IS NULL OR id = ?)",
                                (account, account, flag_id, flag_id)).rowcount

    def log_activity_lookup(self, at: datetime, by: str, query: str, rows: int) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO activity_lookup (at, by, query, rows) VALUES (?, ?, ?, ?)",
                         (iso(at), by, query, rows))

    def activity_lookups(self, limit: int = 50) -> list[ActivityLookup]:
        with self.connect() as conn:
            rows = conn.execute("SELECT at, by, query, rows FROM activity_lookup ORDER BY rowid DESC LIMIT ?",
                                (limit,)).fetchall()
        return [ActivityLookup(*row) for row in reversed(rows)]

    def prune_activity(self, before: datetime, kinds: set[str], now: datetime) -> int:
        """Deletes entries received before `before`, and every entry of a part that's off.
        Lookups of the log go after LOOKUP_DAYS."""
        kept = ", ".join("?" * len(kinds)) or "''"  # no part on: every entry goes
        with self.connect() as conn:
            removed = conn.execute(f"DELETE FROM activity WHERE received_at < ? OR kind NOT IN ({kept})",
                                   (iso(before), *sorted(kinds))).rowcount
            conn.execute("DELETE FROM account_change WHERE at < ?", (iso(before),))
            conn.execute("DELETE FROM activity_lookup WHERE at < ?", (iso(now - timedelta(days=LOOKUP_DAYS)),))
            conn.execute("DELETE FROM change WHERE at < ?", (iso(now - timedelta(days=LOOKUP_DAYS)),))
            conn.execute("DELETE FROM device WHERE expires_at < ?", (iso(now),))
        return removed

    # --- Dashboard (ADR 0009) ------------------------------------------------------------

    def activity_parts(self) -> tuple[str, ...]:
        """The activity log's parts switched on, before MLAB_PCS_ACTIVITY_ALLOWED limits them."""
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM setting WHERE key = 'activity'").fetchone()
        return tuple(part for part in (row[0] if row else "").split(",") if part)

    def record_updates(self, pc: str, build: str | None, missing: list[WinUpdate] | None, now: datetime) -> None:
        """A PC's Windows build, and the updates it lacks (None: as last reported)."""
        t = iso(now)
        with self.connect() as conn:
            if build:
                conn.execute("UPDATE pc SET build_since = CASE WHEN build IS ? THEN build_since ELSE ? END, build = ? "
                             "WHERE name = ?", (build, t, build, pc))
            if missing is None:
                return
            conn.executemany(
                "INSERT INTO win_update (id, title, kb, build, published, security, first_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
                [(u.id, u.title, u.kb, u.build, u.published, u.security, t) for u in missing])
            conn.execute("DELETE FROM pc_update WHERE pc = ?", (pc,))
            conn.executemany("INSERT OR IGNORE INTO pc_update (pc, update_id) VALUES (?, ?)", [(pc, u.id) for u in missing])

    def pc_updates(self, pc: str) -> tuple[str | None, list[WinUpdate]]:
        """Since when the PC has had its build, and the updates it lacks."""
        with self.connect() as conn:
            row = conn.execute("SELECT build_since FROM pc WHERE name = ?", (pc,)).fetchone()
            rows = conn.execute("SELECT win_update.* FROM pc_update JOIN win_update ON win_update.id = update_id "
                                "WHERE pc = ?", (pc,)).fetchall()
        return row["build_since"] if row else None, [_win_update(r) for r in rows]

    def win_updates(self) -> list[tuple[WinUpdate, list[str]]]:
        """Every update a PC lacks or someone decided on, newest first, with the PCs that lack it."""
        with self.connect() as conn:
            updates = [_win_update(r) for r in conn.execute("SELECT * FROM win_update ORDER BY first_seen DESC, title")]
            missing: dict[str, list[str]] = {}
            for pc, update in conn.execute("SELECT pc, update_id FROM pc_update"):
                missing.setdefault(update, []).append(pc)
        return [(u, missing.get(u.id, [])) for u in updates]

    def decide_update(self, update: str, state: str | None, now: datetime) -> WinUpdate | None:
        """An admin's word on an update: released, held, or None to leave it to the setting."""
        with self.connect() as conn:
            conn.execute("UPDATE win_update SET state = ?, reason = NULL, decided_at = ? WHERE id = ?", (state, iso(now), update))
            row = conn.execute("SELECT * FROM win_update WHERE id = ?", (update,)).fetchone()
        return _win_update(row) if row else None

    def hold_update(self, update: str, reason: str, now: datetime) -> WinUpdate | None:
        """Holds an update nobody decided on. None: there's nothing to hold."""
        with self.connect() as conn:
            done = conn.execute("UPDATE win_update SET state = 'held', reason = ?, decided_at = ? "
                                "WHERE id = ? AND state IS NULL", (reason, iso(now), update)).rowcount
            row = conn.execute("SELECT * FROM win_update WHERE id = ?", (update,)).fetchone()
        return _win_update(row) if done else None

    def set_update_restart(self, pc: str, at: datetime | None, ids: list[str]) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE pc SET update_restart_at = ?, update_restart_ids = ? WHERE name = ? "
                         "AND (update_restart_at IS NOT NULL OR ? IS NOT NULL)",
                         (iso(at) if at else None, ",".join(ids) or None, pc, iso(at) if at else None))

    def lost_restarts(self, before: datetime) -> list[tuple[str, list[str]]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT name, update_restart_ids FROM pc WHERE update_restart_at <= ?", (iso(before),)).fetchall()
        return [(r[0], (r[1] or "").split(",")) for r in rows]

    def update_mode(self) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM setting WHERE key = 'update-mode'").fetchone()
        return row[0] if row else "auto"

    def set_update_mode(self, mode: str) -> None:
        self._set("update-mode", mode)

    def agent_rollout(self) -> AgentRollout:
        with self.connect() as conn:
            rows = dict(conn.execute("SELECT key, value FROM setting WHERE key IN ('agent-test-pcs', 'agent-released')").fetchall())
        return AgentRollout(tuple(pc for pc in rows.get("agent-test-pcs", "").split(",") if pc),
                            rows.get("agent-released") or None)

    def set_agent_test_pcs(self, pcs: list[str]) -> None:
        self._set("agent-test-pcs", ",".join(sorted(set(pcs))))

    def set_agent_released(self, sha256: str | None) -> None:
        self._set("agent-released", sha256 or "")

    def _set(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO setting (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))

    def set_activity_parts(self, parts: tuple[str, ...]) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO setting (key, value) VALUES ('activity', ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (",".join(parts),))

    def room_teachers(self) -> dict[str, list[str]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT room, account FROM room_teacher ORDER BY room, account").fetchall()
        teachers: dict[str, list[str]] = {}
        for room, account in rows:
            teachers.setdefault(room, []).append(account)
        return teachers

    def set_room_teachers(self, room: str, accounts: list[str]) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM room_teacher WHERE room = ?", (room,))
            conn.executemany("INSERT OR IGNORE INTO room_teacher (room, account) VALUES (?, ?)",
                             [(room, account) for account in accounts])

    # --- Windows administrators of PCs (ADR 0034) ---------------------------------------------

    def pc_admins(self) -> dict[str, dict[str, Any]]:
        """Each account that is one somewhere: {"all": bool, "rooms": [...], "pcs": [...]}."""
        with self.connect() as conn:
            rows = conn.execute("SELECT account, scope, target FROM pc_admin ORDER BY account, scope, target").fetchall()
        found: dict[str, dict[str, Any]] = {}
        for account, scope, target in rows:
            mine = found.setdefault(account, {"all": False, "rooms": [], "pcs": []})
            if scope == "all":
                mine["all"] = True
            else:
                mine[f"{scope}s"].append(target)
        return found

    def set_pc_admin(self, account: str, everywhere: bool, rooms: list[str], pcs: list[str], now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM pc_admin WHERE account = ?", (account,))
            conn.executemany("INSERT INTO pc_admin (account, scope, target, at) VALUES (?, ?, ?, ?)",
                             [(account, scope, target, iso(now)) for scope, target in
                              [*([("all", "")] if everywhere else []), *(("room", r) for r in rooms), *(("pc", p) for p in pcs)]])

    def admins_of(self, pc: str) -> list[str]:
        with self.connect() as conn:
            return [name for name, in conn.execute(
                "SELECT DISTINCT lower(account) FROM pc_admin WHERE scope = 'all' OR (scope = 'pc' AND target = ?) "
                "OR (scope = 'room' AND target = (SELECT room FROM pc WHERE name = ?)) ORDER BY 1", (pc, pc))]

    # --- Wallpapers (ADR 0035) ----------------------------------------------------------------

    def wallpapers(self) -> list[Wallpaper]:
        with self.connect() as conn:
            return [Wallpaper(**row) for row in conn.execute("SELECT * FROM wallpaper ORDER BY added_at DESC, name")]

    def wallpaper(self, picture: str) -> Wallpaper | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM wallpaper WHERE id = ?", (picture,)).fetchone()
        return Wallpaper(**row) if row else None

    def add_wallpaper(self, w: Wallpaper) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO wallpaper (id, name, size, by, added_at) VALUES (?, ?, ?, ?, ?)",
                         (w.id, w.name, w.size, w.by, w.added_at))

    def remove_wallpaper(self, picture: str) -> Wallpaper | None:
        with self.connect() as conn:
            row = conn.execute("DELETE FROM wallpaper WHERE id = ? RETURNING *", (picture,)).fetchone()
        return Wallpaper(**row) if row else None

    def wallpaper_uses(self) -> list[tuple[str, str, str]]:
        """Scope, target and picture of each one given."""
        with self.connect() as conn:
            return [tuple(row) for row in conn.execute("SELECT scope, target, wallpaper FROM wallpaper_use ORDER BY scope, target")]

    def use_wallpaper(self, scope: str, target: str, picture: str | None) -> None:
        with self.connect() as conn:
            if picture is None:
                conn.execute("DELETE FROM wallpaper_use WHERE scope = ? AND target = ?", (scope, target))
            else:
                conn.execute("INSERT INTO wallpaper_use (scope, target, wallpaper) VALUES (?, ?, ?) "
                             "ON CONFLICT (scope, target) DO UPDATE SET wallpaper = excluded.wallpaper", (scope, target, picture))

    def wallpaper_of(self, pc: str) -> str | None:
        """The one that counts for this PC: its own, else its room's, its role's, or everyone's."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT wallpaper FROM wallpaper_use WHERE scope = 'all' OR (scope = 'pc' AND target = :pc) "
                "OR (scope = 'room' AND target = (SELECT room FROM pc WHERE name = :pc)) "
                "OR (scope = 'role' AND target = coalesce((SELECT role FROM pc WHERE name = :pc), 'lab')) "
                "ORDER BY CASE scope WHEN 'pc' THEN 0 WHEN 'room' THEN 1 WHEN 'role' THEN 2 ELSE 3 END LIMIT 1",
                {"pc": pc}).fetchone()
        return row[0] if row else None

    def teacher_rooms(self, account: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT room FROM room_teacher WHERE account = ? ORDER BY room", (account,)).fetchall()
        return [row[0] for row in rows]

    def put_device(self, d: Device) -> None:
        with self.connect() as conn:
            fields = d.__dict__
            conn.execute(f"INSERT INTO device ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))}) ON CONFLICT (id) DO UPDATE SET "
                         + ", ".join(f"{name} = excluded.{name}" for name in fields if name != "id"), tuple(fields.values()))

    def device(self, device: str) -> Device | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM device WHERE id = ?", (device,)).fetchone()
        return _device(row) if row else None

    def devices(self, account: str | None = None) -> list[Device]:
        """One account's, or everyone's; the last used first."""
        with self.connect() as conn:
            return [_device(row) for row in conn.execute(
                "SELECT * FROM device WHERE ?1 IS NULL OR account = ?1 ORDER BY used_at DESC, created_at DESC", (account,))]

    def add_web_session(self, id_hash: str, device: str, app: str, now: datetime) -> bool:
        """app: the connected app it's for (ADR 0028), or the start page (ADR 0037); empty: the dashboard. The device's
        older cookie for the same site ends. False: there's no such device."""
        with self.connect() as conn:
            if not conn.execute("SELECT 1 FROM device WHERE id = ?", (device,)).fetchone():
                return False
            conn.execute("DELETE FROM web_session WHERE device = ? AND app = ?", (device, app))
            conn.execute("INSERT INTO web_session (id_hash, device, app, created_at) VALUES (?, ?, ?, ?)", (id_hash, device, app, iso(now)))
        return True

    def web_session(self, id_hash: str, now: datetime, app: str = "") -> WebSession | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT d.*, s.app FROM web_session s JOIN device d ON d.id = s.device WHERE s.id_hash = ? AND s.app = ? "
                "AND d.expires_at > ? AND (d.role IS NOT 'student' OR s.app != '')",   # students have none for the dashboard (ADR 0038)
                (id_hash, app, iso(now))).fetchone()
        if row is None:
            return None
        return WebSession(row["account"], row["name"], row["role"], bool(row["accounts"]), bool(row["password"]), bool(row["limited"]),
                          bool(row["code_at"]) and row["code_at"] > iso(now - STRONG), row["id"], bool(row["kept"]), row["used_at"],
                          row["checked_at"])

    def end_web_session(self, id_hash: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM web_session WHERE id_hash = ?", (id_hash,))

    def end_device(self, device: str, account: str | None = None) -> bool:
        """account: only if it's theirs."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM device WHERE id = ?1 AND (?2 IS NULL OR account = ?2)", (device, account)).rowcount > 0

    def end_devices(self, account: str, keep: str = "", kept_too: bool = True) -> int:
        """Ends an account's sign-ins, but for one. kept_too: also those that were to stay signed in."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM device WHERE account = ? AND id != ? AND (? OR NOT kept)", (account, keep, kept_too)).rowcount

    def touch_device(self, device: str, now: datetime, expires: datetime | None) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE device SET used_at = ?, expires_at = coalesce(?, expires_at) WHERE id = ?",
                         (iso(now), expires and iso(expires), device))

    def checked_device(self, device: str, name: str, role: str | None, accounts: bool, password_set: str, now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE device SET name = ?, role = ?, accounts = ?, password_set = ?, checked_at = ? WHERE id = ?",
                         (name, role, int(accounts), password_set, iso(now), device))

    def accounts_to_check(self, before: datetime, limit: int) -> list[str]:
        with self.connect() as conn:
            return [account for account, in conn.execute(
                "SELECT account FROM device WHERE checked_at <= ? GROUP BY account ORDER BY min(checked_at) LIMIT ?", (iso(before), limit))]

    def prune_devices(self, now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM device WHERE expires_at <= ?", (iso(now),))

    def gave_code(self, device: str, now: datetime) -> None:
        """A second factor was given in this sign-in, or turned on in it."""
        with self.connect() as conn:
            conn.execute("UPDATE device SET limited = 0, code_at = ? WHERE id = ?", (iso(now), device))

    def passkeys(self, account: str, public: bool | None = None) -> list[Passkey]:
        with self.connect() as conn:
            return [Passkey(**{**dict(row), "public": bool(row["public"])}) for row in conn.execute(
                "SELECT * FROM passkey WHERE account = ?1 AND (?2 IS NULL OR public = ?2) ORDER BY id", (account, public))]

    def add_passkey(self, account: str, public: bool, name: str, kid: str, password_set: str, now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO passkey (account, public, name, kid, password_set, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (account, int(public), name, kid, password_set, iso(now)))

    def end_old_passkeys(self, account: str, password_set: str) -> None:
        """Those from before the password they have now: whoever knew the last one may have made them."""
        with self.connect() as conn:
            conn.execute("DELETE FROM passkey WHERE account = ?1 AND ?2 != '' AND password_set NOT IN ('', ?2)", (account, password_set))

    def remove_passkeys(self, account: str, passkey: int | None = None) -> int:
        """One, or all. What's left of them in Authelia lets nobody in any more."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM passkey WHERE account = ?1 AND (?2 IS NULL OR id = ?2)", (account, passkey)).rowcount

    def passkey_accounts(self) -> set[str]:
        """Who has one; in lower case."""
        with self.connect() as conn:
            return {account for account, in conn.execute("SELECT DISTINCT LOWER(account) FROM passkey")}

    def new_password(self, device: str) -> None:
        """Its owner changed the password there. AD's new date isn't known yet: the next look at AD brings it."""
        with self.connect() as conn:
            conn.execute("UPDATE device SET password_set = '' WHERE id = ?", (device,))

    def web_sessions(self, now: datetime) -> dict[str, int]:
        """On how many devices each account is signed in; accounts in lower case."""
        with self.connect() as conn:
            return dict(conn.execute("SELECT LOWER(account), COUNT(*) FROM device WHERE expires_at > ? GROUP BY 1",
                                     (iso(now),)).fetchall())

    # --- The start page's pins (ADR 0037) ------------------------------------------------------

    def pins(self, account: str) -> list[str]:
        with self.connect() as conn:
            return [app for app, in conn.execute("SELECT app FROM pin WHERE account = ? ORDER BY position", (account,))]

    def set_pins(self, account: str, apps: list[str], now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM pin WHERE account = ?", (account,))
            conn.executemany("INSERT INTO pin (account, app, position, at) VALUES (?, ?, ?, ?)",
                             [(account, app, i, iso(now)) for i, app in enumerate(apps)])

    def pinners(self) -> set[str]:
        """Who has pins, in lower case."""
        with self.connect() as conn:
            return {account for account, in conn.execute("SELECT DISTINCT lower(account) FROM pin")}

    # --- What staff keep about themselves (ADR 0026) -------------------------------------------

    def second_factor(self, account: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT second_factor FROM profile WHERE account = ?", (account,)).fetchone()
        return bool(row and row[0])

    def second_factors(self) -> list[str]:
        with self.connect() as conn:
            return [row[0] for row in conn.execute("SELECT account FROM profile WHERE second_factor ORDER BY account")]

    def set_second_factor(self, account: str, on: bool) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO profile (account, second_factor, decided) VALUES (?, ?, 1) ON CONFLICT (account) "
                         "DO UPDATE SET second_factor = excluded.second_factor, decided = 1", (account, int(on)))
            if not on:
                conn.execute("UPDATE device SET code_at = NULL WHERE account = ?", (account,))

    def found_second_factor(self, account: str) -> bool:
        """Authelia has one for this account. It counts unless someone has set it here: an admin who takes a lost
        phone's away can't remove it at Authelia. True: this turned it on."""
        with self.connect() as conn:
            return conn.execute("INSERT INTO profile (account, second_factor) VALUES (?, 1) ON CONFLICT (account) DO UPDATE "
                                "SET second_factor = 1 WHERE NOT decided AND NOT second_factor", (account,)).rowcount > 0

    def photo(self, account: str) -> bytes | None:
        with self.connect() as conn:
            row = conn.execute("SELECT photo FROM profile WHERE account = ?", (account,)).fetchone()
        return row[0] if row else None

    def set_photo(self, account: str, photo: bytes | None, now: datetime) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO profile (account, photo, photo_at) VALUES (?, ?, ?) ON CONFLICT (account) "
                         "DO UPDATE SET photo = excluded.photo, photo_at = excluded.photo_at",
                         (account, photo, iso(now) if photo else None))

    def photos(self) -> dict[str, str]:
        """Who has a photo: the account, in lower case, and when it was set."""
        with self.connect() as conn:
            rows = conn.execute("SELECT account, photo_at FROM profile WHERE photo IS NOT NULL").fetchall()
        return {account.lower(): at for account, at in rows}

    def log_change(self, at: datetime, by: str, action: str, detail: str) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO change (at, by, action, detail) VALUES (?, ?, ?, ?)", (iso(at), by, action, detail))

    def changes(self, limit: int = 200, messages_since: datetime | None = None) -> list[Change]:
        """The newest changes, newest first. A room message's entry names its text's ID while the
        text is kept, and was sent at `messages_since` or later."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT change.at, change.by, change.action, change.detail, message.id FROM change "
                "LEFT JOIN message ON message.id = change.message AND message.at >= ? "
                "ORDER BY change.rowid DESC LIMIT ?",
                (iso(messages_since) if messages_since else "", limit)).fetchall()
        return [Change(*row) for row in rows]

    # --- Room actions (ADR 0016) ---------------------------------------------------------

    def log_message(self, at: datetime, by: str, room: str, text: str, action: str, detail: str) -> int:
        """Records a room message: its change entry, and its text apart. Texts older than
        MESSAGE_DAYS go in the same transaction."""
        with self.connect() as conn:
            conn.execute("DELETE FROM message WHERE at < ?", (iso(at - timedelta(days=MESSAGE_DAYS)),))
            message_id = conn.execute("INSERT INTO message (at, by, room, text) VALUES (?, ?, ?, ?)",
                                      (iso(at), by, room, text)).lastrowid
            conn.execute("INSERT INTO change (at, by, action, detail, message) VALUES (?, ?, ?, ?, ?)",
                         (iso(at), by, action, detail, message_id))
        assert message_id is not None
        return message_id

    def message(self, message_id: int, since: datetime) -> Message | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, at, by, room, text FROM message WHERE id = ? AND at >= ?",
                               (message_id, iso(since))).fetchone()
        return Message(*row) if row else None

    def messages(self, by: str, since: datetime, limit: int = 20) -> list[Message]:
        """One sender's messages sent at `since` or later, newest first."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, at, by, room, text FROM message WHERE by = ? AND at >= ? "
                                "ORDER BY id DESC LIMIT ?", (by, iso(since), limit)).fetchall()
        return [Message(*row) for row in rows]

    def prune_messages(self, before: datetime) -> int:
        with self.connect() as conn:
            return conn.execute("DELETE FROM message WHERE at < ?", (iso(before),)).rowcount

    def programs(self) -> list[Program]:
        with self.connect() as conn:
            rows = conn.execute("SELECT id, name, command, added_at FROM program ORDER BY name COLLATE NOCASE").fetchall()
        return [Program(*row) for row in rows]

    def program(self, program_id: int) -> Program | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, name, command, added_at FROM program WHERE id = ?", (program_id,)).fetchone()
        return Program(*row) if row else None

    def add_program(self, name: str, command: str, now: datetime) -> Program | None:
        """Adds a program to the list; None if one with that name (in any case) is there already."""
        try:
            with self.connect() as conn:
                program_id = conn.execute("INSERT INTO program (name, command, added_at) VALUES (?, ?, ?)",
                                          (name, command, iso(now))).lastrowid
        except sqlite3.IntegrityError:
            return None
        assert program_id is not None
        return Program(program_id, name, command, iso(now))

    def record_start_menu(self, pc: str, programs: list[tuple[str, str]]) -> None:
        """Replaces the programs (name, command line) a PC's Start menu can start."""
        with self.connect() as conn:
            conn.execute("DELETE FROM pc_program WHERE pc = ?", (pc,))
            conn.executemany("INSERT OR IGNORE INTO pc_program (pc, name, command) VALUES (?, ?, ?)",
                             [(pc, name, command) for name, command in programs])

    def found_programs(self) -> list[tuple[str, str, int]]:
        """What PCs' Start menus can start and the admins' list lacks: name, command line, and on how
        many PCs. SQLite's NOCASE covers ASCII only, enough for paths that differ in case."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT min(name) AS name, min(command) AS command, count(DISTINCT pc) AS pcs FROM pc_program "
                "WHERE command COLLATE NOCASE NOT IN (SELECT command FROM program) "
                "GROUP BY command COLLATE NOCASE ORDER BY name").fetchall()
        return [(r["name"], r["command"], r["pcs"]) for r in rows]

    def remove_program(self, program_id: int) -> Program | None:
        with self.connect() as conn:
            row = conn.execute("DELETE FROM program WHERE id = ? RETURNING id, name, command, added_at",
                               (program_id,)).fetchone()
        return Program(*row) if row else None

    # --- Shared files (ADR 0025) ---------------------------------------------------------

    def shared_files(self) -> list[SharedFile]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM shared_file ORDER BY added_at DESC, name COLLATE NOCASE").fetchall()
        return [_shared_file(row) for row in rows]

    def shared_file(self, file_id: str) -> SharedFile | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM shared_file WHERE id = ?", (file_id,)).fetchone()
        return _shared_file(row) if row else None

    def add_shared_file(self, f: SharedFile) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO shared_file (id, name, size, access, by, added_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (f.id, f.name, f.size, f.access, f.by, f.added_at, f.expires_at))

    def complete_shared_file(self, file_id: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE shared_file SET complete = 1 WHERE id = ?", (file_id,))

    def change_shared_file(self, file_id: str, access: str, expires: datetime | None) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE shared_file SET access = ?, expires_at = ? WHERE id = ?",
                         (access, iso(expires) if expires else None, file_id))

    def count_download(self, file_id: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE shared_file SET downloads = downloads + 1 WHERE id = ?", (file_id,))

    def remove_shared_file(self, file_id: str) -> SharedFile | None:
        with self.connect() as conn:
            row = conn.execute("DELETE FROM shared_file WHERE id = ? RETURNING *", (file_id,)).fetchone()
        return _shared_file(row) if row else None

    def prune_events(self, before: datetime) -> int:
        with self.connect() as conn:
            return conn.execute("DELETE FROM event WHERE received_at < ?", (iso(before),)).rowcount

    # --- Apps (ADR 0007) -----------------------------------------------------------------

    def put_app(self, app: App) -> None:
        """Adds an app to the catalog, or replaces the entry with the same ID (a new version)."""
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO app VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (app.id, app.name, app.version, app.sha256, app.type, app.args, app.detect,
                          app.source_url, app.added_at))

    def remove_app(self, app_id: str) -> App | None:
        with self.connect() as conn:
            row = conn.execute("DELETE FROM app WHERE id = ? COLLATE NOCASE RETURNING *", (app_id,)).fetchone()
        return App(**row) if row else None

    def apps(self) -> list[App]:
        with self.connect() as conn:
            return [App(**r) for r in conn.execute("SELECT * FROM app ORDER BY id")]

    def set_app_detect(self, app_id: str, key: str) -> bool:
        """Gives an app the installed-programs key it registers, if it has none yet."""
        with self.connect() as conn:
            return conn.execute("UPDATE app SET detect = ? WHERE id = ? COLLATE NOCASE AND detect IS NULL",
                                (key, app_id)).rowcount == 1

    def app_by_sha256(self, sha256: str) -> App | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM app WHERE sha256 = ?", (sha256,)).fetchone()
        return App(**row) if row else None

    def installed(self, pc: str | None = None) -> dict[str, list[InstalledApp]]:
        """Each PC's installed-programs list, by PC name."""
        out: dict[str, list[InstalledApp]] = {}
        with self.connect() as conn:
            for r in conn.execute("SELECT * FROM pc_app WHERE (? IS NULL OR pc = ?) ORDER BY pc, name COLLATE NOCASE",
                                  (pc, pc)):
                out.setdefault(r["pc"], []).append(InstalledApp(r["key"], r["name"], r["version"], r["publisher"]))
        return out


def _device(row: sqlite3.Row) -> Device:
    return Device(**{k: bool(row[k]) if k in ("accounts", "kept", "password", "limited") else row[k] for k in row.keys()})


def _remote(row: sqlite3.Row) -> RemoteCommand:
    return RemoteCommand(**{k: row[k] for k in row.keys() if k != "truncated"}, truncated=bool(row["truncated"]))


def _pc(row: sqlite3.Row) -> Pc:
    return Pc(row["name"], row["principal"], row["room"], row["first_seen"], row["last_seen"],
              row["agent_version"], row["config_version"], row["address"],
              json.loads(row["status"]) if row["status"] else None, row["role"], row["build"], row["build_since"])


def _shared_file(row: sqlite3.Row) -> SharedFile:
    return SharedFile(**{**dict(row), "complete": bool(row["complete"])})


def _win_update(row: sqlite3.Row) -> WinUpdate:
    return WinUpdate(row["id"], row["title"], row["kb"], row["build"], row["published"],
                     bool(row["security"]), row["first_seen"], row["state"], row["reason"])
