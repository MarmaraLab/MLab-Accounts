"""Wallpapers admins give to PCs (ADR 0035): the pictures, and which one a PC gets.

A picture is a JPEG file named after its SHA-256, in a folder next to the database, so the nightly backup has it.
The dashboard makes the JPEG in the browser; here everything but the picture is left out again, such as where a
camera says it was taken.
"""

from __future__ import annotations

import hashlib
import os
import threading
from datetime import datetime
from pathlib import Path

from mlab_pcs import photos
from mlab_pcs.config import MAX_WALLPAPER
from mlab_pcs.db import Database, Wallpaper, iso

MAX_BYTES = MAX_WALLPAPER
MAX_SIDE = 3840
MAX_PICTURES = 50
MAX_NAME = 60
ALL, ROLE, ROOM, PC = SCOPES = ("all", "role", "room", "pc")   # the later, the closer: the closest one counts


class Full(Exception):
    """MAX_PICTURES are there already."""


class Gallery:
    def __init__(self, db: Database):
        self.db = db
        self.folder = db.path.parent / "wallpapers"
        self._lock = threading.Lock()

    def path(self, picture: str) -> Path:
        return self.folder / f"{picture}.jpg"

    def add(self, name: str, data: bytes, by: str, now: datetime) -> tuple[Wallpaper, bool] | None:
        """The picture, and whether it's new: the same one again keeps its first name. None if it isn't a JPEG that
        PCs can use."""
        clean = photos.cleaned(data, MAX_BYTES, MAX_SIDE)
        if clean is None:
            return None
        picture = Wallpaper(hashlib.sha256(clean).hexdigest(), name, len(clean), by, iso(now))
        with self._lock:
            there = self.db.wallpaper(picture.id)
            if there is None and len(self.db.wallpapers()) >= MAX_PICTURES:
                raise Full
            if there is None or not self.path(picture.id).is_file():
                self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                temp = self.path(picture.id).with_suffix(".new")
                with open(os.open(temp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "wb") as out:
                    out.write(clean)
                    out.flush()
                    os.fsync(out.fileno())
                temp.rename(self.path(picture.id))
            if there is None:
                self.db.add_wallpaper(picture)
        return there or picture, there is None

    def remove(self, picture: str) -> Wallpaper | None:
        """Wherever it was given gets the next one that counts."""
        with self._lock:
            found = self.db.remove_wallpaper(picture)
            if found is not None:
                self.path(found.id).unlink(missing_ok=True)
        return found

    def of(self, pc: str) -> str | None:
        """The picture given to this PC, by itself or through its room, its kind or all PCs."""
        picture = self.db.wallpaper_of(pc)
        return picture if picture and self.path(picture).is_file() else None
