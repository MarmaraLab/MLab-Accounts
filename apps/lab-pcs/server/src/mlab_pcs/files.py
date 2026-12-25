"""Files admins share from the dashboard (ADR 0025): the folder they're in, and what may be handed out.

A file is stored under its ID, which is random and is also what makes a public link hard to guess. Its name
is only ever sent back as text. An upload arrives in pieces, because Cloudflare refuses a request of more than
100 MB, and has its final name once it's whole.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import threading
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from mlab_pcs.db import Database, SharedFile, iso

log = logging.getLogger(__name__)

PUBLIC, STAFF, ADMINS = "public", "staff", "admins"
ACCESS = (PUBLIC, STAFF, ADMINS)
DAYS = (1, 7, 30, None)               # how long a file stays; None: until it's deleted
PIECE = 8 * 1024 * 1024
UNFINISHED = timedelta(hours=24)      # an upload that stopped goes after this
MAX_NAME = 150
# What stays free on the disk whatever the limit says: the domain and the databases are on it too.
KEEP_FREE = 5 * 1024**3

_ID = re.compile(r"^[A-Za-z0-9_-]{32}$")

# Never shown by the browser, only saved: a page from here would run next to the dashboard's own address. Never
# kept by a cache on the way either, so that deleting a file ends it.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex, nofollow",
}


class Full(Exception):
    """No room for the file."""


class WrongPlace(Exception):
    """A piece that doesn't start where the upload is."""

    def __init__(self, received: int):
        super().__init__(f"the upload is at {received}")
        self.received = received


def clean_name(raw: object) -> str | None:
    """The file's name without a path, control characters or the ones that reverse text (which can make an .exe
    look like a .pdf); None if nothing is left."""
    if not isinstance(raw, str) or len(raw) > 1000:
        return None
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    name = re.sub(r'[<>:"|?*]', "_", name).strip(" .")
    if len(name) > MAX_NAME:
        stem, dot, ending = name.rpartition(".")
        name = f"{stem[:MAX_NAME - len(ending) - 1]}.{ending}" if dot and len(ending) <= 10 else name[:MAX_NAME]
    return name or None


class Shelf:
    def __init__(self, folder: Path, limit: int, db: Database):
        self.folder = folder
        self.limit = limit
        self.db = db
        self._lock = threading.Lock()   # one piece at a time, and none while old files are cleared
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    def path(self, f: SharedFile) -> Path:
        return self.folder / f.id

    def _part(self, file_id: str) -> Path:
        return self.folder / f"{file_id}.part"

    def used(self) -> int:
        """What the files take, unfinished uploads counted whole."""
        return sum(f.size for f in self.db.shared_files())

    def begin(self, name: str, size: int, access: str, by: str, now: datetime, expires: datetime | None) -> SharedFile:
        with self._lock:
            waiting = sum(f.size - self.received(f) for f in self.db.shared_files() if not f.complete)
            if self.used() + size > self.limit or shutil.disk_usage(self.folder).free - waiting - size < KEEP_FREE:
                raise Full
            f = SharedFile(secrets.token_urlsafe(24), name, size, access, by, iso(now), iso(expires) if expires else None)
            os.close(os.open(self._part(f.id), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            self.db.add_shared_file(f)
        return f

    def received(self, f: SharedFile) -> int:
        if f.complete:
            return f.size
        try:
            return self._part(f.id).stat().st_size
        except FileNotFoundError:
            return 0

    def add(self, file_id: str, offset: int, piece: bytes) -> SharedFile | None:
        """Adds a piece at `offset`; the last one completes the file. None if there's no such upload."""
        with self._lock:
            f = self.db.shared_file(file_id)
            if f is None:
                return None
            at = self.received(f)
            if f.complete or offset != at or at + len(piece) > f.size:
                raise WrongPlace(at)
            part = self._part(f.id)
            with part.open("ab") as out:
                try:
                    out.write(piece)
                    out.flush()
                    os.fsync(out.fileno())
                except OSError:
                    out.truncate(at)    # a full disk: the next try starts at the same place
                    raise
            if at + len(piece) == f.size:
                part.rename(self.path(f))
                self.db.complete_shared_file(f.id)
            return self.db.shared_file(f.id)

    def find(self, file_id: str, now: datetime) -> SharedFile | None:
        """A file that can be downloaded: whole, and not past its time."""
        if not _ID.match(file_id):
            return None
        f = self.db.shared_file(file_id)
        if f is None or not f.complete or (f.expires_at and f.expires_at <= iso(now)) or not self.path(f).is_file():
            return None
        return f

    def remove(self, file_id: str) -> SharedFile | None:
        with self._lock:
            f = self.db.remove_shared_file(file_id)
            if f is not None:
                self._delete(f.id)
        return f

    def _delete(self, file_id: str) -> None:
        for path in (self.folder / file_id, self._part(file_id)):
            path.unlink(missing_ok=True)

    def clear(self, now: datetime) -> int:
        """Removes what's past its time, uploads that stopped, and entries and files without the other half (after a
        restore: the backup leaves the files out)."""
        removed = 0
        with self._lock:
            files = {f.id: f for f in self.db.shared_files()}
            for f in list(files.values()):
                stopped = not f.complete and f.added_at <= iso(now - UNFINISHED)
                gone = f.complete and not self.path(f).is_file()
                if stopped or gone or (f.expires_at and f.expires_at <= iso(now)):
                    self.db.remove_shared_file(f.id)
                    self._delete(f.id)
                    del files[f.id]
                    removed += 1
            for path in self.folder.iterdir():
                file_id = path.name.removesuffix(".part")
                if _ID.match(file_id) and file_id not in files:
                    path.unlink()
        return removed
