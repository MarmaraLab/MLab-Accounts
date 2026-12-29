"""The HTTPS endpoint agents check in with (ADR 0006).

POST /api/agent/checkin, authenticated by Kerberos as the PC's computer account. The body is the
agent's StatusReport; the answer carries the PC's config when its version differs, and any
queued commands. A PC is less trusted than the server: everything it sends is checked and capped.

GET /api/agent/wallpaper, authenticated the same way, returns the desktop wallpaper whose hash the
config carries. GET /api/agent/apps/<sha256> returns an installer from the app catalog (ADR 0007).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.datastructures import MutableHeaders
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mlab_pcs import actions, agentconfig, catalog, connected, launcher, manage, remote, veyonkeys, winupdates
from mlab_pcs.accounts import Changes
from mlab_pcs.auth import Authenticator, computer_name
from mlab_pcs.config import Settings, activity_kinds
from mlab_pcs.devices import Devices
from mlab_pcs.files import Shelf
from mlab_pcs.handover import Handovers
from mlab_pcs.oidc import Oidc
from mlab_pcs.passwords import KerberosPasswords, Passwords
from mlab_pcs.screens import Screens
from mlab_pcs.secondfactor import SecondFactor
from mlab_pcs.staff import Directory, DirectoryError
from mlab_pcs.wallpapers import Gallery
from mlab_pcs.db import MESSAGE_DAYS, Activity, Database, Event, InstalledApp, WinUpdate, iso, utc_now

log = logging.getLogger(__name__)

MAX_BODY = 1_000_000
MAX_EVENTS = 500
MAX_INSTALLED = 2000
MAX_ACTIVITY = 1000
MAX_UPDATES = 200
MAX_PROGRAMS = 500
MAX_RESULTS = 20
_UPDATE_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_BUILD = re.compile(r"^\d{5}\.\d{1,6}$")


class BadReport(ValueError):
    pass


@dataclass(frozen=True)
class Report:
    agent_version: str
    config_version: str | None
    status: dict[str, Any]
    events: list[Event]
    installed: list[InstalledApp] | None = None
    activity: list[Activity] = field(default_factory=list)
    updates: list[WinUpdate] | None = None   # the Windows updates it lacks; None: as last reported
    build: str | None = None
    results: list[dict[str, Any]] = field(default_factory=list)   # of remote commands (ADR 0032)
    programs: list[tuple[str, str]] | None = None   # its Start menu: names and command lines; None: as last reported


def parse_report(body: Any, pc: str) -> Report:
    if not isinstance(body, dict):
        raise BadReport("expected a JSON object")
    agent_version = _text(body.get("agentVersion"), 32) or "unknown"
    config_version = _text(body.get("configVersion"), 64)

    raw_events = body.get("events") or []
    if not isinstance(raw_events, list) or len(raw_events) > MAX_EVENTS:
        raise BadReport(f"events must be a list of at most {MAX_EVENTS}")
    events = [e for e in (_event(raw, pc) for raw in raw_events) if e is not None]

    sessions = body.get("sessions") or []
    wifi = body.get("wifi") or []
    if not isinstance(sessions, list) or not isinstance(wifi, list):
        raise BadReport("sessions and wifi must be lists")
    status = {
        "time": _text(body.get("time"), 40),
        "sessions": [_fields(s, ("id", "domain", "user", "state")) for s in sessions[:50] if isinstance(s, dict)],
        "wifi": [_fields(w, ("interface", "radioOn", "hardwareRadioOn", "connected", "ssid")) for w in wifi[:8]
                 if isinstance(w, dict)],
        "wifiLocked": body.get("wifiLocked") is True,
        "signInLimited": body.get("signInLimited") is True,
        "admins": [a[:64] for a in admins[:100] if isinstance(a, str)] if isinstance(admins := body.get("admins"), list) else [],
        "offlineMode": body.get("offlineMode") is True,
        "maintenanceUntil": _text(body.get("maintenanceUntil"), 40),
        "restartPending": body.get("restartPending") is True,
        "sshUntil": _text(body.get("sshUntil"), 40),
        "sshHostKey": _text(body.get("sshHostKey"), 1000),
    }
    raw_results = body.get("results") or []
    if not isinstance(raw_results, list) or len(raw_results) > MAX_RESULTS:
        raise BadReport(f"results must be a list of at most {MAX_RESULTS}")
    results = [r for r in map(_result, raw_results) if r is not None]

    # The installed-programs list comes only when it changed since the agent last sent it.
    installed = None
    if (raw_apps := body.get("apps")) is not None:
        if not isinstance(raw_apps, list) or len(raw_apps) > MAX_INSTALLED:
            raise BadReport(f"apps must be a list of at most {MAX_INSTALLED}")
        installed = [InstalledApp(key, name, _text(a.get("version"), 64), _text(a.get("publisher"), 256))
                     for a in raw_apps if isinstance(a, dict)
                     and (key := _text(a.get("key"), 256)) and (name := _text(a.get("name"), 256))]
    raw_activity = body.get("activity") or []
    if not isinstance(raw_activity, list) or len(raw_activity) > MAX_ACTIVITY:
        raise BadReport(f"activity must be a list of at most {MAX_ACTIVITY}")
    activity = [a for a in (_activity(raw, pc) for raw in raw_activity) if a is not None]
    updates = None
    if (raw_updates := body.get("updates")) is not None:
        if not isinstance(raw_updates, list) or len(raw_updates) > MAX_UPDATES:
            raise BadReport(f"updates must be a list of at most {MAX_UPDATES}")
        updates = [u for u in map(_update, raw_updates) if u is not None]
    programs = None
    if (raw_programs := body.get("programs")) is not None:
        if not isinstance(raw_programs, list) or len(raw_programs) > MAX_PROGRAMS:
            raise BadReport(f"programs must be a list of at most {MAX_PROGRAMS}")
        programs = [p for raw in raw_programs if isinstance(raw, dict)
                    and (p := actions.program_fields(raw.get("name"), raw.get("command")))]
    build = _text(body.get("windowsBuild"), 16)
    return Report(agent_version, config_version, status, events, installed, activity, updates,
                  build if build and _BUILD.match(build) else None, results, programs)


def _result(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not (command := _text(raw.get("id"), 32)):
        return None
    code, output = raw.get("exitCode"), raw.get("output")
    output = output if isinstance(output, str) else ""
    return {"command_id": command, "output": output[:remote.MAX_OUTPUT],
            "exit_code": code if isinstance(code, int) and not isinstance(code, bool) and abs(code) < 2**32 else None,
            "truncated": raw.get("truncated") is True or len(output) > remote.MAX_OUTPUT,
            "error": _text(raw.get("error"), 300)}


def _update(raw: Any) -> WinUpdate | None:
    if not isinstance(raw, dict) or not (title := _text(raw.get("title"), 256)):
        return None
    if not (update := _text(raw.get("id"), 36)) or not _UPDATE_ID.match(update):
        return None
    build = _text(raw.get("build"), 16)
    return WinUpdate(update, title, _text(raw.get("kb"), 16), build if build and _BUILD.match(build) else None,
                     _text(raw.get("published"), 10), raw.get("security") is True)


def handle_checkin(db: Database, settings: Settings, pc: str, principal: str, report: Report,
                   address: str | None, now: datetime, server: str | None = None) -> dict[str, Any]:
    """server: the address this PC reached the server at."""
    me = db.pc(pc)
    role = me.role if me else "lab"
    # Only the parts of the activity log that are on, and never from a teacher's PC.
    parts = settings.activity_on(db.activity_parts())
    kinds = activity_kinds(parts) if role != agentconfig.TEACHER else set()
    activity = [a for a in report.activity if a.kind in kinds]
    room, commands = db.record_checkin(pc, principal, now, report.agent_version, report.config_version,
                                       address, report.status, report.events, report.installed, activity)
    if report.programs is not None:
        db.record_start_menu(pc, report.programs)
    rooms = None
    if role == agentconfig.TEACHER:
        rooms = agentconfig.veyon_rooms(settings, db.pcs(), [r.name for r, _ in db.rooms()], now)
    if settings.updates:
        db.record_updates(pc, report.build, report.updates, now)
        winupdates.learn(db, pc, report.events, now)
    apps = catalog.learn_keys(db, pc, db.apps())
    config = agentconfig.build(settings, room, apps, role, rooms, parts,
                               agentconfig.agent_offer(settings, db.agent_rollout(), pc),
                               winupdates.offer(settings, db, pc, now), db.admins_of(pc), Gallery(db).of(pc))
    for result in report.results:
        db.finish_remote(pc, now=now, **result)
    for event in report.events:
        if event.kind in ("ssh-failed", "ssh-closed"):
            db.ssh_ended(pc, now, str(event.data.get("error") or "unknown")[:300] if event.kind == "ssh-failed" else None)
    asked, soon = remote.offer(settings, db, pc, server, now)
    response: dict[str, Any] = {"commands": commands + asked}
    if soon is not None:
        response["nextSeconds"] = soon
    if report.config_version != config["version"]:
        response["config"] = config
    return response


# For the dashboard's pages and API (ADR 0009); the agents' API needs none of them.
_SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                               "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                               "base-uri 'self'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
}


class SecurityHeaders:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/api/agent/"):
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class PublicSide:
    """Requests to the public addresses (ADR 0022): no agents' API, and no Windows sign-in. At the shared files'
    address (ADR 0025) there's nothing but downloads, and at the start page's (ADR 0037) nothing but that page."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = MutableHeaders(scope=scope)
            if self.settings.is_home(headers.get("host")):
                if not launcher.serves(scope["path"]):
                    await Response(status_code=404)(scope, receive, send)
                    return
                if scope["path"] == "/":
                    scope = {**scope, "path": launcher.PAGE, "raw_path": launcher.PAGE.encode()}
            if self.settings.is_public(headers.get("host")):
                if (scope["path"].startswith("/api/agent") or scope["path"] == "/healthz"
                        or (self.settings.is_files(headers.get("host")) and not scope["path"].startswith("/f/"))):
                    await Response(status_code=404)(scope, receive, send)
                    return
                if "authorization" in headers:
                    del headers["authorization"]
            # At a connected app's address (ADR 0028) this server only answers for the door.
            if self.settings.connected_at(headers.get("host")) and not scope["path"].startswith(connected.PREFIX + "/"):
                await Response(status_code=404)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def ensure_room_keys(db: Database) -> None:
    """Rooms from before room keys (schema 8) get theirs; new rooms get one when they're added."""
    for name in db.rooms_without_veyon_key():
        db.set_room_veyon_key(name, veyonkeys.new_private_key())
        log.info("Made a Veyon key pair for room %s", name)


def create_app(settings: Settings, db: Database, authenticator: Authenticator,
               now: Callable[[], datetime] = utc_now, directory: Directory | None = None,
               registry_transport: Any = None, oidc: Oidc | None = None,
               screens: Screens | None = None, public_oidc: Oidc | None = None,
               passwords: Passwords | None = None, second_factor: SecondFactor | None = None,
               app_sign_ins: dict[tuple[str, bool], Oidc] | None = None, home_oidc: Oidc | None = None) -> Starlette:
    devices = Devices(db, directory, now, settings.keep_days)

    async def authenticate(request: Request) -> tuple[str, str, dict[str, str]] | Response:
        """(PC name, principal, mutual-auth headers) for a computer of our realm, or the refusal."""
        auth = await run_in_threadpool(authenticator.authenticate, request.headers.get("authorization"))
        if auth.principal is None:
            return Response(status_code=401, headers={"WWW-Authenticate": "Negotiate"})
        mutual = {"WWW-Authenticate": f"Negotiate {auth.response_token}"} if auth.response_token else {}

        pc = computer_name(auth.principal, settings.realm)
        if pc is None:
            log.warning("Refused %s: not a computer account of %s", auth.principal, settings.realm)
            return JSONResponse({"error": "only computer accounts of this realm can check in"}, 403, headers=mutual)
        return pc, auth.principal, mutual

    async def checkin(request: Request) -> Response:
        who = await authenticate(request)
        if isinstance(who, Response):
            return who
        pc, principal, mutual = who

        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return JSONResponse({"error": "report too large"}, 413, headers=mutual)
        try:
            report = parse_report(json.loads(body), pc)
        except (ValueError, UnicodeDecodeError) as e:
            log.warning("Bad report from %s: %s", pc, e)
            return JSONResponse({"error": "bad report"}, 400, headers=mutual)

        address = request.client.host if request.client else None
        server = (request.scope.get("server") or (None,))[0]
        result = await run_in_threadpool(handle_checkin, db, settings, pc, principal, report, address, now(), server)
        return JSONResponse(result, headers=mutual)

    async def wallpaper(request: Request) -> Response:
        who = await authenticate(request)
        if isinstance(who, Response):
            return who
        pc, _, mutual = who
        given = await run_in_threadpool(gallery.of, pc)   # as the config says (agentconfig.build)
        path = gallery.path(given) if given else settings.wallpaper
        if not path:
            return JSONResponse({"error": "no wallpaper is set"}, 404, headers=mutual)
        return FileResponse(path, media_type="image/jpeg", headers=mutual)

    async def installer(request: Request) -> Response:
        who = await authenticate(request)
        if isinstance(who, Response):
            return who
        mutual = who[2]
        sha256 = request.path_params["sha256"]
        if not _SHA256.match(sha256):
            return JSONResponse({"error": "no such installer"}, 404, headers=mutual)
        # Veyon and the teacher program, which the server hands out by itself (ADR 0014).
        if system := await run_in_threadpool(agentconfig.system_installer, settings, sha256):
            return FileResponse(system, media_type="application/octet-stream", headers=mutual)
        app = await run_in_threadpool(db.app_by_sha256, sha256)
        path = settings.apps_dir / sha256
        if app is None or not path.is_file():
            return JSONResponse({"error": "no such installer"}, 404, headers=mutual)
        return FileResponse(path, media_type="application/octet-stream", headers=mutual)

    async def healthz(request: Request) -> Response:
        return PlainTextResponse("ok")

    def forget_photos() -> None:
        """Removes the photos (ADR 0026) and pins (ADR 0037) of people who no longer work here. Students keep their pins."""
        try:
            photos, pinners = db.photos(), db.pinners()
            for account in {*photos, *pinners}:
                person = directory.lookup(account)
                if account not in photos and person is not None and person.active and person.student:
                    continue
                if person is None or not person.active or not person.allowed:
                    if account in photos:
                        db.set_photo(account, None, now())
                    db.set_pins(account, [], now())
                    log.info("Removed %s's photo and pins: no longer staff", account)
        except DirectoryError as e:
            log.warning("Checking whose photos and pins to keep: %s", e)

    def forget_flags() -> None:
        """Removes what was flagged about students whose account is gone (ADR 0027). Disabled ones keep theirs."""
        try:
            for account in {flag.account.lower() for flag in db.flags()}:
                if directory.lookup(account) is None:
                    log.info("Removed %d flags of a deleted account", db.clear_flags(account))
        except DirectoryError as e:
            log.warning("Checking whose flags to keep: %s", e)

    def finish_changes() -> None:
        """The log of whoever was still signed in when their account was deleted or renamed (ADR 0030)."""
        try:
            for username in db.changed_accounts():
                if directory.lookup(username) is None and (moved := db.finish_change(username)):
                    log.info("Cleared or renamed %d log entries of a changed account", moved)
        except DirectoryError as e:
            log.warning("Checking the log of changed accounts: %s", e)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        async def prune() -> None:
            while True:
                removed = await run_in_threadpool(db.prune_events, now() - timedelta(days=settings.event_days))
                if removed:
                    log.info("Pruned %d events older than %d days", removed, settings.event_days)
                # Also the activity log of every part that's off: off means nothing is kept.
                kinds = activity_kinds(settings.activity_on(await run_in_threadpool(db.activity_parts)))
                removed = await run_in_threadpool(db.prune_activity, now() - timedelta(days=settings.activity_days),
                                                  kinds, now())
                if removed:
                    log.info("Deleted %d activity log entries (older than %d days, or of parts that are off)",
                             removed, settings.activity_days)
                # Room messages' texts (ADR 0016): a week, then gone. Hourly, so none outlives it by much.
                removed = await run_in_threadpool(db.prune_messages, now() - timedelta(days=MESSAGE_DAYS))
                if removed:
                    log.info("Deleted %d room messages older than %d days", removed, MESSAGE_DAYS)
                await run_in_threadpool(db.prune_remote, now() - timedelta(days=remote.REMOTE_DAYS))
                if settings.updates:
                    await run_in_threadpool(winupdates.check_restarts, db, now())
                if shelf is not None:
                    try:
                        if removed := await run_in_threadpool(shelf.clear, now()):
                            log.info("Removed %d shared files: past their time, or never finished", removed)
                    except OSError as e:
                        log.error("Clearing old shared files: %s", e)
                await account_changes.fetch()  # before the flags: a renamed student keeps theirs
                if directory is not None:
                    await run_in_threadpool(forget_photos)
                    await run_in_threadpool(forget_flags)
                    await run_in_threadpool(finish_changes)
                await asyncio.sleep(3600)

        async def keep_checking() -> None:
            """Whether everyone signed in may still be (ADR 0039)."""
            while True:
                try:
                    await run_in_threadpool(devices.round)
                except Exception:  # noqa: BLE001 - it must go on: nobody would be signed out any more
                    log.exception("Checking who's still allowed in")
                await asyncio.sleep(60)

        tasks = [asyncio.create_task(prune()), asyncio.create_task(keep_checking())]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if screens is not None:
                await screens.aclose()

    if oidc is None and settings.password_on:
        oidc = Oidc(settings)
    if public_oidc is None and settings.public_url:
        public_oidc = Oidc(settings.public_side())
    if home_oidc is None and settings.home_url:
        home_oidc = Oidc(settings.home_side())
    if passwords is None and settings.realm:
        passwords = KerberosPasswords(settings.realm)
    if second_factor is None and settings.second_factor_on:
        second_factor = SecondFactor(settings)
    if screens is None and settings.screens_on:
        screens = Screens(settings)
    if settings.veyon_config:
        ensure_room_keys(db)
    shelf = Shelf(Path(settings.files_dir), settings.files_max_gb * 1024**3, db) if settings.files_dir else None
    account_changes = Changes(settings, db, registry_transport)
    gallery = Gallery(db)
    app_sign_ins = app_sign_ins or connected.sign_ins(settings)
    handovers = Handovers()
    clients = [client for client in (oidc, public_oidc, home_oidc, *app_sign_ins.values()) if client is not None]
    dashboard_routes, jobs = manage.routes(settings, db, authenticator, directory, now, devices, handovers, clients,
                                           registry_transport, oidc, screens, public_oidc, passwords, shelf, second_factor, gallery, home_oidc)
    routes = [Route("/api/agent/checkin", checkin, methods=["POST"]),
              Route("/api/agent/wallpaper", wallpaper, methods=["GET"]),
              Route("/api/agent/apps/{sha256}", installer, methods=["GET"]),
              Route("/healthz", healthz, methods=["GET"]),
              *connected.routes(settings, db, directory, app_sign_ins, devices, handovers),
              *dashboard_routes]
    if settings.dashboard_dir:
        routes.append(Mount("/", StaticFiles(directory=settings.dashboard_dir, html=True), name="dashboard"))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(PublicSide, settings=settings)
    app.add_middleware(SecurityHeaders)
    app.state.jobs = jobs
    return app


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _text(value: Any, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _fields(item: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in keys:
        v = item.get(k)
        if isinstance(v, bool) or isinstance(v, int):
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:64]
    return out


def _activity(raw: Any, pc: str) -> Activity | None:
    if not isinstance(raw, dict):
        return None
    entry_id, kind = _text(raw.get("id"), 64), _text(raw.get("kind"), 16)
    account, name = _text(raw.get("user"), 128), _text(raw.get("name"), 256)
    try:
        at = datetime.fromisoformat(str(raw.get("time")))
    except ValueError:
        return None
    if not (entry_id and kind and account and name) or at.tzinfo is None:
        return None
    return Activity(entry_id, pc, account, iso(at), kind, name, _text(raw.get("detail"), 512))


def _event(raw: Any, pc: str) -> Event | None:
    if not isinstance(raw, dict):
        return None
    event_id, at, kind, data = raw.get("id"), raw.get("time"), raw.get("kind"), raw.get("data") or {}
    if not (isinstance(event_id, str) and 0 < len(event_id) <= 64 and isinstance(at, str) and len(at) <= 40
            and isinstance(kind, str) and 0 < len(kind) <= 64 and isinstance(data, dict)):
        return None
    clean = {str(k)[:64]: (v[:1000] if isinstance(v, str) else None)
             for k, v in list(data.items())[:20]}
    return Event(event_id, pc, at, kind, clean)
