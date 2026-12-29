"""The door to other apps on this server that have no accounts of their own (ADR 0028).

nginx (deploy/web) asks `/_mlab/check` before every request to an app and passes on who it is, in headers it sets
itself. Whoever isn't signed in goes through the same sign-in as the dashboard's (ADR 0012), at the app's own address
and with a client of its own in Authelia: already signed in there, nobody types a password again.

A session here is for one app only: the dashboard's cookie doesn't open an app, nor an app's the dashboard."""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route

from mlab_pcs import admission
from mlab_pcs.config import ConnectedApp, Settings
from mlab_pcs.db import Database
from mlab_pcs.oidc import Oidc, OidcError, safe_next
from mlab_pcs.staff import Directory, DirectoryError

log = logging.getLogger(__name__)

PREFIX = "/_mlab"                       # on every app's address; nginx sends it here
CALLBACK = f"{PREFIX}/callback"
COOKIE = "__Host-mlab_app"
FLOW_COOKIE = "__Host-mlab_app_signin"  # binds a sign-in to the browser that started it
LIFETIME = timedelta(hours=1)           # then roles are read again; Authelia still knows them, so nobody notices
NEXT = "x-mlab-next"                    # where they were going, from nginx: it can't put it in an address safely
NO_STORE = {"Cache-Control": "no-store"}


def sign_ins(settings: Settings) -> dict[tuple[str, bool], Oidc]:
    """A client for each app and side: (app, whether from outside)."""
    return {(app.id, public): Oidc(settings.app_side(app, public), callback=CALLBACK)
            for app in settings.connected for public in ((False, True) if app.public_url else (False,))}


def open_address(settings: Settings, app: ConnectedApp, public: bool, path: str = "/") -> str:
    return f"{settings.app_side(app, public).dashboard_url}{PREFIX}/start?" + urlencode({"next": safe_next(path)})


def end_lost_students(db: Database, directory: Directory) -> None:
    """Ends the sessions, the start page's included, of students who couldn't sign in again now (ADR 0038): disabled, or with a new temporary password."""
    try:
        for account in db.accounts_with_role(admission.STUDENT):
            if admission.as_student(directory.lookup(account)) is None:
                db.end_app_sessions(account)
                log.info("Ended %s's sessions: they can't sign in now", account)
    except DirectoryError as e:   # they end within the hour anyway
        log.warning("Checking students' sessions: %s", e)


def routes(settings: Settings, db: Database, directory: Directory | None, now: Callable[[], datetime],
           clients: Mapping[tuple[str, bool], Oidc]) -> list[Route]:

    def hashed(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def dashboard(public: bool) -> Settings:
        return settings.public_side() if public else settings

    def gone() -> Response:
        return Response(status_code=404)

    def to(address: str) -> Response:
        response = RedirectResponse(address, 303, headers=NO_STORE)
        response.delete_cookie(FLOW_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    def left(app: ConnectedApp, public: bool) -> str:
        """Where a sign-out leads. The dashboard's page is no use to students, so an app that lets them in asks again itself."""
        return f"/api/manage/connected/{app.id}" if admission.may_use_app(app, admission.STUDENT, public) else "/"

    def signout(public: bool, path: str) -> str:
        side = dashboard(public)
        return f"{side.oidc_issuer}/logout?" + urlencode({"rd": side.dashboard_url + path})

    async def check(request: Request) -> Response:
        """For nginx: 204 and who it is, or 401. Never a redirect: nginx decides what the browser gets."""
        found, token = settings.connected_at(request.headers.get("host")), request.cookies.get(COOKIE)
        session = await run_in_threadpool(db.web_session, hashed(token), now(), found[0].id) if found and token else None
        # The rule again: a cookie copied from the inside address mustn't let a student in at the public one.
        if session is None or not admission.may_use_app(found[0], session.role, found[1]):
            return Response(status_code=401, headers=NO_STORE)
        return Response(status_code=204, headers={**NO_STORE, "X-MLab-User": session.account, "X-MLab-Role": session.role or "",
                                                  "X-MLab-Name": quote(session.name, safe=" ")})

    async def start(request: Request) -> Response:
        found = settings.connected_at(request.headers.get("host"))
        if found is None:
            return gone()
        app, public = found
        path = safe_next(request.headers.get(NEXT) or request.query_params.get("next"))
        if path.startswith(PREFIX):
            path = "/"
        try:
            url, state = await clients[app.id, public].start(path)
        except OidcError as e:
            log.error("Sign-in to %s: Authelia can't be reached: %s", app.id, e)
            return to(f"{dashboard(public).dashboard_url}/?giris=unavailable")
        response = RedirectResponse(url, 303, headers=NO_STORE)
        response.set_cookie(FLOW_COOKIE, state, max_age=600, path="/", secure=True, httponly=True, samesite="lax")
        return response

    async def callback(request: Request) -> Response:
        found = settings.connected_at(request.headers.get("host"))
        if found is None or directory is None:
            return gone()
        (app, public), q = found, request.query_params
        side = settings.app_side(app, public)
        home = dashboard(public).dashboard_url
        if q.get("error"):
            log.info("Sign-in to %s ended at Authelia: %s", app.id, q.get("error"))
            return to(signout(public, "/?giris=denied") if q.get("error") == "access_denied" else f"{home}/?giris=failed")
        try:
            who, path = await clients[app.id, public].finish(q.get("state", ""), request.cookies.get(FLOW_COOKIE), q.get("code", ""))
        except OidcError as e:
            log.warning("Sign-in to %s failed: %s", app.id, e)
            return to(f"{home}/?giris=failed")
        verdict = await admission.judge(who, side, db, directory, admission.may_use_app(app, admission.STUDENT, public))
        person = verdict.person
        if verdict.answer in (admission.FAILED, admission.UNAVAILABLE):
            return to(f"{home}/?giris={verdict.answer}")
        if verdict.answer == admission.CODE:
            # Our sign-in page asks for the code and goes on to the dashboard's address, which sends them back here.
            again = f"/api/manage/connected/{app.id}?" + urlencode({"next": path})
            return to(f"{side.oidc_issuer}/?" + urlencode({"kod": "1", "next": again}))
        if verdict.answer == admission.MUST_ADD:
            return to(f"{home}/api/manage/oidc/start?" + urlencode({"next": "/account/"}))
        if person is None or not admission.may_use_app(app, person.role, public):
            log.info("Sign-in to %s refused for %s", app.id, who.username)
            return to(signout(public, "/?giris=denied"))
        if old := request.cookies.get(COOKIE):
            await run_in_threadpool(db.end_web_session, hashed(old))
        token, begin = secrets.token_urlsafe(32), now()
        await run_in_threadpool(db.add_web_session, hashed(token), person.account, person.name, person.role, begin,
                                begin + LIFETIME, person.accounts, True, False, app.id)
        log.info("Sign-in to %s: %s (%s)", app.id, person.account, person.role)
        response = to(path)
        # Lax: a link to the app from elsewhere, such as an email, should open it.
        response.set_cookie(COOKIE, token, max_age=int(LIFETIME.total_seconds()), path="/", secure=True, httponly=True,
                            samesite="lax")
        return response

    async def leave(request: Request) -> Response:
        """Signs out everywhere: on a borrowed computer, the dashboard may be open in the next tab."""
        found = settings.connected_at(request.headers.get("host"))
        if found is None:
            return gone()
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            return Response(status_code=403)   # another site's link shouldn't sign anyone out
        if token := request.cookies.get(COOKIE):
            session = await run_in_threadpool(db.web_session, hashed(token), now(), found[0].id)
            if session:
                await run_in_threadpool(db.end_other_web_sessions, session.account)
        response = to(signout(found[1], left(*found)))
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    return [Route(f"{PREFIX}/check", check, methods=["GET"]), Route(f"{PREFIX}/start", start, methods=["GET"]),
            Route(CALLBACK, callback, methods=["GET"]), Route(f"{PREFIX}/signout", leave, methods=["GET"])]
