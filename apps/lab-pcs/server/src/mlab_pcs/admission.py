"""Whether someone Authelia signed in may come in: to the dashboard (ADR 0012) or a connected app (ADR 0028).

Authelia checked the password. Roles are read from AD here, and Authelia lets a password alone through to
here, so this is what asks for the second factor (ADR 0026). Students come into no more than the apps that let them,
and the start page that lists those (ADR 0038)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace

from starlette.concurrency import run_in_threadpool

from mlab_pcs.config import EVERYWHERE, INSIDE, ConnectedApp, Settings
from mlab_pcs.db import Database, WebSession
from mlab_pcs.handover import Site
from mlab_pcs.oidc import SignedIn
from mlab_pcs.staff import ADMIN, TEACHER, Directory, DirectoryError, Person

log = logging.getLogger(__name__)

STUDENT = "student"   # in sessions for connected apps and the start page only: the database refuses it for the dashboard

PANEL_SITE = ""        # a session's `app` for the dashboard, and
HOME_SITE = "-home"    # for the start page; no connected app can have this name

ACCOUNT = re.compile(r"^[^\"/\\\[\]:;|=,+*?<>@\s]{1,64}$")

IN = "in"
MUST_ADD = "must-add"          # in, but only to turn a second factor on
PASSKEY = "passkey"            # came with a passkey that isn't theirs any more, or that asked for no proof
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
    return role in (ADMIN, TEACHER) or accounts


def may_use_app(app: ConnectedApp, role: str | None, public: bool) -> bool:
    """A connected app (ADR 0028): teachers and lab admins, not those who only manage accounts. Students where the app's
    setting lets them (ADR 0038). public: at its address outside the school."""
    if role == STUDENT:
        return app.students == EVERYWHERE or (app.students == INSIDE and not public)
    return role in (ADMIN, TEACHER)


def students_outside(settings: Settings) -> bool:
    """Whether a student has anything to sign in to from outside the school."""
    return any(app.public_url and may_use_app(app, STUDENT, True) for app in settings.connected)


def as_student(person: Person | None) -> Person | None:
    """Them with the role apps get, if they're a student who may sign in now. A temporary password is replaced first: one
    that was just set again must also keep out whoever is still signed in at Authelia."""
    if person is None or not person.student or person.allowed or not person.active or person.must_change:
        return None
    return replace(person, role=STUDENT)


def may_go_on(settings: Settings, session: WebSession, site: Site) -> str:
    """Whether someone signed in at the dashboard or the start page gets into another site without signing in again
    (ADR 0039): IN, DENIED, or MUST_ADD. By the rules a sign-in there would meet. The second factor was asked for when
    this sign-in began, or it was Windows', which has never needed one."""
    if session.limited:
        return MUST_ADD
    if site.name == PANEL_SITE:
        return IN if may_use_panel(session.role, session.accounts) else DENIED
    if site.name == HOME_SITE:
        return IN if may_use_panel(session.role, session.accounts) or (session.role == STUDENT and students_outside(settings)) else DENIED
    app = next((a for a in settings.connected if a.id == site.name), None)
    return IN if app is not None and may_use_app(app, session.role, site.public) else DENIED


async def judge(who: SignedIn, side: Settings, db: Database, directory: Directory,
                students: bool = False) -> Verdict:
    """students: whether they may come in there (may_use_app, students_outside)."""
    if not ACCOUNT.match(who.username):
        log.warning("Password sign-in refused: Authelia named an odd account %r", who.username[:80])
        return Verdict(FAILED)
    try:
        person = await run_in_threadpool(directory.lookup, who.username)
    except DirectoryError as e:
        log.error("Password sign-in for %s: %s", who.username, e)
        return Verdict(UNAVAILABLE)
    if person is not None and person.must_change:
        # Authelia lets nobody in with a temporary password, but it may know them from before it was set.
        log.info("Password sign-in refused for %s: a temporary password", who.username)
        return Verdict(DENIED)
    if person is not None:
        await run_in_threadpool(db.end_old_passkeys, person.account, person.password_set)
    if who.passkey and (person is None or not who.verified or not await run_in_threadpool(db.passkeys, person.account, side.public)):
        # Authelia can't tell which ones were taken away without their owner's password: only the list here counts.
        log.info("Passkey sign-in refused for %s", who.username)
        return Verdict(PASSKEY)
    if students and (student := as_student(person)):
        return Verdict(IN, student)   # second factors are staff's: a student has no page to turn one on
    if person is None or not person.allowed:
        log.info("Password sign-in refused for %s: not a teacher or admin", who.username)
        return Verdict(DENIED)
    if who.passkey:
        return Verdict(IN, person)      # something they have, and their finger, face or PIN: both factors
    if who.second_factor:
        await run_in_threadpool(db.found_second_factor, person.account)
    elif await run_in_threadpool(db.second_factor, person.account):
        log.info("Password sign-in for %s: a code is needed", person.account)
        return Verdict(CODE, person)
    elif side.needs_second_factor(person.role == ADMIN or person.accounts):
        return Verdict(MUST_ADD, person)
    return Verdict(IN, person)
