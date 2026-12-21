"""Room actions in the dashboard (ADR 0016): lock and unlock, lock keyboard and mouse, a message, a
website, a program from the admins' list, sign out, restart and shut down, for a room's PCs or the
ticked ones. The server runs them through Veyon's WebAPI, with the screens' connections and keys
(screens.Screens.act), and records each one.

- Teacher PCs are never part of one; PCs that are off, have no Veyon key, or (for most actions)
  have nobody signed in are skipped without asking Veyon, and reported.
- 8 PCs at a time across the server, one action per room at a time, and an answer within 30 s:
  whatever is left then is reported as "zaman aşımı".
- Message texts and full addresses never reach the log or the change record: a message's text is
  kept apart for MESSAGE_DAYS (db.py), a website is recorded by its host.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from mlab_pcs import agentconfig
from mlab_pcs.config import Settings
from mlab_pcs.db import Pc, Room
from mlab_pcs.screens import INPUT_LOCK, SCREEN_LOCK, Screens, ScreenError, Unreachable, VeyonKey, key_for

log = logging.getLogger(__name__)

SLOTS = 8              # PCs at a time, across the server: the WebAPI refuses requests past its connection limit
ACTION_SECONDS = 30    # the request answers by then; PCs still going are "zaman aşımı"
MAX_MESSAGE = 500
MAX_URL = 2000
MAX_PROGRAM_NAME = 64
MAX_COMMAND = 1000


@dataclass(frozen=True)
class Kind:
    """One action, as the dashboard names it."""
    name: str
    record: str                    # the change record's action, in English (labelled in the dashboard)
    done: str                      # how a PC it was done on is counted, in Turkish: "27 kilitlendi"
    start: tuple[str, ...] = ()    # Veyon features started
    stop: tuple[str, ...] = ()     # Veyon features stopped first
    signed_in: bool = True         # skipped where nobody is signed in ("boş")
    confirm: bool = False          # done once the PC reports it (the locks), not once Veyon took it


# The two locks exclude each other: Veyon Master stops one before it starts the other, the WebAPI doesn't.
KINDS = {k.name: k for k in (
    Kind("lock", "screens locked", "kilitlendi", (SCREEN_LOCK,), (INPUT_LOCK,), confirm=True),
    Kind("input-lock", "keyboards and mice locked", "kilitlendi", (INPUT_LOCK,), (SCREEN_LOCK,), confirm=True),
    Kind("unlock", "screens unlocked", "kilidi açıldı", (), (SCREEN_LOCK, INPUT_LOCK), signed_in=False, confirm=True),
    Kind("message", "message sent", "gönderildi", ("TextMessage",)),
    Kind("website", "website opened", "açıldı", ("OpenWebsite",)),
    Kind("program", "program started", "başlatıldı", ("StartApp",)),
    Kind("logoff", "signed out", "oturumu kapatıldı", ("UserLogoff",)),
    Kind("reboot", "restarted", "yeniden başlatıldı", ("Reboot",), signed_in=False),
    Kind("shutdown", "shut down", "kapatıldı", ("PowerDown",), signed_in=False),
)}

# What happened on each PC. "done" is counted with the action's own word.
DONE, TEACHER, OFF, NO_KEY, EMPTY, UNREACHABLE, FAILED, TIMEOUT = (
    "done", "teacher", "off", "nokey", "empty", "unreachable", "failed", "timeout")
RESULTS = (DONE, TEACHER, OFF, NO_KEY, EMPTY, UNREACHABLE, FAILED, TIMEOUT)
FAILURES = (UNREACHABLE, FAILED, TIMEOUT)
RESULT_TEXT = {TEACHER: "öğretmen bilgisayarı", OFF: "kapalı", NO_KEY: "anahtar yok", EMPTY: "boş",
               UNREACHABLE: "ulaşılamadı", FAILED: "başarısız", TIMEOUT: "zaman aşımı"}


class Busy(Exception):
    """Another action is running in the room."""


@dataclass(frozen=True)
class Outcome:
    result: str
    error: str | None = None       # why, for a PC that failed: for the log and the dashboard


# --- What the dashboard sends ------------------------------------------------------------------

def message_text(raw: Any) -> str | None:
    """The message as it's kept: plain text, line breaks as \\n, no other control characters,
    1-500 characters. None if it isn't one."""
    if not isinstance(raw, str):
        return None
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp"))
    text = text.strip()
    return text if 0 < len(text) <= MAX_MESSAGE else None


def message_html(text: str) -> str:
    """Veyon shows a message as rich text: escaped, with its line breaks kept."""
    return "<br>".join(html.escape(line, quote=False) for line in text.split("\n"))


_HAS_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_OTHER_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:(?!\d+(?:[/?#]|$))")   # mailto:, ms-settings:; not host:port
_HOST = re.compile(r"^(?:[^\W_](?:[\w-]{0,61}[^\W_])?\.)*[^\W_](?:[\w-]{0,61}[^\W_])?\.?$")


def website(raw: Any) -> tuple[str, str] | None:
    """The address to open and its host, for the record. http and https only, since Veyon would open
    any scheme (file:, ms-settings:) with the student's rights; a bare name gets https://. None if
    it isn't such an address."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > MAX_URL or any(c.isspace() or c == "\\" or unicodedata.category(c) in ("Cc", "Cf")
                                              for c in text):
        return None
    if not _HAS_SCHEME.match(text):
        if _OTHER_SCHEME.match(text) or text.startswith("/"):
            return None
        text = "https://" + text
    parts = urlsplit(text)
    try:
        parts.port   # a port that isn't a number
    except ValueError:
        return None
    host = parts.hostname
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username is not None \
            or parts.password is not None:
        return None
    if not (_HOST.match(host) or _ip(host)):
        return None
    return text, host.rstrip(".")


def _ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def program_fields(name: Any, command: Any) -> tuple[str, str] | None:
    """A program list entry's name and command line, trimmed; None if either isn't usable."""
    if not isinstance(name, str) or not isinstance(command, str):
        return None
    name, command = name.strip(), command.strip()
    if not 0 < len(name) <= MAX_PROGRAM_NAME or not 0 < len(command) <= MAX_COMMAND:
        return None
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in name + command):
        return None
    if command.startswith('"') and command.count('"') < 2:   # Veyon splits at spaces unless the program is in quotes
        return None
    return name, command


# --- Which PCs ---------------------------------------------------------------------------------

def signed_in(pc: Pc) -> bool:
    """Someone was signed in at the agent's last check-in."""
    return any(s.get("user") for s in (pc.status or {}).get("sessions", []) if isinstance(s, dict))


def plan(settings: Settings, room: Room, pcs: list[Pc], kind: Kind, now: datetime,
         ) -> tuple[list[tuple[Pc, VeyonKey]], dict[str, str]]:
    """The PCs to ask Veyon, each with the key it trusts, and those skipped without asking."""
    targets: list[tuple[Pc, VeyonKey]] = []
    skipped: dict[str, str] = {}
    for pc in pcs:
        if pc.role == agentconfig.TEACHER:
            # Locking or shutting down the teacher's own PC from its room's bar would shut the teacher out.
            skipped[pc.name] = TEACHER
        elif not pc.address or not settings.is_online(pc.last_seen, now):
            skipped[pc.name] = OFF
        elif (key := key_for(settings, pc, room)) is None:
            skipped[pc.name] = NO_KEY
        elif kind.signed_in and not signed_in(pc):
            # Veyon would lock nothing there, sign nobody out, and keep a message or site for whoever comes next.
            skipped[pc.name] = EMPTY
        else:
            targets.append((pc, key))
    return targets, skipped


# --- Running ------------------------------------------------------------------------------------

class RoomActions:
    """Runs actions, 8 PCs at a time across the server and one action per room at a time."""

    def __init__(self, screens: Screens, slots: int = SLOTS) -> None:
        self._screens = screens
        self._slots_count = slots
        self._slots: asyncio.Semaphore | None = None
        self._busy: set[str] = set()
        self._leftovers: set[asyncio.Task[None]] = set()

    async def run(self, room: str, targets: list[tuple[Pc, VeyonKey]], kind: Kind,
                  arguments: dict[str, Any] | None) -> dict[str, Outcome]:
        """Each PC's outcome, within ACTION_SECONDS. Raises Busy if the room has one running."""
        if room in self._busy:
            raise Busy(room)
        self._busy.add(room)
        try:
            if self._slots is None:
                self._slots = asyncio.Semaphore(self._slots_count)
            slots = self._slots

            async def one(pc: Pc, key: VeyonKey) -> None:
                assert pc.address
                async with slots:
                    await self._screens.act(pc.address, key, kind.start, kind.stop, arguments, kind.confirm)

            tasks = {pc.name: asyncio.ensure_future(one(pc, key)) for pc, key in targets}
            if tasks:
                await asyncio.wait(tasks.values(), timeout=ACTION_SECONDS)
            outcomes: dict[str, Outcome] = {}
            for name, task in tasks.items():
                if not task.done():
                    # Not awaited: the request answers now, and the task closes what it opened as it ends.
                    task.cancel()
                    self._leftovers.add(task)
                    task.add_done_callback(self._leftovers.discard)
                    outcomes[name] = Outcome(TIMEOUT, "30 saniyede bitmedi")
                elif (e := task.exception()) is None:
                    outcomes[name] = Outcome(DONE)
                elif isinstance(e, Unreachable):
                    outcomes[name] = Outcome(UNREACHABLE, str(e))
                elif isinstance(e, ScreenError):
                    outcomes[name] = Outcome(FAILED, str(e))
                else:
                    log.error("Room action %s on %s failed", kind.name, name, exc_info=e)
                    outcomes[name] = Outcome(FAILED, "beklenmeyen hata")
            return outcomes
        finally:
            self._busy.discard(room)


def counts(outcomes: dict[str, Outcome]) -> dict[str, int]:
    found: dict[str, int] = {}
    for o in outcomes.values():
        found[o.result] = found.get(o.result, 0) + 1
    return {r: found[r] for r in RESULTS if r in found}


def summary(kind: Kind, outcomes: dict[str, Outcome]) -> str:
    """The counts as the change record reads them: "27 kilitlendi, 2 kapalı, 1 ulaşılamadı"."""
    return ", ".join(f"{n} {kind.done if r == DONE else RESULT_TEXT[r]}" for r, n in counts(outcomes).items()) \
        or "bilgisayar yok"
