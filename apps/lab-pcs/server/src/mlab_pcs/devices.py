"""Who's signed in where, and for how long (ADR 0039).

A sign-in belongs to a device: one browser, on the inside or the public side. Its cookies for the dashboard, the start
page and each connected app are separate (`web_session`), but they live and end together with the device they came from.

- Kept ("Bu cihazda oturumum açık kalsın"): until it hasn't been used for MLAB_PCS_KEEP_DAYS. No code is asked for in
  that time either.
- Otherwise: a working day at most, and the cookies go when the browser closes.

Nobody is signed out to read their roles again. Roles and accounts are looked up in AD about every hour, and whoever
couldn't sign in any more, or whose password changed, is out."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from mlab_pcs import admission
from mlab_pcs.db import Database, Device, WebSession, iso, parse_iso
from mlab_pcs.staff import Directory, DirectoryError, Person

log = logging.getLogger(__name__)

WORKDAY = timedelta(hours=12)       # a sign-in that isn't kept
COOKIE_AGE = 400 * 24 * 3600        # of a kept one's cookies: the most browsers take. The server decides when it's over
TOUCH = timedelta(minutes=5)        # how exactly "last used" is known
CHECK = timedelta(hours=1)          # AD is asked again after this
LATE = timedelta(hours=2)           # not asked for this long (the server was off): ask before letting them in
GRACE = timedelta(hours=24)         # without an answer from AD, nobody gets in after this
RETRY = timedelta(minutes=1)        # between two tries for someone who's waiting, while AD doesn't answer
BATCH = 50                          # accounts looked up in one round, so that AD isn't asked for everyone at once


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def label(agent: str | None) -> str:
    """The browser and system, to recognize one's own devices by. Nothing else of the header is kept."""
    agent = agent or ""
    system = next((name for pattern, name in _SYSTEMS if re.search(pattern, agent)), "")
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, agent)), "")
    return " · ".join(filter(None, (browser, system))) or "Bilinmeyen cihaz"


_SYSTEMS = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("CrOS", "ChromeOS"),
            ("Mac OS X|Macintosh", "Mac"), ("Linux", "Linux"))
_BROWSERS = ((r"Edg(A|iOS)?/", "Edge"), (r"OPR/|Opera", "Opera"), ("SamsungBrowser/", "Samsung"), ("Firefox/|FxiOS/", "Firefox"),
             ("Chrome/|CriOS/", "Chrome"), ("Safari/", "Safari"))


class Devices:
    def __init__(self, db: Database, directory: Directory | None, now: Callable[[], datetime], keep_days: int = 30):
        self.db, self.directory, self.now = db, directory, now
        self.keep_days = keep_days
        self._lock = threading.Lock()
        self._failed: datetime | None = None    # when AD last didn't answer someone who was waiting

    # --- Coming in ----------------------------------------------------------------------------

    def open(self, person: Person, app: str, *, password: bool, kept: bool = False, code: bool = False, limited: bool = False,
             agent: str | None = None, old: str | None = None) -> tuple[str, WebSession]:
        """Signs someone in, and returns their cookie's token. old: the cookie they came with. The same person's device
        carries on, so that giving a code again doesn't make another one; someone else's sign-in there ends."""
        now, kept = self.now(), kept and self.keep_days > 0
        before = self.session(old, app) if old else None
        mine = self.db.device(before.device) if before and before.account.lower() == person.account.lower() else None
        if before and mine is None:
            self.db.end_device(before.device)
        kept = kept or (mine is not None and mine.kept)
        # A Windows sign-in over one with a password doesn't change that Authelia may still know them.
        password = password or (mine is not None and mine.password)
        device = Device(
            id=mine.id if mine else secrets.token_urlsafe(12), account=person.account, name=person.name, role=person.role,
            accounts=person.accounts, label=label(agent), kept=kept, password=password, limited=limited,
            created_at=mine.created_at if mine else iso(now), used_at=iso(now), expires_at=iso(now + self._life(kept)),
            code_at=iso(now) if code else mine.code_at if mine else None, password_set=person.password_set, checked_at=iso(now))
        self.db.put_device(device)
        token = secrets.token_urlsafe(32)
        self.db.add_web_session(hashed(token), device.id, app, now)
        if old and mine:
            self.db.end_web_session(hashed(old))
        session = self.db.web_session(hashed(token), now, app)
        if session is None:
            raise ValueError(f"{person.role} has no session for {app or 'the dashboard'}")
        return token, session

    def hand_on(self, device: str, app: str) -> tuple[str, WebSession] | None:
        """A cookie for another site, for a device that's signed in. None: it no longer is."""
        token, now = secrets.token_urlsafe(32), self.now()
        if not self.db.add_web_session(hashed(token), device, app, now):
            return None
        session = self.db.web_session(hashed(token), now, app)
        return (token, session) if session else None

    def leave(self, session: WebSession) -> None:
        """Signing out: this browser everywhere, and the account's other sign-ins but those that were to stay."""
        self.db.end_device(session.device)
        self.db.end_devices(session.account, kept_too=False)

    def _life(self, kept: bool) -> timedelta:
        return timedelta(days=self.keep_days) if kept else WORKDAY

    # --- Every request ------------------------------------------------------------------------

    def session(self, token: str | None, app: str) -> WebSession | None:
        if not token:
            return None
        now = self.now()
        session = self.db.web_session(hashed(token), now, app)
        if session is None:
            return None
        if now - parse_iso(session.checked_at) > LATE and self.directory is not None:
            self._catch_up(session.account, now)
            session = self.db.web_session(hashed(token), now, app)
            if session is None or now - parse_iso(session.checked_at) > GRACE:
                return None
        if now - parse_iso(session.used_at) >= TOUCH:
            self.db.touch_device(session.device, now, now + self._life(True) if session.kept else None)
        return session

    def _catch_up(self, account: str, now: datetime) -> None:
        with self._lock:
            if self._failed is not None and now - self._failed < RETRY:
                return
        try:
            self.check(account)
        except DirectoryError as e:
            log.warning("Checking %s's sign-ins: %s", account, e)
            with self._lock:
                self._failed = now

    # --- Whether they still may -----------------------------------------------------------------

    def check(self, account: str) -> None:
        """Reads the account again: its new roles count for its open sign-ins, or they end."""
        if self.directory is None:
            return
        person, now = self.directory.lookup(account), self.now()
        for d in self.db.devices(account):
            if why := _over(d, person) or (None if _role(d, person) else "no longer allowed"):
                self._end(d, why)
            else:
                role = person.role if d.role != admission.STUDENT else d.role
                self.db.checked_device(d.id, person.name, role, person.accounts, person.password_set, now)

    def round(self) -> None:
        """Every minute: those whose turn it is."""
        if self.directory is None:
            return
        self.db.prune_devices(self.now())
        try:
            for account in self.db.accounts_to_check(self.now() - CHECK, BATCH):
                self.check(account)
        except DirectoryError as e:
            log.warning("Checking who's still allowed in: %s", e)

    def sweep(self) -> None:
        """Right after accounts were changed: ends the sign-ins of the disabled, and of whoever got a new password."""
        if self.directory is None:
            return
        devices = self.db.devices()
        try:
            states = self.directory.states(sorted({d.account.lower() for d in devices}))
        except DirectoryError as e:   # the hourly look ends them
            log.warning("Checking sign-ins after a change of accounts: %s", e)
            return
        for d in devices:
            if why := _over(d, states.get(d.account.lower())):
                self._end(d, why)

    def _end(self, d: Device, why: str) -> None:
        self.db.end_device(d.id)
        log.info("Ended a sign-in of %s: %s", d.account, why)


def _over(d: Device, person: Person | None) -> str | None:
    """Why this sign-in is over, whatever the person's roles are."""
    if person is None:
        return "no such account"
    if not person.active:
        return "disabled"
    if person.must_change:
        return "has a temporary password"
    if d.password_set and person.password_set and d.password_set != person.password_set:
        return "the password changed"
    return None


def _role(d: Device, person: Person) -> bool:
    """Whether they're still what they signed in as: staff with some right, or a student."""
    return admission.as_student(person) is not None if d.role == admission.STUDENT else person.allowed
