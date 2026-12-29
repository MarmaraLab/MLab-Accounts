"""The dashboard's API (ADR 0009), under /api/manage/.

Sign-in is HTTP Negotiate with the user's own Kerberos ticket, at /api/manage/login. Devices
without one can sign in with a password through Authelia, at /api/manage/oidc/... (ADR 0012).
Either way the user's role comes from their AD groups, read by this server. Then a session cookie
(HttpOnly, Secure, SameSite=Lax) holds a random ID whose hash is in the database; how long it lasts is in devices.py (ADR 0039).
Requests that change something must also carry `X-MLab-Dashboard: 1`, which a form or link on another site can't send.

Teachers see only the rooms an admin gave them, and the activity log of those rooms for today.
Every change is recorded with who made it; every read of the activity log is too. Room actions
(ADR 0016) are recorded the same way, without a message's text, which is kept apart for a week.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import threading
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

from mlab_pcs import actions, admission, agentconfig, catalog, codes, connected, files, handover, launcher, photos, raid, remote, secondfactor, veyonkeys, wallpapers, winget, winupdates
from mlab_pcs.accounts import Changes, Proxy
from mlab_pcs.auth import Authenticator
from mlab_pcs.config import ACTIVITY_KINDS, ROLE_NAMES, UPDATE_MODES, Settings, activity_kinds, activity_text, valid_room
from mlab_pcs.db import MESSAGE_DAYS, Database, Message, Pc, Room, SharedFile, Wallpaper, WebSession, iso, parse_iso
from mlab_pcs.devices import COOKIE_AGE, Devices, label
from mlab_pcs.handover import Handovers, Site
from mlab_pcs.oidc import Oidc, OidcError, safe_next
from mlab_pcs.passwords import MAX_LENGTH, MIN_LENGTH, Limiter, Passwords, Refused, Unavailable, WrongPassword
from mlab_pcs.screens import Screens, ScreenError, VeyonKey, key_for
from mlab_pcs.staff import ADMIN, Directory, DirectoryError, Person

log = logging.getLogger(__name__)

COOKIE = "mlab_pcs_session"
FLOW_COOKIE = "mlab_pcs_signin"   # binds a password sign-in to the browser that started it (ADR 0012)
WRITE_HEADER = "x-mlab-dashboard"
MAX_ACTIVITY = 2000
WRONG_PASSWORD_SECONDS = 1.0
MAX_JOBS = 50

_USER = re.compile(r"^([^@/$\s]{1,64})@([A-Za-z0-9.-]+)$")
_ACCOUNT = admission.ACCOUNT
_PC = re.compile(r"^[A-Za-z0-9-]{1,15}$")
MAX_FLAG_NOTE = 200   # characters
MAX_FLAGS = 100       # per student

Handler = Callable[[Request, WebSession], Awaitable[Response]]


def error(message: str, status: int, headers: dict[str, str] | None = None, **more: Any) -> JSONResponse:
    return JSONResponse({"error": message, **more}, status, headers=headers)


@dataclass
class Job:
    """A slow change, such as downloading an installer, that the dashboard follows."""
    id: str
    label: str
    by: str
    state: str = "queued"        # queued, running, done or failed
    message: str = ""
    started: str = ""
    finished: str = ""
    lines: list[str] = field(default_factory=list)

    def json(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "by": self.by, "state": self.state, "message": self.message,
                "started": self.started, "finished": self.finished, "lines": self.lines[-20:]}


class Jobs:
    """Runs jobs one at a time, so two downloads never race on the catalog."""

    def __init__(self, now: Callable[[], datetime]):
        self._now = now
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlab-job")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    def start(self, label: str, by: str, work: Callable[[Job], str]) -> Job:
        job = Job(f"j{next(self._ids)}", label, by)
        with self._lock:
            self._jobs[job.id] = job
            for old in list(self._jobs)[:-MAX_JOBS]:
                del self._jobs[old]
        self._pool.submit(self._run, job, work)
        return job

    def _run(self, job: Job, work: Callable[[Job], str]) -> None:
        job.state, job.started = "running", iso(self._now())
        try:
            job.message, job.state = work(job), "done"
        except (catalog.CatalogError, winget.WingetError, OSError) as e:
            job.message, job.state = str(e), "failed"
        except Exception as e:  # noqa: BLE001 - a job must always end, and say why
            log.exception("Job %s failed", job.label)
            job.message, job.state = f"beklenmeyen hata: {e}", "failed"
        job.finished = iso(self._now())

    def all(self) -> list[Job]:
        with self._lock:
            return list(reversed(self._jobs.values()))

    def wait(self) -> None:
        """For tests: waits for every queued job."""
        self._pool.submit(lambda: None).result()


def routes(settings: Settings, db: Database, authenticator: Authenticator, directory: Directory | None,
           now: Callable[[], datetime], devices: Devices, handovers: Handovers, sign_ins: Sequence[Oidc] = (),
           registry_transport: Any = None, oidc: Oidc | None = None, screens: Screens | None = None,
           public_oidc: Oidc | None = None, passwords: Passwords | None = None,
           shelf: files.Shelf | None = None,
           second_factor: secondfactor.SecondFactor | None = None,
           gallery: wallpapers.Gallery | None = None,
           home_oidc: Oidc | None = None) -> tuple[list[Route], Jobs]:
    """sign_ins: every client of Authelia, the connected apps' too: the sign-in page's choice to stay signed in is for one of theirs."""
    pictures = gallery or wallpapers.Gallery(db)
    jobs = Jobs(now)
    limiter = Limiter()
    room_actions = actions.RoomActions(screens) if screens is not None else None

    def password_side(request: Request) -> tuple[Settings, Oidc | None]:
        """Password sign-in for the address the browser is at: inside the school, public (ADR 0022), or the start page's
        (ADR 0037)."""
        if at_home(request):
            return settings.home_side(), home_oidc
        if settings.is_public(request.headers.get("host")):
            return settings.public_side(), public_oidc
        return settings, oidc

    # --- Sessions --------------------------------------------------------------------------

    def at_home(request: Request) -> bool:
        return settings.is_home(request.headers.get("host"))

    def session_of(request: Request) -> WebSession | None:
        # The start page's sessions are its own: a cookie from there doesn't open the dashboard, nor the other way round.
        return devices.session(request.cookies.get(COOKIE), site_of(request).name)

    def site_of(request: Request) -> Site:
        if at_home(request):
            return Site(admission.HOME_SITE, True)
        return Site(admission.PANEL_SITE, settings.is_public(request.headers.get("host")))

    def others(request: Request) -> list[Site]:
        """The other sites that may know this browser."""
        here = site_of(request)
        return [site for site in connected.holders(settings, here.public) if site != here]

    def guard(handler: Handler, admin: bool = False, write: bool = False,
              lab: bool = True, master: bool = False,
              limited: bool = False, strong: bool = False, student: bool = False) -> Callable[[Request], Awaitable[Response]]:
        """lab: needs a lab PC role (teacher or admin); account admins without one get only /me and Accounts. master:
        needs both kinds of admin. limited: also for someone who must turn a second factor on first (ADR 0026).
        strong: only where a second factor was given in the last hours (ADRs 0032, 0039). student: also for students, who have a session on
        the start page only (ADR 0038)."""
        async def wrapped(request: Request) -> Response:
            if write and request.headers.get(WRITE_HEADER) != "1":
                return error(f"changes need the {WRITE_HEADER} header", 403)
            session = await run_in_threadpool(session_of, request)
            if session is None:
                return error("önce giriş yapın", 401)
            if session.role == admission.STUDENT and not student:
                return error("bu bölüm öğretmen ve yöneticiler için", 403)
            if session.limited and not limited:
                return error("önce doğrulama kodunu açın", 403, code="second-factor")
            if master and not session.master:
                return error("bunu yalnızca hem yönetici hem hesap yöneticisi olanlar yapabilir", 403)
            if lab and session.role is None:
                return error("bu bölüm laboratuvar öğretmen ve yöneticileri için", 403)
            if admin and session.role != ADMIN:
                return error("bunu yalnızca yöneticiler yapabilir", 403)
            if strong and not session.strong:
                return error("bunun için doğrulama kodunu girin", 403, code="strong")
            response = await handler(request, session)
            response.headers.setdefault("Cache-Control", "no-store")
            return response
        return wrapped

    def me(session: WebSession) -> dict[str, Any]:
        if session.role == admission.STUDENT:   # on the start page, where only the name shows; nothing about how things are set
            return {"account": session.account, "name": session.name, "role": session.role, "rooms": [],
                    "activity": {"on": [], "allowed": [], "days": 0}, "accounts": {"on": False, "admin": False}, "screens": False,
                    "teacherApp": False, "updates": False, "files": False, "apps": [], "photo": None, "master": False,
                    "mustAddSecondFactor": False, "remote": False, "strong": False}
        rooms = ([r.name for r, _ in db.rooms()] if session.role == ADMIN
                 else db.teacher_rooms(session.account) if session.role else [])
        return {"account": session.account, "name": session.name, "role": session.role, "rooms": rooms,
                "activity": activity_state(),
                # ADR 0010: everyone signed in may reset students' passwords; account admins do the rest.
                "accounts": {"on": settings.accounts_on, "admin": session.accounts},
                "screens": screens is not None and session.role is not None,
                # ADR 0014: the program can be downloaded from the dashboard, for staff's own Windows PCs.
                "teacherApp": bool(settings.teacher_app),
                "updates": settings.updates, "files": shelf is not None,
                # ADR 0028: other apps behind the same sign-in, for those with a lab PC role.
                "apps": [{"id": a.id, "title": a.title} for a in settings.connected if admission.may_use_app(a, session.role, False)],
                # When it was set, so that a page can tell a new one from the old; None: no photo.
                "photo": db.photos().get(session.account.lower()),
                "master": session.master and second_factor is not None, "mustAddSecondFactor": session.limited,
                # ADR 0032: commands and SSH, and whether this session may use them.
                "remote": settings.remote and session.role == ADMIN, "strong": session.strong}

    def activity_state() -> dict[str, Any]:
        return {"on": list(settings.activity_on(db.activity_parts())), "allowed": list(settings.activity_allowed),
                "days": settings.activity_days}

    def changed(session: WebSession, action: str, detail: str) -> None:
        db.log_change(now(), session.account, action, detail)

    async def login(request: Request) -> Response:
        # A ticket, when the browser sends one, says who is at the keyboard now: it beats the cookie.
        if "authorization" not in request.headers and (session := await run_in_threadpool(session_of, request)):
            return JSONResponse(await run_in_threadpool(me, session), headers={"Cache-Control": "no-store"})
        if directory is None:
            return error("panel kurulmamış (MLAB_PCS_ADMINS, MLAB_PCS_TEACHERS veya MLAB_PCS_ACCOUNT_ADMINS)", 503)
        if settings.is_public(request.headers.get("host")):
            # The inside address, where a school PC's browser signs them in with Windows (ADR 0036).
            # elsewhere: they may be signed in at the start page, or the other way round (ADR 0039).
            password = password_side(request)[1] is not None
            return error("şifrenizle giriş yapın", 401, password=password, school=settings.dashboard_url or None,
                         elsewhere=password and bool(others(request)))
        auth = await run_in_threadpool(authenticator.authenticate, request.headers.get("authorization"))
        if auth.principal is None:
            return error("okul bilgisayarında okul hesabınızla Windows'a giriş yapın", 401,
                         {"WWW-Authenticate": "Negotiate"}, password=oidc is not None)
        mutual = {"WWW-Authenticate": f"Negotiate {auth.response_token}"} if auth.response_token else {}
        m = _USER.match(auth.principal)
        if not m or m.group(2).upper() != settings.realm.upper():
            log.warning("Dashboard sign-in refused for %s: not a user of %s", auth.principal, settings.realm)
            return error("yalnızca okul hesapları giriş yapabilir", 403, mutual)
        try:
            person = await run_in_threadpool(directory.lookup, m.group(1))
        except DirectoryError as e:
            log.error("Dashboard sign-in for %s: %s", m.group(1), e)
            return error("gruplarınız şu an okunamıyor; bir dakika sonra tekrar deneyin", 503, mutual)
        if person is None or not person.allowed:
            log.info("Dashboard sign-in refused for %s: not a teacher or admin", m.group(1))
            return error("panel öğretmen ve yöneticiler içindir", 403, mutual, password=oidc is not None)

        token, session = await open_session(request, person, "Windows", password=False)
        response = JSONResponse(await run_in_threadpool(me, session), headers={**mutual, "Cache-Control": "no-store"})
        set_session_cookie(response, token, session.kept)
        return response

    async def open_session(request: Request, person: Person, how: str, **more: bool) -> tuple[str, WebSession]:
        opened = await run_in_threadpool(lambda: devices.open(
            person, site_of(request).name, agent=request.headers.get("user-agent"), old=request.cookies.get(COOKIE), **more))
        log.info("Dashboard sign-in: %s (%s), %s", person.account,
                 ", ".join(filter(None, (person.role, "account admin" if person.accounts else None))), how)
        return opened

    def set_session_cookie(response: Response, token: str, kept: bool) -> None:
        # Lax: a link to a page here from elsewhere, or from a connected app, should find them signed in. Changes need WRITE_HEADER.
        response.set_cookie(COOKIE, token, max_age=COOKIE_AGE if kept else None, path="/", secure=True, httponly=True, samesite="lax")

    # --- Password sign-in through Authelia (ADR 0012) --------------------------------------

    def back(path: str, problem: str | None = None) -> Response:
        """Sends the browser back to the dashboard; a problem goes as ?giris=<code>, never a name."""
        target = "/" if problem else path
        response = RedirectResponse(f"{target}?giris={problem}" if problem else target, 303,
                                    headers={"Cache-Control": "no-store"})
        response.delete_cookie(FLOW_COOKIE, path="/api/manage/oidc", secure=True, httponly=True, samesite="lax")
        return response

    def authelia_signout(side: Settings, path: str) -> str:
        # Authelia has no OIDC logout: its own page ends its session, then goes to rd.
        if side.home_url and side.dashboard_url == side.home_url:
            # It returns only to addresses with a session cookie of their own in its settings, and the domain itself can't
            # have one next to auth.<domain>'s. So: through the dashboard's address.
            side, path = settings.public_side(), f"{launcher.RETURN}?{urlsplit(path).query or 'out'}"
        return f"{side.oidc_issuer}/logout?" + urlencode({"rd": side.dashboard_url + path})

    def refuse(side: Settings, problem: str) -> Response:
        """Authelia signed the user in, but they may not come in. Ending Authelia's session too
        lets the next try name another account, instead of coming straight back here."""
        response = back("/", problem)
        response.headers["location"] = authelia_signout(side, f"/?giris={problem}")
        return response

    def once_more(request: Request, side: Settings, path: str, keep: bool) -> Response:
        """Authelia let them through without asking (Handovers.spend): it forgets them, and they start again."""
        query = {"next": safe_next(path)} | promise(keep)
        response = back("/")
        response.headers["location"] = authelia_signout(side, "/?" + urlencode(query) if at_home(request) else
                                                        "/api/manage/oidc/start?" + urlencode(query | {"direct": "1"}))
        return response

    def ask_code(side: Settings, path: str, keep: bool) -> Response:
        """Back to the sign-in page, where Authelia still knows who it is. `kod` makes our page ask for the code; the
        sign-in after it comes back here, with `k` if they chose to stay signed in."""
        response = back("/")
        response.headers["location"] = f"{side.oidc_issuer}/?" + urlencode({"kod": "1", "next": path} | promise(keep))
        return response

    def promise(keep: bool) -> dict[str, str]:
        word = handovers.promise(keep)
        return {"k": word} if word else {}

    async def return_home(request: Request) -> Response:
        """From the dashboard's public address to the start page (ADR 0037): after Authelia's sign-out page, or after the
        sign-in page asked for a code."""
        if not settings.home_url or at_home(request):
            return error("böyle bir sayfa yok", 404)
        q = request.query_params
        if "giris" in q:
            path = "/?" + urlencode({"giris": q["giris"] if q["giris"] in ("denied", "mfa", "passkey") else "failed"})
        else:
            path = "/" if "out" in q else "/api/manage/oidc/start?" + urlencode(
                {"next": safe_next(q.get("next"))} | ({"k": q["k"]} if "k" in q else {}))
        return RedirectResponse(settings.home_url + path, 303, headers={"Cache-Control": "no-store"})

    async def oidc_start(request: Request) -> Response:
        """The way in. Someone the start page or the dashboard already knows comes in without a password (ADR 0039), unless
        `direct`: they've been asked. `quiet`: if nobody knows them, back to the page instead of the sign-in.
        `again`: they're in, and something takes a passkey used lately."""
        if password_side(request)[1] is None:
            return error("şifreyle giriş kurulmamış", 404)
        q, path = request.query_params, safe_next(request.query_params.get("next"))
        keep = handovers.promised(q.get("k"))
        if "again" not in q and await run_in_threadpool(session_of, request):
            return back(path)
        ask = others(request)
        if not ask or "direct" in q or "again" in q:
            return await to_authelia(request, path, keep)
        state = handovers.begin(site_of(request), path, ask, "quiet" in q, keep)
        response = RedirectResponse(connected.address(settings, ask[0]) + handover.GIVE + "?" + urlencode({"state": state}), 303,
                                    headers={"Cache-Control": "no-store"})
        response.set_cookie(handover.cookie(state), state, max_age=handover.FLOW_SECONDS, path="/", secure=True, httponly=True, samesite="lax")
        return response

    async def to_authelia(request: Request, path: str, keep: bool) -> Response:
        try:
            url, state = await password_side(request)[1].start(path, keep)
        except OidcError as e:
            log.error("Password sign-in: Authelia can't be reached: %s", e)
            return back("/", "unavailable")
        response = RedirectResponse(url, 303, headers={"Cache-Control": "no-store"})
        # Lax, not Strict: the browser comes back from Authelia's address, and must bring it.
        response.set_cookie(FLOW_COOKIE, state, max_age=600, path="/api/manage/oidc", secure=True, httponly=True,
                            samesite="lax")
        return response

    async def hand_over(request: Request) -> Response:
        """Another site of ours asks whether this browser is signed in here (handover.py)."""
        if request.headers.get("sec-fetch-dest", "document") != "document":
            return Response(status_code=403)    # only a page being opened, not a part of one
        here, state = site_of(request), request.query_params.get("state", "")
        flow = handovers.flow(state)
        if flow is None or here not in flow.ask:
            return back("/", "failed")
        to, session = flow.site, await run_in_threadpool(session_of, request)
        app = to.name not in (admission.PANEL_SITE, admission.HOME_SITE)
        arrive = connected.ARRIVE if app else handover.ARRIVE
        answer = admission.may_go_on(settings, session, to) if session else None
        if answer == admission.MUST_ADD:
            return back("/account/")
        if answer == admission.IN:
            url = connected.back_to(settings, to, arrive, state, handovers.give(state, to, session.device))
        elif answer == admission.DENIED and app:
            log.info("Not on to %s: %s may not use it", to.name, session.account)
            return back("/", "app")
        elif rest := flow.ask[flow.ask.index(here) + 1:]:
            url = connected.address(settings, rest[0]) + handover.GIVE + "?" + urlencode({"state": state})
        else:
            url = connected.back_to(settings, to, arrive, state)
        return RedirectResponse(url, 303, headers={"Cache-Control": "no-store"})

    async def arrive(request: Request) -> Response:
        """Back from the sites that were asked, with a ticket if one of them knows this browser."""
        q, here = request.query_params, site_of(request)
        state = q.get("state", "")
        flow = handovers.finish(state, request.cookies.get(handover.cookie(state)), here)
        device = handovers.take(q.get("ticket", ""), state, here)
        if flow is None:
            log.warning("Coming in from another site failed: not this browser's, or too late")
            return back("/", "failed")
        if given := await run_in_threadpool(devices.hand_on, device, here.name) if device else None:
            token, session = given
            log.info("Dashboard sign-in: %s (%s), from the other site", session.account, session.role)
            response = back(flow.next)
            set_session_cookie(response, token, session.kept)
        elif flow.quiet:
            response = back(flow.next + ("&" if "?" in flow.next else "?") + "giris=none")
        else:
            response = await to_authelia(request, flow.next, flow.keep)
        response.delete_cookie(handover.cookie(state), path="/", secure=True, httponly=True, samesite="lax")
        return response

    async def oidc_callback(request: Request) -> Response:
        side, oidc = password_side(request)
        if oidc is None or directory is None:
            return error("şifreyle giriş kurulmamış", 404)
        q = request.query_params
        if q.get("error"):
            # access_denied: the user turned back at Authelia, or its policy refused them.
            log.info("Password sign-in ended at Authelia: %s", q.get("error"))
            if q.get("error") == "access_denied" and side is not settings:
                return refuse(side, "denied")  # the public client is for staff only, and Authelia still has them signed in
            return back("/", "cancelled" if q.get("error") == "access_denied" else "failed")
        try:
            who, next_path = await oidc.finish(q.get("state", ""), request.cookies.get(FLOW_COOKIE), q.get("code", ""))
        except OidcError as e:
            log.warning("Password sign-in failed: %s", e)
            return back("/", "failed")
        if not handovers.fresh(who.username, who.at):
            return once_more(request, side, next_path, who.keep)
        verdict = await admission.judge(who, side, db, directory, at_home(request) and admission.students_outside(settings))
        person, limited = verdict.person, verdict.answer == admission.MUST_ADD
        if verdict.answer in (admission.FAILED, admission.UNAVAILABLE):
            return back("/", verdict.answer)
        if verdict.answer == admission.PASSKEY:
            return refuse(side, "passkey")
        if verdict.answer == admission.DENIED or person is None:
            return refuse(side, "denied")
        if verdict.answer == admission.CODE:
            path = safe_next(next_path)
            return ask_code(side, launcher.RETURN + "?" + urlencode({"next": path}) if at_home(request) else path, who.keep)
        if limited and at_home(request):    # turned on in the dashboard
            response = back("/")
            response.headers["location"] = launcher.at_panel(settings, "/account/", direct="1", **promise(who.keep))
            return response
        if limited and second_factor is None:
            log.warning("Password sign-in refused for %s: no second factor", person.account)
            return refuse(side, "mfa")
        if not handovers.spend(who.username, who.at):
            return once_more(request, side, next_path, who.keep)
        token, session = await open_session(request, person, "passkey" if who.passkey else "password and second factor" if who.second_factor else
                                            "password, must turn on a second factor" if limited else "password",
                                            password=True, limited=limited, code=who.second_factor or who.passkey, kept=who.keep)
        response = back(safe_next(next_path))
        set_session_cookie(response, token, session.kept)
        return response

    async def logout(request: Request) -> Response:
        result: dict[str, Any] = {"ok": True}
        side, oidc = password_side(request)
        if session := await run_in_threadpool(session_of, request):
            await run_in_threadpool(devices.leave, session)
            if session.password and oidc is not None:
                # Without this, the next person on a borrowed laptop would get straight back in.
                result["signout"] = authelia_signout(side, "/")
        response = JSONResponse(result)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    async def open_app(request: Request) -> Response:
        """To a connected app (ADR 0028), from the menu and after a sign-in here. The app's own way in decides whether they may come in."""
        public = settings.is_public(request.headers.get("host"))
        app = next((a for a in settings.connected if a.id == request.path_params["id"]), None)
        if app is None or (public and not app.public_url):
            return error("böyle bir uygulama yok", 404)
        return RedirectResponse(connected.open_address(settings, app, public, request.query_params.get("next") or "/"), 303,
                                headers={"Cache-Control": "no-store"})

    # --- The start page (ADR 0037) ---------------------------------------------------------

    def start_page(request: Request, session: WebSession) -> dict[str, Any]:
        host = request.headers.get("host")
        apps = launcher.apps(settings, session.role, session.accounts, settings.is_public(host), at_home(request), shelf is not None)
        found = {a.id for a in apps}
        return {"apps": [a.json() for a in apps], "pins": [p for p in db.pins(session.account) if p in found],
                # Hesabım is a page of the dashboard, so students have none.
                "account": None if session.role == admission.STUDENT else
                launcher.at_panel(settings, "/account/") if at_home(request) else "/account/"}

    async def read_start_page(request: Request, session: WebSession) -> Response:
        if not settings.home_url:
            return error("başlangıç sayfası kapalı", 404)
        return JSONResponse(await run_in_threadpool(start_page, request, session))

    async def set_pins(request: Request, session: WebSession) -> Response:
        """All of them, in their order."""
        if not settings.home_url:
            return error("başlangıç sayfası kapalı", 404)
        pins = (await _body(request) or {}).get("pins")
        if not isinstance(pins, list) or not all(isinstance(p, str) for p in pins) or len(set(pins)) != len(pins):
            return error("sabitlenen uygulamalar gerekli", 400)

        def store() -> Response:
            if not set(pins) <= {a["id"] for a in start_page(request, session)["apps"]}:
                return error("böyle bir uygulama yok", 400)
            db.set_pins(session.account, pins, now())
            return JSONResponse(start_page(request, session))
        return await run_in_threadpool(store)

    async def app_info(request: Request) -> Response:
        """For the teacher program (ADR 0014), without a session: the other sites the dashboard
        sends the browser to, which the program may open in its own window (Authelia's sign-in and
        sign-out pages). Everything else opens in the default browser."""
        side, oidc = password_side(request)
        origins = [_origin(side.oidc_issuer)] if oidc is not None else []
        origins += [a.public_url if side is not settings else a.url for a in settings.connected]
        origins += [settings.home_url] if side is not settings else []    # it's asked who they are (ADR 0039)
        return JSONResponse({"origins": [o for o in origins if o]})

    # --- Changing one's own password (ADR 0024) --------------------------------------------

    async def signin_info(request: Request) -> Response:
        """For the sign-in page, which is at Authelia's address: where the dashboard is, and for how many days it can
        offer to stay signed in (0: not at all). passkeys: whether anyone can have one."""
        side, _ = password_side(request)
        return JSONResponse({"dashboard": side.dashboard_url, "keepDays": settings.keep_days, "passkeys": second_factor is not None},
                            headers={"Cache-Control": "no-store"})

    async def stay_signed_in(request: Request) -> Response:
        """The sign-in page's checkbox (ADR 0039), for the sign-in Authelia is about to send back here. Without a state there's
        none yet: the answer's `k` goes to the one that will start."""
        if request.headers.get(WRITE_HEADER) != "1":
            return error(f"changes need the {WRITE_HEADER} header", 403)
        body = await _body(request) or {}
        state, keep = body.get("state"), body.get("keep")
        if state is None and keep is True:
            return JSONResponse(promise(settings.keep_days > 0))
        if not isinstance(state, str) or not isinstance(keep, bool):
            return error("state ve keep gerekli", 400)
        return JSONResponse({"ok": any([client.keep(state, keep and settings.keep_days > 0) for client in sign_ins])})

    async def temporary_password(request: Request) -> Response:
        """For the sign-in page: replaces a temporary password, which Authelia can't sign in with. Without
        a new one it only says whether that's why Authelia refused."""
        if request.headers.get(WRITE_HEADER) != "1":
            return error(f"changes need the {WRITE_HEADER} header", 403)
        body = await _body(request) or {}
        username = body.get("username")
        # Usernames are ASCII (ADR 0001). AD might read another letter as one of these, the limiter wouldn't.
        if not isinstance(username, str) or not username.isascii() or not _ACCOUNT.match(username.strip()):
            return error("kullanıcı adı veya şifre yanlış", 403, code="wrong")

        def may(person: Person | None) -> Response | None:
            student = person is not None and person.student and person.active and admission.students_outside(settings)   # ADR 0038
            if settings.is_public(request.headers.get("host")) and not (student or (person and person.allowed)):
                return error("dışarıdan yalnızca öğretmen ve yöneticiler girebilir", 403, code="staff")
            if person is None or not person.must_change:
                # Any other password is changed from inside a session, which may have needed a second factor.
                return error("bu şifre geçici değil", 409, code="permanent")
            return None

        return await change_password(username.strip(), body, may, check_only="new" not in body)

    async def own_password(request: Request, session: WebSession) -> Response:
        response = await change_password(session.account, await _body(request) or {}, lambda person: None,
                                         wrong="şu anki şifre yanlış")
        if response.status_code == 200:
            await run_in_threadpool(end_others, session)
            await run_in_threadpool(new_password, session)
        return response

    def new_password(session: WebSession) -> None:
        """This device stays, though the password isn't the one it signed in with any more."""
        db.new_password(session.device)
        db.remove_passkeys(session.account)
        try:
            devices.check(session.account)
        except DirectoryError as e:    # the next look brings its date
            log.warning("Reading %s after a new password: %s", session.account, e)

    def end_others(session: WebSession) -> int:
        """After a change that keeps someone out, whoever is already in goes too: every other device."""
        return db.end_devices(session.account, session.device)

    # --- One's devices (ADR 0039) ----------------------------------------------------------

    def device_list(session: WebSession) -> Response:
        return JSONResponse({"devices": [
            {"id": d.id, "label": d.label, "usedAt": d.used_at, "kept": d.kept, "current": d.id == session.device}
            for d in db.devices(session.account) if parse_iso(d.expires_at) > now()]})

    async def list_devices(request: Request, session: WebSession) -> Response:
        return await run_in_threadpool(device_list, session)

    async def remove_device(request: Request, session: WebSession) -> Response:
        if not await run_in_threadpool(db.end_device, request.path_params["id"], session.account):
            return error("böyle bir cihaz yok", 404)
        return await run_in_threadpool(device_list, session)

    async def remove_devices(request: Request, session: WebSession) -> Response:
        """All but this one."""
        await run_in_threadpool(end_others, session)
        return await run_in_threadpool(device_list, session)

    async def give_code(request: Request, session: WebSession) -> Response:
        """For what needs a code given recently: in place, without signing in again."""
        async def step(password: str, body: dict[str, Any]) -> Response:
            if not await run_in_threadpool(db.second_factor, session.account):
                return error("önce Hesabım sayfasından doğrulama kodunu açın", 409, code="none")
            if not _is_code(code := body.get("code")):
                raise secondfactor.WrongCode
            if refusal := may_try(session):
                return refusal
            await second_factor.check(session.account, password, code)
            limiter.right(session.account)
            await run_in_threadpool(db.gave_code, session.device, now())
            fresh = await run_in_threadpool(session_of, request)
            return JSONResponse(await run_in_threadpool(me, fresh or session))
        return await second_factor_step(request, session, step)

    # --- One's own account (ADR 0026) ------------------------------------------------------

    async def own_account(request: Request, session: WebSession) -> Response:
        return JSONResponse(await run_in_threadpool(account_state, session))

    def account_state(session: WebSession) -> dict[str, Any]:
        on = second_factor is not None
        return {"password": passwords is not None, "secondFactor": db.second_factor(session.account) if on else None,
                "passkeys": [{"id": k.id, "name": k.name, "public": k.public, "createdAt": k.created_at}
                             for k in db.passkeys(session.account)] if on else None}

    async def second_factor_step(request: Request, session: WebSession,
                                 step: Callable[[str, dict[str, Any]], Awaitable[Response]]) -> Response:
        """What the requests below have in common: `step` gets the password, and its failures become answers."""
        body = await _body(request) or {}
        password = body.get("password", "")
        if second_factor is None:
            return error("doğrulama kodu kurulmamış", 404)
        if not isinstance(password, str) or len(password) > 1024 or not _sendable(password):
            return error("şifre yanlış", 403, code="wrong")
        try:
            return await step(password, body)
        except secondfactor.WrongPassword:
            return error("şifre yanlış", 403, code="wrong")
        except secondfactor.WrongCode:
            return error("kod yanlış ya da daha önce kullanıldı; yeni kodu bekleyin", 403, code="code")
        except (secondfactor.Unavailable, DirectoryError) as e:
            log.error("Second factor for %s: %s", session.account, e)
            return error("şu an yapılamıyor; biraz sonra tekrar deneyin", 503, code="unavailable")

    def may_try(session: WebSession) -> Response | None:
        """Tries at a password or code here count with those at changing the password (ADR 0024)."""
        return None if limiter.attempt(session.account) else \
            error("çok fazla yanlış deneme; 10 dakika sonra tekrar deneyin", 429, code="blocked")

    async def begin_second_factor(request: Request, session: WebSession) -> Response:
        import segno

        async def step(password: str, body: dict[str, Any]) -> Response:
            if await run_in_threadpool(db.second_factor, session.account):
                return error("doğrulama kodu zaten açık", 409)
            if refusal := may_try(session):
                return refusal
            secret, uri = await second_factor.begin(session.device, session.account, password)
            limiter.right(session.account)
            svg = segno.make(uri, error="m").svg_data_uri(omitsize=True, border=2, light="#fff")
            return JSONResponse({"secret": secret, "uri": uri, "svg": svg})
        return await second_factor_step(request, session, step)

    async def confirm_second_factor(request: Request, session: WebSession) -> Response:
        async def step(password: str, body: dict[str, Any]) -> Response:
            if not _is_code(code := body.get("code")):
                raise secondfactor.WrongCode
            if refusal := may_try(session):
                return refusal
            if not await second_factor.confirm(session.device, session.account, code):
                return error("süre doldu; baştan başlayın", 409, code="expired")
            limiter.right(session.account)
            await run_in_threadpool(db.set_second_factor, session.account, True)
            await run_in_threadpool(db.gave_code, session.device, now())
            await run_in_threadpool(end_others, session)
            await run_in_threadpool(changed, session, "second factor on", "")
            return JSONResponse({"ok": True})
        return await second_factor_step(request, session, step)

    async def remove_second_factor(request: Request, session: WebSession) -> Response:
        async def step(password: str, body: dict[str, Any]) -> Response:
            if not _is_code(code := body.get("code")):
                raise secondfactor.WrongCode
            if refusal := may_try(session):
                return refusal
            await second_factor.remove(session.account, password, code)
            limiter.right(session.account)
            await run_in_threadpool(db.set_second_factor, session.account, False)
            await run_in_threadpool(changed, session, "second factor off", "")
            return JSONResponse({"ok": True})
        return await second_factor_step(request, session, step)

    # --- Passkeys (ADR 0039) -------------------------------------------------------------------

    async def begin_passkey(request: Request, session: WebSession) -> Response:
        """Where the browser goes on: the sign-in page, whose address the passkey will be for. It takes the code too from
        whoever has one, or the password alone could make something that stands for both."""
        async def step(password: str, body: dict[str, Any]) -> Response:
            has_code = await run_in_threadpool(db.second_factor, session.account)
            if has_code and not _is_code(body.get("code")):
                raise secondfactor.WrongCode
            if refusal := may_try(session):
                return refusal
            public, person = site_of(request).public, await run_in_threadpool(directory.lookup, session.account)
            if person is None or not person.allowed:
                return error("hesap bulunamadı", 403)
            await run_in_threadpool(db.end_old_passkeys, session.account, person.password_set)
            have = await run_in_threadpool(db.passkeys, session.account)
            name = new_name(label(request.headers.get("user-agent")), {k.name for k in have})
            ticket = await second_factor.begin_passkey(session.account, password, body["code"] if has_code else None,
                                                       person.password_set, session.device, name, public, {k.kid for k in have if k.public == public})
            limiter.right(session.account)
            # After #: it isn't sent to a server, nor kept in one's log.
            return JSONResponse({"url": f"{password_side(request)[0].oidc_issuer}/#anahtar={ticket}"})
        return await second_factor_step(request, session, step)

    async def make_passkey(request: Request) -> Response:
        """For the sign-in page: whose passkey a ticket is for, and with `begin` what the browser needs to make it."""
        body, new = await passkey_ticket(request)
        if new is None:
            return error("süre doldu; Hesabım sayfasından yeniden başlayın", 409, code="expired")
        answer: dict[str, Any] = {"account": new.account}
        if body.get("begin") is True:
            try:
                answer["options"] = await second_factor.passkey_options(new)
            except secondfactor.Unavailable as e:
                log.error("Passkey for %s: %s", new.account, e)
                return error("şu an yapılamıyor; biraz sonra tekrar deneyin", 503, code="unavailable")
        return JSONResponse(answer, headers={"Cache-Control": "no-store"})

    async def finish_passkey(request: Request) -> Response:
        body, new = await passkey_ticket(request)
        if new is None or await run_in_threadpool(db.device, new.device) is None:    # signed out meanwhile
            return error("süre doldu; Hesabım sayfasından yeniden başlayın", 409, code="expired")
        if not isinstance(body.get("response"), dict):
            return error("response gerekli", 400)
        try:
            kid = await second_factor.finish_passkey(body["ticket"], body["response"])
        except secondfactor.Unavailable as e:
            log.error("Passkey for %s: %s", new.account, e)
            return error("şu an yapılamıyor; biraz sonra tekrar deneyin", 503, code="unavailable")
        if kid is None:
            return error("geçiş anahtarı eklenemedi", 400, code="refused")
        try:
            person = await run_in_threadpool(directory.lookup, new.account)
        except DirectoryError as e:
            log.error("Passkey for %s: %s", new.account, e)
            return error("şu an yapılamıyor; biraz sonra tekrar deneyin", 503, code="unavailable")
        # A password changed since the dialog has ended the sign-in that asked, noticed or not.
        if person is None or not person.allowed or person.must_change or person.password_set != new.password_set:
            return error("süre doldu; Hesabım sayfasından yeniden başlayın", 409, code="expired")

        def store() -> None:
            db.add_passkey(new.account, new.public, new.name, kid, person.password_set, now())
            db.log_change(now(), new.account, "passkey added", new.name)
        await run_in_threadpool(store)
        return JSONResponse({"ok": True})

    async def passkey_ticket(request: Request) -> tuple[dict[str, Any], secondfactor.NewPasskey | None]:
        body = await _body(request) or {}
        ticket = body.get("ticket")
        if second_factor is None or request.headers.get(WRITE_HEADER) != "1" or not isinstance(ticket, str):
            return body, None
        return body, second_factor.new_passkey(ticket)

    async def remove_passkey(request: Request, session: WebSession) -> Response:
        async def step(password: str, body: dict[str, Any]) -> Response:
            key = next((k for k in await run_in_threadpool(db.passkeys, session.account) if k.id == request.path_params["id"]), None)
            if key is None:
                return error("böyle bir geçiş anahtarı yok", 404)
            if refusal := may_try(session):
                return refusal
            await second_factor.remove_passkey(session.account, password, key.public, key.kid)
            limiter.right(session.account)

            def forget() -> dict[str, Any]:
                db.remove_passkeys(session.account, key.id)
                changed(session, "passkey removed", key.name)
                return account_state(session)
            return JSONResponse(await run_in_threadpool(forget))
        return await second_factor_step(request, session, step)

    # --- What else takes a shell on the server (ADR 0026) ------------------------------------

    async def master_accounts(request: Request, session: WebSession) -> Response:
        try:
            people = await run_in_threadpool(directory.staff, True)
        except DirectoryError as e:
            return error(str(e), 503)

        def collect() -> list[dict[str, Any]]:
            factors, open_now, keys = {a.lower() for a in db.second_factors()}, db.web_sessions(now()), db.passkey_accounts()
            return [{"account": p.account, "name": p.name, "role": p.role, "accounts": p.accounts,
                     "secondFactor": p.account.lower() in factors, "passkey": p.account.lower() in keys, "sessions": open_now.get(p.account.lower(), 0)}
                    for p in people]
        return JSONResponse({"accounts": await run_in_threadpool(collect), "secondFactorFor": settings.oidc_mfa})

    async def take_off_second_factor(request: Request, session: WebSession) -> Response:
        """For a lost phone: the code and the passkeys. It takes the admin's own password, so that a page left open isn't
        enough. Authelia keeps the old secret, which nothing asks for any more; turning it on again replaces it. It keeps the
        passkeys too, which count no more (admission.judge); adding one again clears them there."""
        account = request.path_params["account"]
        password = (await _body(request) or {}).get("password")
        if account.lower() == session.account.lower():
            return error("kendi kodunuzu Hesabım sayfasından kapatın", 400)
        if passwords is None:
            return error("şifre denetimi kurulmamış", 404)
        if not isinstance(password, str) or not password or len(password) > 1024 or not _sendable(password):
            return error("şifreniz yanlış", 403, code="wrong")
        if refusal := may_try(session):
            return refusal
        try:
            await run_in_threadpool(passwords.check, session.account, password)
        except WrongPassword:
            return error("şifreniz yanlış", 403, code="wrong")
        except Unavailable as e:
            log.error("Checking %s's password: %s", session.account, e)
            return error("şu an yapılamıyor; biraz sonra tekrar deneyin", 503, code="unavailable")
        limiter.right(session.account)

        def take_off() -> bool:
            if not db.remove_passkeys(account) and not db.second_factor(account):
                return False
            db.set_second_factor(account, False)
            db.end_devices(account)
            changed(session, "second factor taken off", account)
            return True
        return JSONResponse({"ok": True}) if await run_in_threadpool(take_off) else \
            error("bu hesapta doğrulama kodu açık değil", 409)

    async def end_sessions(request: Request, session: WebSession) -> Response:
        """Ends someone's sign-ins on every device; one's own, except this one."""
        account = request.path_params["account"]
        own = account.lower() == session.account.lower()
        ended = await run_in_threadpool(db.end_devices, account, session.device if own else "")
        if ended:
            await run_in_threadpool(changed, session, "sessions ended", f"{account}: {ended}")
        return JSONResponse({"ended": ended})

    async def set_photo(request: Request, session: WebSession) -> Response:
        photo = bytearray()
        async for chunk in request.stream():
            photo += chunk
            if len(photo) > photos.MAX_BYTES:
                return error("fotoğraf çok büyük", 413)
        if (clean := photos.cleaned(bytes(photo))) is None:
            return error("bu fotoğraf kullanılamıyor", 400)
        await run_in_threadpool(db.set_photo, session.account, clean, now())
        return JSONResponse(await run_in_threadpool(me, session))

    async def remove_photo(request: Request, session: WebSession) -> Response:
        await run_in_threadpool(db.set_photo, session.account, None, now())
        return JSONResponse(await run_in_threadpool(me, session))

    async def list_photos(request: Request, session: WebSession) -> Response:
        return JSONResponse({"photos": await run_in_threadpool(db.photos)})

    async def read_photo(request: Request, session: WebSession) -> Response:
        photo = await run_in_threadpool(db.photo, request.path_params["account"])
        if photo is None:
            return error("fotoğraf yok", 404)
        return Response(photo, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff",
                                                                "Content-Security-Policy": "default-src 'none'; sandbox"})

    async def change_password(account: str, body: dict[str, Any],
                              may: Callable[[Person | None], Response | None], check_only: bool = False,
                              wrong: str = "kullanıcı adı veya şifre yanlış") -> Response:
        old, new = body.get("password"), "" if check_only else body.get("new")
        if passwords is None or directory is None:
            return error("şifre değiştirme kurulmamış", 404)
        if not isinstance(old, str) or not isinstance(new, str) or not old or len(old) > 1024:
            return error("şu anki ve yeni şifreyi yazın", 400, code="missing")
        if not _sendable(old):
            return error(wrong, 403, code="wrong")
        if not check_only and (not MIN_LENGTH <= len(new) <= MAX_LENGTH or not _sendable(new)):
            return error(f"yeni şifre en az {MIN_LENGTH} karakter olmalı", 400, code="short")
        if new == old:
            return error("yeni şifre şu ankinden farklı olmalı", 400, code="same")
        if not limiter.attempt(account):
            return error("çok fazla yanlış deneme; 10 dakika sonra tekrar deneyin", 429, code="blocked")
        started = asyncio.get_running_loop().time()
        try:
            ticket = await run_in_threadpool(passwords.check, account, old)
            limiter.right(account)
            person = await run_in_threadpool(directory.lookup, account)
            if refusal := may(person):
                return refusal
            if check_only:
                return JSONResponse({"temporary": True}, headers={"Cache-Control": "no-store"})
            await run_in_threadpool(passwords.change, ticket, new)
        except WrongPassword:
            # The same wait whether the account exists or not.
            await asyncio.sleep(max(0.0, WRONG_PASSWORD_SECONDS - (asyncio.get_running_loop().time() - started)))
            return error(wrong, 403, code="wrong")
        except Refused:
            return error("bu şifre kabul edilmedi; başka bir şifre deneyin", 400, code="refused")
        except (Unavailable, DirectoryError) as e:
            log.error("Password change for %s: %s", account, e)
            return error("şifre şu an değiştirilemiyor; biraz sonra tekrar deneyin", 503, code="unavailable")
        db.log_change(now(), person.account if person else account, "own password changed", "")
        return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})

    async def server_state(request: Request, session: WebSession) -> Response:
        return JSONResponse({"raid": await run_in_threadpool(raid.arrays, raid.SYS_BLOCK)})

    async def whoami(request: Request, session: WebSession) -> Response:
        return JSONResponse(await run_in_threadpool(me, session))

    async def teacher_app(request: Request, session: WebSession) -> Response:
        """The teacher program (ADR 0014), for anyone signed in. The browser records this address
        with the file (Windows' "mark of the web"), and the program takes its server from it."""
        if not settings.teacher_app or not Path(settings.teacher_app).is_file():
            return error("program yok", 404)
        return FileResponse(settings.teacher_app, media_type="application/vnd.microsoft.portable-executable",
                            filename=Path(settings.teacher_app).name)

    # --- PCs and rooms ---------------------------------------------------------------------

    def visible_pcs(session: WebSession) -> list[Pc]:
        pcs = db.pcs()
        if session.role == ADMIN:
            return pcs
        rooms = set(db.teacher_rooms(session.account))
        return [pc for pc in pcs if pc.room in rooms]

    def may_see(session: WebSession, pc: str) -> Pc | None:
        return next((p for p in visible_pcs(session) if p.name == pc), None)

    async def list_pcs(request: Request, session: WebSession) -> Response:
        pcs = await run_in_threadpool(visible_pcs, session)
        t = now()
        return JSONResponse({"pcs": [_pc_json(pc, settings, t) for pc in pcs], "checkInSeconds": settings.checkin_seconds})

    async def update_pc(request: Request, session: WebSession) -> Response:
        name = request.path_params["pc"].upper()
        body = await _body(request)
        if body is None or not _PC.match(name):
            return error("bad request", 400)
        pc = await run_in_threadpool(db.pc, name)
        if pc is None:
            return error(f"bilinmeyen bilgisayar: {name}", 404)
        if "role" in body:
            if body["role"] not in ROLE_NAMES:
                return error("role must be lab, general or teacher", 400)
            if body["role"] == agentconfig.GENERAL and agentconfig.too_old_for_general(pc.agent_version):
                return error("önce ajanı güncelleyin (en az 0.14.0)", 409)
        done = []
        if "room" in body:
            room = body["room"]
            if room is not None and (not isinstance(room, str) or not valid_room(room) or db.room(room) is None):
                return error("böyle bir derslik yok", 400)
            await run_in_threadpool(db.assign, name, room)
            done.append(f"derslik {room or 'yok'}")
        if "role" in body:
            await run_in_threadpool(db.set_role, name, body["role"])
            done.append(ROLE_NAMES[body["role"]])
        if done:
            await run_in_threadpool(changed, session, "PC changed", f"{name}: {', '.join(done)}")
        return JSONResponse(_pc_json(await run_in_threadpool(db.pc, name), settings, now()))

    # --- Screens, through Veyon's WebAPI (ADR 0013) -----------------------------------------

    def screen_host(session: WebSession, name: str) -> tuple[Pc, VeyonKey] | Response:
        """The PC to show and the key it trusts, if this user may see it and it's on; otherwise the refusal."""
        if screens is None:
            return error("ekranlar kurulmamış", 404)
        pc = may_see(session, name.upper()) if _PC.match(name) else None
        if pc is None:
            return error(f"bilinmeyen bilgisayar: {name}", 404)
        if not pc.address or not settings.is_online(pc.last_seen, now()):
            return error("bilgisayar kapalı", 409)
        key = key_for(settings, pc, db.room(pc.room) if pc.room else None)
        if key is None:
            return error("bu bilgisayar için Veyon anahtarı yok", 409)
        return pc, key

    async def pc_screen(request: Request, session: WebSession) -> Response:
        target = await run_in_threadpool(screen_host, session, request.path_params["pc"])
        if isinstance(target, Response):
            return target
        pc, key = target
        assert screens is not None and pc.address
        try:
            jpeg = await screens.frame(pc.address, key, _width(request, 320), SCREEN_QUALITY)
        except ScreenError as e:
            return error(str(e), e.status)
        return Response(jpeg, media_type="image/jpeg")

    async def pc_live(request: Request, session: WebSession) -> Response:
        """The screen as it changes, as one long multipart response that an <img> plays (MJPEG)."""
        target = await run_in_threadpool(screen_host, session, request.path_params["pc"])
        if isinstance(target, Response):
            return target
        pc, key = target
        assert screens is not None and pc.address
        host, width = pc.address, _width(request, 1280)
        try:
            first = await screens.frame(host, key, width, LIVE_QUALITY)
        except ScreenError as e:
            return error(str(e), e.status)
        log.info("Screens: %s watches %s live", session.account, pc.name)

        async def frames():
            started = last_check = loop.time()
            sent, previous = 0, b""
            jpeg = first
            try:
                yield b"--frame\r\n"
                while True:
                    if jpeg != previous:   # an unchanged screen sends nothing
                        # Twice: a browser shows a part only once the next one starts, so the copy brings the
                        # picture up now instead of when the screen next changes.
                        part = (b"Content-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode()
                                + b"\r\n\r\n" + jpeg + b"\r\n--frame\r\n")
                        yield part + part
                        previous, sent = jpeg, sent + 1
                    await asyncio.sleep(1 / LIVE_FPS)
                    if loop.time() - last_check > 30:   # signed out, or the session ran out: stop
                        last_check = loop.time()
                        if await run_in_threadpool(session_of, request) is None:
                            break
                    jpeg = await screens.frame(host, key, width, LIVE_QUALITY)
            except ScreenError as e:
                log.info("Screens: live view of %s ended: %s", pc.name, e)
            finally:
                log.info("Screens: %s stopped watching %s after %d s (%d pictures)", session.account, pc.name,
                         loop.time() - started, sent)

        loop = asyncio.get_running_loop()
        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    async def pc_lock(request: Request, session: WebSession) -> Response:
        target = await run_in_threadpool(screen_host, session, request.path_params["pc"])
        if isinstance(target, Response):
            return target
        pc, key = target
        assert screens is not None and pc.address
        try:
            if request.method == "PUT":
                body = await _body(request)
                if body is None or not isinstance(body.get("locked"), bool):
                    return error("bad request", 400)
                locked = await screens.set_locked(pc.address, key, body["locked"])
                await run_in_threadpool(changed, session, "Screen locked" if body["locked"] else "Screen unlocked",
                                        pc.name)
                return JSONResponse({"locked": locked})
            return JSONResponse({"locked": await screens.locked(pc.address, key)})
        except ScreenError as e:
            return error(str(e), e.status)

    async def pc_apps(request: Request, session: WebSession) -> Response:
        name = request.path_params["pc"].upper()
        if await run_in_threadpool(may_see, session, name) is None:
            return error(f"bilinmeyen bilgisayar: {name}", 404)
        try:
            found = await run_in_threadpool(catalog.matches, db, settings, name)
        except winget.WingetError as e:
            return error(f"winget listesine ulaşılamıyor: {e}", 503)
        return JSONResponse({"apps": [{
            "key": m.entry.key, "name": m.entry.name, "version": m.entry.version, "publisher": m.entry.publisher,
            "packages": [{"id": p.id, "name": p.name, "latest": p.latest_version, "inCatalog": p.id in m.in_catalog}
                         for p in m.packages]} for m in found]})

    async def pc_events(request: Request, session: WebSession) -> Response:
        name = request.path_params["pc"].upper()
        if not _PC.match(name):
            return error("bad PC name", 400)
        events = await run_in_threadpool(db.events, name, 100)
        return JSONResponse({"events": [{"id": e.id, "at": e.at, "kind": e.kind, "data": e.data} for e in events]})

    # --- Commands and SSH (ADR 0032) -------------------------------------------------------

    async def remote_pc(request: Request, session: WebSession) -> Response:
        """GET: what was asked of this PC and what came of it. POST: a command."""
        pc = await run_in_threadpool(db.pc, request.path_params["pc"].upper())
        if pc is None or not settings.remote:
            return error("bilinmeyen bilgisayar" if settings.remote else "uzaktan komut kapalı", 404)
        if request.method == "GET":
            asked = await run_in_threadpool(db.remote, pc.name)
            return JSONResponse({"ssh": remote.ssh_state(pc, asked, now()), "sshReady": bool(settings.openssh), "commands": [
                {"id": c.id, "by": c.by, "script": c.script, "at": c.created_at, "finishedAt": c.finished_at,
                 "state": remote.state(c, now()), "exitCode": c.exit_code, "output": c.output or "",
                 "truncated": c.truncated, "error": c.error} for c in asked if c.kind == "run"]})
        body = await _body(request) or {}
        try:
            script = remote.script(body.get("script"))
            seconds = remote.number(body.get("seconds", 60), remote.SECONDS, "süre (saniye)")
            remote.check(settings, pc, now())
        except remote.Refused as e:
            return error(str(e), 400)
        return await ask(session, pc, "run", script, seconds, "command sent", f"{pc.name}: {' '.join(script.split())[:200]}")

    async def remote_ssh(request: Request, session: WebSession) -> Response:
        pc = await run_in_threadpool(db.pc, request.path_params["pc"].upper())
        if pc is None or not settings.remote or not settings.openssh:
            return error("SSH kurulmamış" if pc else "bilinmeyen bilgisayar", 404)
        if request.method == "DELETE":   # also for a PC that's away: it closes by itself on time anyway
            return await ask(session, pc, "ssh-close", "", 0, "SSH closed", pc.name)
        body = await _body(request) or {}
        try:
            key = remote.public_key(body.get("publicKey"))
            minutes = remote.number(body.get("minutes", 60), remote.MINUTES, "süre (dakika)")
            remote.check(settings, pc, now())
        except remote.Refused as e:
            return error(str(e), 400)
        return await ask(session, pc, "ssh-open", key, minutes * 60, "SSH opened", f"{pc.name}, {minutes} dk")

    async def ask(session: WebSession, pc: Pc, kind: str, script: str, seconds: int, action: str, detail: str) -> Response:
        t = now()
        await run_in_threadpool(changed, session, action, detail)   # first: nothing runs that isn't recorded
        command = await run_in_threadpool(db.add_remote, pc.name, session.account, kind, script, seconds, t, t + remote.PICK_UP)
        return JSONResponse({"id": command}, 201)

    async def list_rooms(request: Request, session: WebSession) -> Response:
        def collect() -> list[dict[str, Any]]:
            teachers = db.room_teachers()
            mine = None if session.role == ADMIN else set(db.teacher_rooms(session.account))
            return [{"name": room.name, "pcs": count, "teachers": teachers.get(room.name, [])}
                    for room, count in db.rooms() if mine is None or room.name in mine]
        return JSONResponse({"rooms": await run_in_threadpool(collect)})

    async def add_room(request: Request, session: WebSession) -> Response:
        """A room with an offline secret and a Veyon key pair of its own, as `mlab-pcs rooms add`."""
        body = await _body(request)
        name = body.get("name") if body else None
        if not isinstance(name, str) or not valid_room(name) or name == "none":   # "none": the CLI's word for no room
            return error("derslik adı küçük harf (a-z), rakam ve '-' içerebilir, en çok 32 karakter", 400)

        def add() -> bool:
            if db.room(name) is not None:   # before making a key, which takes a moment
                return False
            if not db.add_room(name, codes.new_secret(), now(), veyonkeys.new_private_key()):
                return False
            changed(session, "room added", name)
            return True
        if not await run_in_threadpool(add):
            return error(f"{name} zaten var", 409)
        return JSONResponse({"name": name, "pcs": 0, "teachers": []}, 201)

    async def remove_room(request: Request, session: WebSession) -> Response:
        """Its PCs stay, in no room, so their offline unlock turns off."""
        name = request.path_params["room"]

        def remove() -> bool:
            if not valid_room(name) or not db.remove_room(name):
                return False
            changed(session, "room removed", name)
            return True
        if not await run_in_threadpool(remove):
            return error(f"böyle bir derslik yok: {name}", 404)
        return JSONResponse({"ok": True})

    # --- Windows administrators of PCs (ADR 0034) ---------------------------------------------

    async def list_pc_admins(request: Request, session: WebSession) -> Response:
        found = await run_in_threadpool(db.pc_admins)
        return JSONResponse({"admins": [{"account": account, **where} for account, where in found.items()]})

    async def set_pc_admin(request: Request, session: WebSession) -> Response:
        """Where someone is a Windows administrator, replacing what they had. Only staff can be given it, but whoever
        has it can always lose it."""
        account, body = request.path_params["account"], await _body(request)
        everywhere, rooms, pcs = ((body or {}).get(k) for k in ("all", "rooms", "pcs"))
        if not _ACCOUNT.match(account) or not isinstance(everywhere, bool) or \
                not all(isinstance(names, list) and len(names) <= 1000 and all(isinstance(n, str) for n in names)
                        for names in (rooms, pcs)):
            return error("bad request", 400)
        rooms, pcs = sorted(set(rooms)), sorted({name.upper() for name in pcs})
        known_rooms, known_pcs = await run_in_threadpool(
            lambda: ({r.name for r, _ in db.rooms()}, {pc.name for pc in db.pcs()}))
        if unknown := [n for n in rooms if n not in known_rooms] + [n for n in pcs if n not in known_pcs]:
            return error(f"bilinmeyen derslik veya bilgisayar: {', '.join(unknown[:5])}", 404)
        if everywhere or rooms or pcs:
            assert directory is not None
            try:
                staff = await run_in_threadpool(directory.staff)
            except DirectoryError as e:
                return error(str(e), 503)
            if account.casefold() not in {p.account.casefold() for p in staff}:
                return error("yalnızca öğretmen ve yöneticiler bilgisayar yöneticisi olabilir", 409)
        where = ", ".join(["tüm bilgisayarlar"] if everywhere else [*rooms, *pcs]) or "hiçbiri"

        def store() -> None:
            # Everywhere covers the rest, which would only come as a surprise when it's taken back.
            db.set_pc_admin(account, everywhere, [] if everywhere else rooms, [] if everywhere else pcs, now())
            changed(session, "PC admin set", f"{account}: {where}")
        await run_in_threadpool(store)
        return JSONResponse({"ok": True})

    # --- Wallpapers (ADR 0035) ----------------------------------------------------------------

    async def list_wallpapers(request: Request, session: WebSession) -> Response:
        def read() -> dict[str, Any]:
            return {"pictures": [wallpaper_json(w) for w in db.wallpapers()],
                    "uses": [{"scope": scope, "target": target, "picture": picture}
                             for scope, target, picture in db.wallpaper_uses()]}
        return JSONResponse(await run_in_threadpool(read))

    def wallpaper_json(w: Wallpaper) -> dict[str, Any]:
        return {"id": w.id, "name": w.name, "size": w.size, "by": w.by, "addedAt": w.added_at}

    async def add_wallpaper(request: Request, session: WebSession) -> Response:
        """The picture is the body, its name ?name=."""
        name = files.clean_name(request.query_params.get("name"))
        name = name.rsplit(".", 1)[0].strip()[:wallpapers.MAX_NAME].strip() if name else ""
        if not name:
            return error("resmin adı gerekli", 400)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > wallpapers.MAX_BYTES:
                return error("resim çok büyük", 413)
        try:
            added = await run_in_threadpool(pictures.add, name, bytes(data), session.account, now())
        except wallpapers.Full:
            return error(f"en çok {wallpapers.MAX_PICTURES} resim olabilir; önce birini silin", 409)
        except OSError as e:
            log.error("Storing a wallpaper: %s", e)
            return error("resim sunucuya yazılamadı", 507)
        if added is None:
            return error("bu resim kullanılamıyor", 400)
        picture, new = added
        if new:
            await run_in_threadpool(changed, session, "wallpaper added", picture.name)
        return JSONResponse(wallpaper_json(picture), 201 if new else 200)

    async def read_wallpaper(request: Request, session: WebSession) -> Response:
        picture = await run_in_threadpool(db.wallpaper, request.path_params["id"])
        if picture is None or not pictures.path(picture.id).is_file():
            return error("böyle bir resim yok", 404)
        return FileResponse(pictures.path(picture.id), media_type="image/jpeg", headers={
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=86400, immutable"})   # the address holds the picture's hash

    async def remove_wallpaper(request: Request, session: WebSession) -> Response:
        picture = await run_in_threadpool(pictures.remove, request.path_params["id"])
        if picture is None:
            return error("böyle bir resim yok", 404)
        await run_in_threadpool(changed, session, "wallpaper removed", picture.name)
        return JSONResponse({"ok": True})

    async def use_wallpaper(request: Request, session: WebSession) -> Response:
        """Gives a picture to a PC, a room, a role or all PCs; null takes it back."""
        body = await _body(request) or {}
        scope, target, chosen = (body.get(k) for k in ("scope", "target", "picture"))
        if scope not in wallpapers.SCOPES or not isinstance(target, str) or not (chosen is None or isinstance(chosen, str)):
            return error("bad request", 400)

        def store() -> Response:
            where = {wallpapers.ALL: "tüm bilgisayarlar", wallpapers.ROLE: f"her {ROLE_NAMES.get(target)}"}.get(scope, target)
            known = {wallpapers.ALL: lambda: target == "", wallpapers.ROLE: lambda: target in ROLE_NAMES,
                     wallpapers.ROOM: lambda: db.room(target) is not None, wallpapers.PC: lambda: db.pc(target) is not None}
            if not known[scope]():
                return error("böyle bir derslik veya bilgisayar yok", 404)
            picture = db.wallpaper(chosen) if chosen else None
            if chosen is not None and picture is None:
                return error("böyle bir resim yok", 404)
            db.use_wallpaper(scope, target, picture.id if picture else None)
            changed(session, "wallpaper set", f"{where}: {picture.name if picture else 'yok'}")
            return JSONResponse({"ok": True})
        return await run_in_threadpool(store)

    async def set_teachers(request: Request, session: WebSession) -> Response:
        room = request.path_params["room"]
        body = await _body(request)
        accounts = body.get("teachers") if body else None
        if not isinstance(accounts, list) or len(accounts) > 200 or \
                not all(isinstance(a, str) and _ACCOUNT.match(a) for a in accounts):
            return error("teachers must be a list of account names", 400)
        if not valid_room(room) or await run_in_threadpool(db.room, room) is None:
            return error(f"böyle bir derslik yok: {room}", 404)
        accounts = sorted({a.casefold(): a for a in accounts}.values(), key=str.casefold)
        await run_in_threadpool(db.set_room_teachers, room, accounts)
        await run_in_threadpool(changed, session, "room's teachers set", f"{room}: {', '.join(accounts) or 'yok'}")
        return JSONResponse({"name": room, "teachers": accounts})

    # --- Offline unlock (ADR 0005) ----------------------------------------------------------

    def offline_room(session: WebSession, name: str) -> Room | None:
        """The room, if this user may have its offline codes or run its actions: admins any room,
        teachers their own."""
        if not valid_room(name):
            return None
        if session.role != ADMIN and name not in db.teacher_rooms(session.account):
            return None
        return db.room(name)

    async def room_code(request: Request, session: WebSession) -> Response:
        """The room's offline code now, and the seconds until it changes. Each look is recorded,
        without the code."""
        name = request.path_params["room"]

        def collect() -> dict[str, Any] | None:
            room = offline_room(session, name)
            if room is None:
                return None
            o = settings.offline
            code, left = codes.current(room.secret, o.step, o.digits, o.prefix, at=now().timestamp())
            changed(session, "offline code shown", room.name)
            return {"room": room.name, "code": code, "prefix": o.prefix, "secondsLeft": left, "step": o.step,
                    "account": o.account}
        result = await run_in_threadpool(collect)
        return JSONResponse(result) if result else error(f"böyle bir derslik yok: {name}", 404)

    async def room_enroll(request: Request, session: WebSession) -> Response:
        """The QR code (and its otpauth:// URI) that puts the room's codes in an authenticator app.
        It holds the room's secret, so each look is recorded."""
        import segno

        name = request.path_params["room"]

        def collect() -> dict[str, Any] | None:
            room = offline_room(session, name)
            if room is None:
                return None
            o = settings.offline
            uri = codes.provisioning_uri(room.secret, room.name, settings.issuer, o.step, o.digits, o.prefix)
            # A white background, so it scans in the dark theme too; no size, so the page sizes it.
            svg = segno.make(uri, error="m").svg_data_uri(omitsize=True, border=2, light="#fff")
            changed(session, "offline QR shown", room.name)
            return {"room": room.name, "uri": uri, "svg": svg, "step": o.step}
        result = await run_in_threadpool(collect)
        return JSONResponse(result) if result else error(f"böyle bir derslik yok: {name}", 404)

    # --- Room actions (ADR 0016) --------------------------------------------------------------

    async def room_action(request: Request, session: WebSession) -> Response:
        """Runs an action on a room's PCs, or the ones named, and answers with each PC's outcome
        once all have one (within actions.ACTION_SECONDS)."""
        if screens is None or room_actions is None:
            return error("ekranlar kurulmamış", 404)
        name = request.path_params["room"]
        body = await _body(request)
        kind = actions.KINDS.get(body.get("action")) if body and isinstance(body.get("action"), str) else None
        if body is None or kind is None:
            return error("bilinmeyen işlem", 400)
        names = body.get("pcs") or []
        if not isinstance(names, list) or len(names) > 500 or \
                not all(isinstance(n, str) and _PC.match(n) for n in names):
            return error("pcs is a list of PC names", 400)

        arguments: dict[str, Any] | None = None
        extra = ""   # what the record names besides the room: a site's host, a program's name
        text = None
        if kind.name == "message":
            if (text := actions.message_text(body.get("text"))) is None:
                return error(f"mesaj 1-{actions.MAX_MESSAGE} karakter olmalı", 400)
            # The window's title is the sender's name.
            arguments = {"text": actions.message_html(text), "title": session.name[:256], "icon": 1}
        elif kind.name == "website":
            if (site := actions.website(body.get("url"))) is None:
                return error("geçerli bir http veya https adresi girin", 400)
            arguments, extra = {"websiteUrls": [site[0]]}, site[1]
        elif kind.name == "program":
            program_id = body.get("program")
            program = await run_in_threadpool(db.program, program_id) \
                if isinstance(program_id, int) and not isinstance(program_id, bool) else None
            if program is None:
                return error("bu program listede yok", 404)
            arguments, extra = {"applications": [program.command]}, program.name

        def collect() -> tuple[Room, list[tuple[Pc, VeyonKey]], dict[str, str]] | Response:
            room = offline_room(session, name)
            if room is None:
                return error(f"böyle bir derslik yok: {name}", 404)
            pcs = [pc for pc in db.pcs() if pc.room == room.name]
            wanted = {n.upper() for n in names}
            if unknown := wanted - {pc.name for pc in pcs}:
                return error(f"bu derslikte değil: {', '.join(sorted(unknown))}", 404)
            # Teacher PCs, PCs that are off or have no key, and (mostly) empty ones are skipped here.
            return room, *actions.plan(settings, room, [pc for pc in pcs if pc.name in wanted] if wanted else pcs,
                                       kind, now())
        found = await run_in_threadpool(collect)
        if isinstance(found, Response):
            return found
        room, targets, skipped = found
        try:
            ran = await room_actions.run(room.name, targets, kind, arguments)
        except actions.Busy:
            return error("Bu derslikte bir işlem sürüyor.", 409)
        outcomes = {**{pc: actions.Outcome(r) for pc, r in skipped.items()}, **ran}

        which = ", ".join(sorted({n.upper() for n in names})) if names else "tümü"
        detail = " · ".join(filter(None, (room.name, which, extra, actions.summary(kind, outcomes))))
        if text is not None:
            await run_in_threadpool(db.log_message, now(), session.account, room.name, text, kind.record, detail)
        else:
            await run_in_threadpool(changed, session, kind.record, detail)
        failures = "; ".join(f"{pc}: {o.error}" for pc, o in sorted(outcomes.items()) if o.result in actions.FAILURES)
        # Never the message's text or the site's full address: the host, as in the record.
        log.info("Room action by %s in %s (%s): %s%s: %s%s", session.account, room.name, which, kind.name,
                 f" {extra}" if extra else "", ", ".join(f"{n} {r}" for r, n in actions.counts(outcomes).items()),
                 f"; {failures}" if failures else "")
        return JSONResponse({
            "action": kind.name,
            "results": [{"pc": pc, "result": o.result, **({"error": o.error} if o.error else {})}
                        for pc, o in sorted(outcomes.items())],
            "counts": actions.counts(outcomes)})

    def message_json(m: Message) -> dict[str, Any]:
        return {"id": m.id, "at": m.at, "by": m.by, "room": m.room, "text": m.text}

    async def my_messages(request: Request, session: WebSession) -> Response:
        """The messages this user sent in the last MESSAGE_DAYS, newest first: their own only."""
        found = await run_in_threadpool(db.messages, session.account, now() - timedelta(days=MESSAGE_DAYS))
        return JSONResponse({"messages": [message_json(m) for m in found]})

    async def read_message(request: Request, session: WebSession) -> Response:
        """A message's text, from its entry in Değişiklikler: admins any, teachers their own."""
        found = await run_in_threadpool(db.message, request.path_params["id"], now() - timedelta(days=MESSAGE_DAYS))
        if found is None or (session.role != ADMIN and found.by.casefold() != session.account.casefold()):
            return error("mesaj yok (7 günden eski mesajlar silinir)", 404)
        return JSONResponse(message_json(found))

    async def list_programs(request: Request, session: WebSession) -> Response:
        programs = await run_in_threadpool(db.programs)
        return JSONResponse({"programs": [{"id": p.id, "name": p.name, "command": p.command, "addedAt": p.added_at}
                                          for p in programs]})

    async def found_programs(request: Request, session: WebSession) -> Response:
        found = await run_in_threadpool(db.found_programs)
        return JSONResponse({"programs": [{"name": name, "command": command, "pcs": pcs} for name, command, pcs in found]})

    async def add_program(request: Request, session: WebSession) -> Response:
        body = await _body(request) or {}
        fields = actions.program_fields(body.get("name"), body.get("command"))
        if fields is None:
            return error(f"ad 1-{actions.MAX_PROGRAM_NAME}, komut satırı 1-{actions.MAX_COMMAND} karakter olmalı; "
                         "tırnakla başlayan komutun tırnağı kapanmalı", 400)
        program = await run_in_threadpool(db.add_program, *fields, now())
        if program is None:
            return error("bu adla bir program var", 409)
        await run_in_threadpool(changed, session, "program added", f"{program.name}: {program.command}")
        return JSONResponse({"id": program.id, "name": program.name, "command": program.command,
                             "addedAt": program.added_at}, 201)

    async def remove_program(request: Request, session: WebSession) -> Response:
        program = await run_in_threadpool(db.remove_program, request.path_params["id"])
        if program is None:
            return error("bu program listede yok", 404)
        await run_in_threadpool(changed, session, "program removed", program.name)
        return JSONResponse({"removed": program.id})

    async def list_staff(request: Request, session: WebSession) -> Response:
        if directory is None:
            return JSONResponse({"staff": []})
        try:
            people = await run_in_threadpool(directory.staff)
        except DirectoryError as e:
            return error(str(e), 503)
        return JSONResponse({"staff": [{"account": p.account, "name": p.name, "role": p.role} for p in people]})

    # --- Apps --------------------------------------------------------------------------------

    async def list_apps(request: Request, session: WebSession) -> Response:
        entries = await run_in_threadpool(catalog.entries, db, settings, now())
        admin = session.role == ADMIN
        return JSONResponse({
            "apps": [{"id": e.app.id, "name": e.app.name, "version": e.app.version, "type": e.app.type,
                      "addedAt": e.app.added_at, "sourceUrl": e.app.source_url, "onPcs": e.on_pcs, "ofPcs": e.of_pcs,
                      "installing": len(e.installing), "failed": len(e.failed),
                      # Which PCs failed, and why, is for admins: teachers see the counts.
                      "failures": [{"pc": pc, "error": err} for pc, err in e.failed] if admin else []}
                     for e in entries],
            "jobs": [j.json() for j in jobs.all()] if session.role == ADMIN else []})

    async def search_apps(request: Request, session: WebSession) -> Response:
        text = request.query_params.get("q", "").strip()
        if not 2 <= len(text) <= 100:
            return error("2-100 karakter arayın", 400)
        try:
            found = await run_in_threadpool(catalog.search, settings, text, 30)
            have = {a.id.lower() for a in await run_in_threadpool(db.apps)}
        except winget.WingetError as e:
            return error(f"winget listesine ulaşılamıyor: {e}", 503)
        return JSONResponse({"packages": [{"id": p.id, "name": p.name, "latest": p.latest_version,
                                           "inCatalog": p.id.lower() in have} for p in found]})

    async def add_app(request: Request, session: WebSession) -> Response:
        body = await _body(request) or {}
        target, from_pc, version = body.get("id") or body.get("key"), body.get("pc"), body.get("version")
        if not isinstance(target, str) or not target or len(target) > 300 \
                or not (from_pc is None or (isinstance(from_pc, str) and _PC.match(from_pc))) \
                or not (version is None or (isinstance(version, str) and 0 < len(version) <= 64)):
            return error("give a winget id, or a PC and the key of one of its apps", 400)
        pc = from_pc.upper() if from_pc else None
        if pc and await run_in_threadpool(db.pc, pc) is None:
            return error(f"bilinmeyen bilgisayar: {pc}", 404)

        def work(job: Job) -> str:
            chosen = catalog.pick(db, settings, target, pc, version)
            job.label = f"{chosen.package.name} {chosen.version} ekleniyor"
            app = catalog.add(db, settings, chosen, job.lines.append)
            changed(session, "app added", f"{app.id} {app.version}")
            return f"{app.name} {app.version} eklendi."

        job = jobs.start(f"{target} ekleniyor" + (f" ({pc})" if pc else ""), session.account, work)
        return JSONResponse(job.json(), 202)

    async def remove_app(request: Request, session: WebSession) -> Response:
        app_id = request.path_params["app"]
        app = await run_in_threadpool(catalog.remove, db, settings, app_id)
        if app is None:
            return error(f"{app_id} katalogda yok", 404)
        await run_in_threadpool(changed, session, "app removed", app.id)
        return JSONResponse({"removed": app.id})

    async def refresh_index(request: Request, session: WebSession) -> Response:
        def work(job: Job) -> str:
            winget.refresh_index(settings.apps_dir)
            return "winget listesi güncel."
        return JSONResponse(jobs.start("winget listesi yenileniyor", session.account, work).json(), 202)

    async def list_jobs(request: Request, session: WebSession) -> Response:
        return JSONResponse({"jobs": [j.json() for j in jobs.all()]})

    # --- Activity log ------------------------------------------------------------------------

    async def read_activity(request: Request, session: WebSession) -> Response:
        q = request.query_params
        try:
            since, until = _time(q.get("since")), _time(q.get("until"))
            limit = min(int(q.get("limit", "500")), MAX_ACTIVITY)
        except ValueError:
            return error("since and until are ISO times; limit is a number", 400)
        parts = q.getlist("kind")
        if any(part not in ACTIVITY_KINDS for part in parts) or limit < 1:
            return error("kind is sessions, apps or web", 400)
        user, pc = (q.get("user") or "").strip() or None, (q.get("pc") or "").strip().upper() or None
        if (user and not _ACCOUNT.match(user.split("\\")[-1])) or (pc and not _PC.match(pc)):
            return error("bad user or PC", 400)

        def collect() -> dict[str, Any]:
            t = now()
            scope, start = None, since
            if midnight := activity_since(session):   # teachers: their rooms, today
                scope = [p.name for p in visible_pcs(session)]
                start = max(since, midnight) if since else midnight
            entries = db.activity(user, pc, start, until, activity_kinds(parts) if parts else None, limit, scope)
            query = " ".join(f"{k}={v}" for k, v in (("user", user), ("pc", pc), ("since", start and iso(start)),
                                                     ("until", until and iso(until)), ("kind", ",".join(parts)),
                                                     ("limit", limit)) if v)
            db.log_activity_lookup(t, f"{session.account} (dashboard)", query, len(entries))
            return {"entries": [{"id": a.id, "pc": a.pc, "user": a.account, "at": a.at, "kind": a.kind, "name": a.name,
                                 "detail": a.detail} for a in entries],
                    "limited": scope is not None, "since": start and iso(start), **activity_state()}
        return JSONResponse(await run_in_threadpool(collect))

    # --- Flags on students (ADR 0027) --------------------------------------------------------

    def activity_since(session: WebSession) -> datetime | None:
        """How far back the activity log goes for them: teachers see today's, in the server's time zone."""
        if session.role == ADMIN:
            return None
        return now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    async def list_flags(request: Request, session: WebSession) -> Response:
        students: dict[str, dict[str, Any]] = {}   # whoever was flagged last comes first
        for f in await run_in_threadpool(db.flags):
            entry = {"id": f.id, "at": f.at, "by": f.by, "note": f.note, "activity": f.activity,
                     "seen": {"at": f.seen_at, "pc": f.pc, "kind": f.kind, "name": f.name, "detail": f.detail}
                     if f.kind else None}
            students.setdefault(f.account.lower(), {"account": f.account, "entries": []})["entries"].append(entry)
        return JSONResponse({"students": list(students.values())}, headers={"Cache-Control": "no-store"})

    async def add_flag(request: Request, session: WebSession) -> Response:
        account, body = request.path_params["account"], await _body(request)
        note, activity = (body.get("note", ""), body.get("activity")) if body else (None, None)
        if not _ACCOUNT.match(account) or not isinstance(note, str) or not (activity is None or isinstance(activity, str)):
            return error("send a note, an activity entry's ID, or both", 400)
        note = " ".join(note.split())
        if len(note) > MAX_FLAG_NOTE or not note.isprintable():
            return error(f"not en çok {MAX_FLAG_NOTE} karakter olabilir", 400)
        if not note and activity is None:
            return error("bir not yazın", 400)

        def add() -> Response:
            person = directory.lookup(account)
            if person is None or person.allowed:   # not staff, nor the shared offline account
                return error("böyle bir öğrenci yok", 404)
            seen = None
            if activity is not None:
                # Copied from the log, not from the request, and only what this person can see there.
                seen, start = db.activity_entry(activity), activity_since(session)
                if seen is None or seen.account.split("\\")[-1].lower() != account.lower() \
                        or (start and (seen.at < iso(start) or may_see(session, seen.pc) is None)):
                    return error("bu etkinlik artık kayıtta yok", 404)
            refused = db.add_flag(person.account, now(), session.account, note, seen, MAX_FLAGS)
            if refused:
                return error("bu etkinlik zaten işaretli" if refused == "there" else
                             f"bir öğrencide en çok {MAX_FLAGS} kayıt olabilir", 409)
            changed(session, "student flagged", person.account)
            return JSONResponse({"ok": True}, 201)
        try:
            return await run_in_threadpool(add)
        except DirectoryError as e:
            return error(str(e), 503)

    async def clear_flags(request: Request, session: WebSession) -> Response:
        """One entry, or all of a student's; everyone's only for admins (its route)."""
        account, flag = request.path_params.get("account"), request.path_params.get("id")

        def clear() -> int:
            gone = db.clear_flags(account, flag)
            if gone:   # never what it said: cleared means gone
                changed(session, "flags cleared", f"{account or 'tümü'}: {gone}")
            return gone
        return JSONResponse({"cleared": await run_in_threadpool(clear)})

    async def activity_lookups(request: Request, session: WebSession) -> Response:
        lookups = await run_in_threadpool(db.activity_lookups, 500)
        return JSONResponse({"lookups": [{"at": x.at, "by": x.by, "query": x.query, "rows": x.rows}
                                         for x in reversed(lookups)]})

    async def switch_activity(request: Request, session: WebSession) -> Response:
        body = await _body(request)
        parts = body.get("on") if body else None
        if not isinstance(parts, list) or any(p not in ACTIVITY_KINDS for p in parts):
            return error("on is a list of: sessions, apps, web", 400)
        if blocked := [p for p in parts if p not in settings.activity_allowed]:
            return error(f"sunucu izin vermiyor: {', '.join(blocked)} (MLAB_PCS_ACTIVITY_ALLOWED)", 403)
        wanted = tuple(p for p in ACTIVITY_KINDS if p in parts)

        def apply() -> dict[str, Any]:
            t = now()
            before = settings.activity_on(db.activity_parts())
            db.set_activity_parts(wanted)
            if wanted != before:
                changed(session, "activity log switched", activity_text(wanted))
            # Off means gone: what a part that's now off recorded goes at once.
            removed = db.prune_activity(t - timedelta(days=settings.activity_days), activity_kinds(wanted), t)
            return {**activity_state(), "deleted": removed}
        return JSONResponse(await run_in_threadpool(apply))

    def agent_state() -> dict[str, Any]:
        """The agent the server has, who gets it, and how far it is (ADR 0017)."""
        build, rollout = agentconfig.agent_build(settings), db.agent_rollout()
        return {"version": build["version"] if build else None, "testPcs": list(rollout.test_pcs),
                "released": bool(build) and build["sha256"] == rollout.released}

    async def agent_update(request: Request, session: WebSession) -> Response:
        return JSONResponse(await run_in_threadpool(agent_state))

    async def set_agent_update(request: Request, session: WebSession) -> Response:
        """testPcs: who gets a new agent first. release: the version everyone may have now, or null to
        hold it back; named, so that a version that came meanwhile isn't released unseen."""
        body = await _body(request)
        if not body or not {"testPcs", "release"} & body.keys():
            return error("testPcs or release is needed", 400)
        names = body.get("testPcs")
        if "testPcs" in body and (not isinstance(names, list) or len(names) > 100
                                  or not all(isinstance(n, str) and _PC.match(n) for n in names)):
            return error("testPcs is a list of at most 100 PC names", 400)

        def apply() -> Response:
            build = agentconfig.agent_build(settings)
            if "testPcs" in body:
                wanted = sorted({n.upper() for n in names})
                if unknown := set(wanted) - {pc.name for pc in db.pcs()}:
                    return error(f"böyle bir bilgisayar yok: {', '.join(sorted(unknown))}", 404)
            if (release := body.get("release")) is not None and (build is None or release != build["version"]):
                return error("sunucudaki ajan sürümü değişmiş, sayfayı yenileyin", 409)
            before = db.agent_rollout()
            if "testPcs" in body and tuple(wanted) != before.test_pcs:
                db.set_agent_test_pcs(wanted)
                changed(session, "agent test PCs", ", ".join(wanted) or "yok")
            if "release" in body:
                released = build["sha256"] if release is not None and build else None
                if released != before.released:
                    db.set_agent_released(released)
                    changed(session, "agent released" if released else "agent held back", build["version"] if build else "")
            return JSONResponse(agent_state())
        return await run_in_threadpool(apply)

    async def list_updates(request: Request, session: WebSession) -> Response:
        return JSONResponse(await run_in_threadpool(lambda: winupdates.overview(settings, db, db.pcs(), now())))

    async def set_update_mode(request: Request, session: WebSession) -> Response:
        """auto: three weeks after the server first heard of an update; approve: only when an admin says so."""
        mode = (await _body(request) or {}).get("mode")
        if mode not in winupdates.MODES:
            return error("mode is auto or approve", 400)

        def apply() -> None:
            if mode != db.update_mode():
                db.set_update_mode(mode)
                changed(session, "update mode", UPDATE_MODES[mode])
        await run_in_threadpool(apply)
        return await list_updates(request, session)

    async def decide_update(request: Request, session: WebSession) -> Response:
        body = await _body(request)
        if not body or "state" not in body or body["state"] not in (winupdates.RELEASED, winupdates.HELD, None):
            return error("state is released, held or null", 400)

        def apply() -> bool:
            u = db.decide_update(request.path_params["id"], body["state"], now())
            if u is not None:
                action = {winupdates.RELEASED: "update released", winupdates.HELD: "update held"}.get(body["state"], "update undecided")
                changed(session, action, u.kb or u.title)
            return u is not None
        if not await run_in_threadpool(apply):
            return error("böyle bir güncelleme yok", 404)
        return await list_updates(request, session)

    async def list_changes(request: Request, session: WebSession) -> Response:
        changes = await run_in_threadpool(db.changes, 500, now() - timedelta(days=MESSAGE_DAYS))
        # message: a room message's text can be read (/messages/<id>) while it's kept.
        return JSONResponse({"changes": [{"at": c.at, "by": c.by, "action": c.action, "detail": c.detail,
                                          "message": c.message} for c in changes]})

    # --- Shared files (ADR 0025) -----------------------------------------------------------

    def file_json(f: SharedFile) -> dict[str, Any]:
        assert shelf is not None
        # A public file's link needs no sign-in. The others' opens the dashboard, which asks for one.
        at = f"/f/{f.id}/{quote(f.name)}" if f.access == files.PUBLIC else f"/files/?f={f.id}"
        outside = settings.files_url if f.access == files.PUBLIC else settings.public_url
        return {"id": f.id, "name": f.name, "size": f.size, "access": f.access, "by": f.by, "addedAt": f.added_at,
                "expiresAt": f.expires_at, "complete": f.complete, "received": shelf.received(f), "downloads": f.downloads,
                "link": outside + at if outside else None, "schoolLink": settings.dashboard_url + at if settings.dashboard_url else None}

    def may_download(session: WebSession, f: SharedFile) -> bool:
        return f.access != files.ADMINS or session.role == ADMIN

    def file_terms(body: dict[str, Any] | None, t: datetime) -> tuple[str, datetime | None] | None:
        """Who may have a file and until when, from a request; None if it doesn't say."""
        if not body or "days" not in body or body.get("access") not in files.ACCESS:
            return None
        days = body["days"]
        if isinstance(days, bool) or days not in files.DAYS:
            return None
        return body["access"], t + timedelta(days=days) if days else None

    async def list_files(request: Request, session: WebSession) -> Response:
        if shelf is None:
            return error("dosya paylaşımı kurulmamış", 404)

        def read() -> dict[str, Any]:
            admin, t = session.role == ADMIN, iso(now())
            shown = [f for f in db.shared_files() if admin or (f.complete and may_download(session, f))]
            return {"files": [file_json(f) for f in shown if not f.expires_at or f.expires_at > t],
                    "used": shelf.used(), "limit": shelf.limit, "piece": files.PIECE}
        return JSONResponse(await run_in_threadpool(read))

    async def add_file(request: Request, session: WebSession) -> Response:
        if shelf is None:
            return error("dosya paylaşımı kurulmamış", 404)
        body, t = await _body(request), now()
        terms = file_terms(body, t)
        name, size = files.clean_name((body or {}).get("name")), (body or {}).get("size")
        if terms is None or name is None or not isinstance(size, int) or isinstance(size, bool) or size < 0:
            return error("dosya adı, boyutu, kimlere açık olduğu ve süresi gerekli", 400)
        if size == 0:
            return error("dosya boş", 400)
        try:
            f = await run_in_threadpool(shelf.begin, name, size, terms[0], session.account, t, terms[1])
        except files.Full:
            return error("dosyalar için yer kalmadı; önce eskileri silin", 507)
        return JSONResponse(file_json(f), 201)

    async def add_piece(request: Request, session: WebSession) -> Response:
        """The next piece of an upload, as the request's body. received: where the upload is."""
        if shelf is None:
            return error("dosya paylaşımı kurulmamış", 404)
        offset = request.query_params.get("offset", "")
        if not (offset.isascii() and offset.isdigit() and len(offset) <= 15):
            return error("offset is needed", 400)
        piece = bytearray()
        async for chunk in request.stream():
            piece += chunk
            if len(piece) > files.PIECE:
                return error("parça çok büyük", 413)
        if not piece:
            return error("parça boş", 400)
        try:
            f = await run_in_threadpool(shelf.add, request.path_params["id"], int(offset), bytes(piece))
        except files.WrongPlace as e:
            return error("yükleme başka bir yerde", 409, received=e.received)
        except OSError as e:
            log.error("Upload %s: %s", request.path_params["id"], e)
            return error("dosya sunucuya yazılamadı", 507)
        if f is None:
            return error("yükleme artık yok", 404)
        if f.complete:
            await run_in_threadpool(changed, session, "file added", f"{f.name}: {files_text(f.access)}")
        return JSONResponse(await run_in_threadpool(file_json, f))

    async def change_file(request: Request, session: WebSession) -> Response:
        t = now()
        if (terms := file_terms(await _body(request), t)) is None:
            return error("kimlere açık olduğu ve süresi gerekli", 400)

        def apply() -> Response:
            f = shelf.find(request.path_params["id"], t) if shelf is not None else None
            if f is None:
                return error("böyle bir dosya yok", 404)
            db.change_shared_file(f.id, *terms)
            changed(session, "file changed", f"{f.name}: {files_text(terms[0])}")
            f = db.shared_file(f.id)
            return JSONResponse(file_json(f)) if f else error("böyle bir dosya yok", 404)
        return await run_in_threadpool(apply)

    async def remove_file(request: Request, session: WebSession) -> Response:
        f = await run_in_threadpool(shelf.remove, request.path_params["id"]) if shelf is not None else None
        if f is None:
            return error("böyle bir dosya yok", 404)
        if f.complete:
            await run_in_threadpool(changed, session, "file removed", f.name)
        return JSONResponse({"ok": True})

    async def send_file(request: Request, f: SharedFile) -> Response:
        assert shelf is not None
        # A download that goes on where it stopped, or fetches in parts, counts once.
        if request.method == "GET" and request.headers.get("range", "bytes=0-").startswith("bytes=0-"):
            await run_in_threadpool(db.count_download, f.id)
        return FileResponse(shelf.path(f), media_type="application/octet-stream", filename=f.name, headers=files.HEADERS)

    async def download(request: Request, session: WebSession) -> Response:
        f = await run_in_threadpool(shelf.find, request.path_params["id"], now()) if shelf is not None else None
        if f is None or not may_download(session, f):
            return error("böyle bir dosya yok", 404)
        return await send_file(request, f)

    async def public_download(request: Request) -> Response:
        """A public file, for whoever has its link. The others answer as if they weren't there."""
        f = await run_in_threadpool(shelf.find, request.path_params["id"], now()) if shelf is not None else None
        if f is None or f.access != files.PUBLIC:
            return Response("Dosya yok ya da süresi dolmuş.\n", 404, {**files.HEADERS}, "text/plain; charset=utf-8")
        return await send_file(request, f)

    proxy = Proxy(settings, registry_transport, Changes(settings, db, registry_transport))

    async def change_accounts(request: Request, session: WebSession) -> Response:
        response = await proxy(request, session)
        if response.status_code < 300 and directory is not None:
            # Whoever was disabled or got a new password is out at once, on every device (ADRs 0038, 0039).
            response.background = BackgroundTask(devices.sweep)
        return response

    p = "/api/manage"
    return [
        Route(f"{p}/login", login, methods=["GET"]),
        Route(f"{p}/logout", logout, methods=["POST"]),
        Route(f"{p}/oidc/start", oidc_start, methods=["GET"]),
        Route(f"{p}/oidc/callback", oidc_callback, methods=["GET"]),
        Route(handover.ARRIVE, arrive, methods=["GET"]),
        Route(handover.GIVE, hand_over, methods=["GET"]),
        Route(f"{p}/me", guard(whoami, lab=False, limited=True, student=True), methods=["GET"]),
        Route(f"{p}/connected/{{id}}", open_app, methods=["GET"]),
        Route(f"{p}/app", app_info, methods=["GET"]),
        Route(launcher.RETURN, return_home, methods=["GET"]),
        Route(f"{p}/start-page", guard(read_start_page, lab=False, student=True), methods=["GET"]),
        Route(f"{p}/start-page/pins", guard(set_pins, lab=False, write=True, student=True), methods=["PUT"]),
        Route(f"{p}/server", guard(server_state, admin=True), methods=["GET"]),
        Route(f"{p}/password", guard(own_password, write=True, lab=False, limited=True), methods=["POST"]),
        Route(f"{p}/account", guard(own_account, lab=False, limited=True), methods=["GET"]),
        Route(f"{p}/account/code", guard(give_code, write=True, lab=False), methods=["POST"]),
        Route(f"{p}/account/devices", guard(list_devices, lab=False), methods=["GET"]),
        Route(f"{p}/account/devices", guard(remove_devices, write=True, lab=False), methods=["DELETE"]),
        Route(f"{p}/account/devices/{{id}}", guard(remove_device, write=True, lab=False), methods=["DELETE"]),
        Route(f"{p}/account/passkeys", guard(begin_passkey, write=True, lab=False), methods=["POST"]),
        Route(f"{p}/account/passkeys/{{id:int}}", guard(remove_passkey, write=True, lab=False), methods=["DELETE"]),
        Route(f"{p}/account/second-factor", guard(begin_second_factor, write=True, lab=False, limited=True), methods=["POST"]),
        Route(f"{p}/account/second-factor", guard(confirm_second_factor, write=True, lab=False, limited=True), methods=["PUT"]),
        Route(f"{p}/account/second-factor", guard(remove_second_factor, write=True, lab=False), methods=["DELETE"]),
        Route(f"{p}/master/accounts", guard(master_accounts, master=True), methods=["GET"]),
        Route(f"{p}/master/accounts/{{account}}/second-factor", guard(take_off_second_factor, master=True, strong=True, write=True),
              methods=["DELETE"]),
        Route(f"{p}/master/accounts/{{account}}/sessions", guard(end_sessions, master=True, write=True), methods=["DELETE"]),
        Route(f"{p}/account/photo", guard(set_photo, write=True, lab=False), methods=["PUT"]),
        Route(f"{p}/account/photo", guard(remove_photo, write=True, lab=False), methods=["DELETE"]),
        Route(f"{p}/photos", guard(list_photos, lab=False), methods=["GET"]),
        Route(f"{p}/photos/{{account}}", guard(read_photo, lab=False), methods=["GET"]),
        # The only two the proxy in front of Authelia passes on (deploy/web/nginx.conf).
        Route("/api/signin/info", signin_info, methods=["GET"]),
        Route("/api/signin/keep", stay_signed_in, methods=["POST"]),
        Route("/api/signin/passkey", make_passkey, methods=["POST"]),
        Route("/api/signin/passkey", finish_passkey, methods=["PUT"]),
        Route("/api/signin/password", temporary_password, methods=["POST"]),
        Route(f"{p}/teacher-app", guard(teacher_app, lab=False), methods=["GET"]),
        Route(f"{p}/pcs", guard(list_pcs), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}", guard(update_pc, admin=True, write=True), methods=["PATCH"]),
        Route(f"{p}/pcs/{{pc}}/apps", guard(pc_apps), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/screen", guard(pc_screen), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/live", guard(pc_live), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/lock", guard(pc_lock), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/lock", guard(pc_lock, write=True), methods=["PUT"]),
        Route(f"{p}/pcs/{{pc}}/events", guard(pc_events, admin=True), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/remote", guard(remote_pc, admin=True, strong=True), methods=["GET"]),
        Route(f"{p}/pcs/{{pc}}/remote", guard(remote_pc, admin=True, strong=True, write=True), methods=["POST"]),
        Route(f"{p}/pcs/{{pc}}/ssh", guard(remote_ssh, admin=True, strong=True, write=True), methods=["POST", "DELETE"]),
        Route(f"{p}/rooms", guard(list_rooms), methods=["GET"]),
        Route(f"{p}/rooms", guard(add_room, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/rooms/{{room}}", guard(remove_room, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/rooms/{{room}}/teachers", guard(set_teachers, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/rooms/{{room}}/code", guard(room_code), methods=["GET"]),
        Route(f"{p}/rooms/{{room}}/enroll", guard(room_enroll), methods=["GET"]),
        Route(f"{p}/rooms/{{room}}/actions", guard(room_action, write=True), methods=["POST"]),
        Route(f"{p}/messages", guard(my_messages), methods=["GET"]),
        Route(f"{p}/messages/{{id:int}}", guard(read_message), methods=["GET"]),
        Route(f"{p}/updates", guard(list_updates, admin=True), methods=["GET"]),
        Route(f"{p}/updates", guard(set_update_mode, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/updates/{{id}}", guard(decide_update, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/agent-update", guard(agent_update, admin=True), methods=["GET"]),
        Route(f"{p}/agent-update", guard(set_agent_update, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/programs", guard(list_programs), methods=["GET"]),
        Route(f"{p}/programs/found", guard(found_programs, admin=True), methods=["GET"]),
        Route(f"{p}/programs", guard(add_program, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/programs/{{id:int}}", guard(remove_program, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/pc-admins", guard(list_pc_admins, admin=True), methods=["GET"]),
        # As much as a command as SYSTEM (ADR 0032), so it takes the same sign-in.
        Route(f"{p}/pc-admins/{{account}}", guard(set_pc_admin, admin=True, strong=True, write=True), methods=["PUT"]),
        Route(f"{p}/wallpapers", guard(list_wallpapers, admin=True), methods=["GET"]),
        Route(f"{p}/wallpapers", guard(add_wallpaper, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/wallpapers/use", guard(use_wallpaper, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/wallpapers/{{id}}", guard(read_wallpaper, admin=True), methods=["GET"]),
        Route(f"{p}/wallpapers/{{id}}", guard(remove_wallpaper, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/staff", guard(list_staff, admin=True), methods=["GET"]),
        Route(f"{p}/apps", guard(list_apps), methods=["GET"]),
        Route(f"{p}/apps", guard(add_app, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/apps/search", guard(search_apps), methods=["GET"]),
        Route(f"{p}/apps/refresh", guard(refresh_index, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/apps/{{app:path}}", guard(remove_app, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/files", guard(list_files, lab=False), methods=["GET"]),
        Route(f"{p}/files", guard(add_file, admin=True, write=True), methods=["POST"]),
        Route(f"{p}/files/{{id}}", guard(change_file, admin=True, write=True), methods=["PATCH"]),
        Route(f"{p}/files/{{id}}", guard(remove_file, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/files/{{id}}/data", guard(add_piece, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/files/{{id}}/download", guard(download, lab=False), methods=["GET"]),
        Route("/f/{id}/{name:path}", public_download, methods=["GET"]),
        Route(f"{p}/jobs", guard(list_jobs, admin=True), methods=["GET"]),
        Route(f"{p}/activity", guard(read_activity), methods=["GET"]),
        Route(f"{p}/flags", guard(list_flags), methods=["GET"]),
        Route(f"{p}/flags", guard(clear_flags, admin=True, write=True), methods=["DELETE"]),
        Route(f"{p}/flags/{{account}}", guard(add_flag, write=True), methods=["POST"]),
        Route(f"{p}/flags/{{account}}", guard(clear_flags, write=True), methods=["DELETE"]),
        Route(f"{p}/flags/{{account}}/{{id:int}}", guard(clear_flags, write=True), methods=["DELETE"]),
        Route(f"{p}/activity/lookups", guard(activity_lookups, admin=True), methods=["GET"]),
        Route(f"{p}/activity/switch", guard(switch_activity, admin=True, write=True), methods=["PUT"]),
        Route(f"{p}/changes", guard(list_changes, admin=True), methods=["GET"]),
        # Accounts (ADR 0010): the registry decides what each user may do there.
        Route("/api/accounts/{path:path}", guard(proxy, lab=False), methods=["GET"]),
        Route("/api/accounts/{path:path}", guard(change_accounts, lab=False, write=True), methods=["POST", "PATCH", "PUT", "DELETE"]),
    ], jobs


def new_name(name: str, taken: set[str]) -> str:
    """The name, or with the next number: Authelia wants them different."""
    return next(n for i in itertools.count(1) if (n := name if i == 1 else f"{name} {i}") not in taken)


def _is_code(code: object) -> bool:
    return isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()


def files_text(access: str) -> str:
    """How a file's access reads in the change log."""
    return {files.PUBLIC: "bağlantısı olan herkes", files.STAFF: "personel", files.ADMINS: "yöneticiler"}[access]


def _sendable(password: str) -> bool:
    """Whether the Kerberos library gets it whole: no NUL, and nothing UTF-8 can't write."""
    try:
        return b"\0" not in password.encode()
    except UnicodeEncodeError:
        return False


async def _body(request: Request) -> dict[str, Any] | None:
    raw = await request.body()
    if len(raw) > 64 * 1024:
        return None
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _time(text: str | None) -> datetime | None:
    if not text:
        return None
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return (t if t.tzinfo else t.astimezone()).astimezone(timezone.utc)


SCREEN_QUALITY = 60
LIVE_QUALITY = 70
LIVE_FPS = 6


def _width(request: Request, default: int) -> int:
    """The picture width asked for (?w=), kept between a small thumbnail and a large screen."""
    try:
        return min(max(int(request.query_params.get("w", default)), 160), 1920)
    except ValueError:
        return default


def _origin(url: str) -> str | None:
    """scheme://host[:port] of an http(s) URL."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme in ("http", "https") and parts.netloc else None


def _pc_json(pc: Pc, settings: Settings, now: datetime) -> dict[str, Any]:
    status = pc.status or {}
    online = settings.is_online(pc.last_seen, now)
    return {
        "name": pc.name, "room": pc.room, "role": pc.role, "lastSeen": pc.last_seen, "online": online,
        "agentVersion": pc.agent_version, "address": pc.address,
        # For the teacher program's "open in Veyon" (ADR 0014): the address Veyon Master would use.
        "veyonHost": agentconfig.veyon_address(settings, pc, now),
        "users": [s.get("user") for s in status.get("sessions", []) if s.get("user")],
        "wifi": [{"ssid": w.get("ssid"), "connected": bool(w.get("connected")), "radioOn": w.get("radioOn") is not False,
                  "hardwareRadioOn": w.get("hardwareRadioOn") is not False} for w in status.get("wifi", [])],
        "wifiLocked": bool(status.get("wifiLocked")), "signInLimited": bool(status.get("signInLimited")),
        "admins": status.get("admins") or [],
        "offlineMode": bool(status.get("offlineMode")),
        "maintenanceUntil": status.get("maintenanceUntil"),
    }
