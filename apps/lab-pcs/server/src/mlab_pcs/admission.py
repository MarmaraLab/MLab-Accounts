"""Whether someone Authelia signed in may come in: to the dashboard (ADR 0012) or a connected app (ADR 0028).

Authelia checked the password. Roles are read from AD here, and Authelia lets a password alone through to
here, so this is what asks for the second factor (ADR 0026)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool

from mlab_pcs.config import Settings
from mlab_pcs.db import Database
from mlab_pcs.oidc import SignedIn
from mlab_pcs.staff import ADMIN, Directory, DirectoryError, Person

log = logging.getLogger(__name__)

ACCOUNT = re.compile(r"^[^\"/\\\[\]:;|=,+*?<>@\s]{1,64}$")

IN = "in"
MUST_ADD = "must-add"          # in, but only to turn a second factor on
CODE = "code"                  # has a second factor and didn't use it
DENIED = "denied"
FAILED = "failed"
UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Verdict:
    answer: str
    person: Person | None = None


def may_use_panel(role: str | None, accounts: bool) -> bool:
    """The dashboard: teachers, lab admins and account admins (Person.allowed)."""
    return role is not None or accounts


def may_use_apps(role: str | None) -> bool:
    """Connected apps (ADR 0028): teachers and lab admins, not those who only manage accounts."""
    return role is not None


async def judge(who: SignedIn, side: Settings, db: Database, directory: Directory) -> Verdict:
    if not ACCOUNT.match(who.username):
        log.warning("Password sign-in refused: Authelia named an odd account %r", who.username[:80])
        return Verdict(FAILED)
    try:
        person = await run_in_threadpool(directory.lookup, who.username)
    except DirectoryError as e:
        log.error("Password sign-in for %s: %s", who.username, e)
        return Verdict(UNAVAILABLE)
    if person is None or not person.allowed:
        log.info("Password sign-in refused for %s: not a teacher or admin", who.username)
        return Verdict(DENIED)
    if who.second_factor:
        await run_in_threadpool(db.found_second_factor, person.account)
    elif await run_in_threadpool(db.second_factor, person.account):
        log.info("Password sign-in for %s: a code is needed", person.account)
        return Verdict(CODE, person)
    elif side.needs_second_factor(person.role == ADMIN or person.accounts):
        return Verdict(MUST_ADD, person)
    return Verdict(IN, person)
