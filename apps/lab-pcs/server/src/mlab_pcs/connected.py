"""The door to other apps on this server that have no accounts of their own (ADR 0028).

nginx (deploy/web) asks `/_mlab/check` before every request to an app and passes on who it is, in headers it sets
itself. Whoever has no session there is looked for at the dashboard and the start page first, and gets in without a
password if they're signed in at one of them (ADR 0039). If not, they sign in there and come back.

A session here is for one app only: the dashboard's cookie doesn't open an app, nor an app's the dashboard."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from urllib.parse import quote, urlencode

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route

from mlab_pcs import admission
from mlab_pcs.config import ConnectedApp, Settings
from mlab_pcs.db import Database
from mlab_pcs.devices import COOKIE_AGE, Devices
from mlab_pcs.handover import FLOW_SECONDS, GIVE, Handovers, Site, cookie
from mlab_pcs.oidc import Oidc, OidcError, safe_next
from mlab_pcs.staff import Directory

log = logging.getLogger(__name__)

PREFIX = "/_mlab"                       # on every app's address; nginx sends it here
CALLBACK = f"{PREFIX}/callback"
ARRIVE = f"{PREFIX}/arrive"             # back from the sites that may know them, with a ticket or without
GIVE_APP = f"{PREFIX}/handover"         # where another app asks (handover.GIVE)
COOKIE = "__Host-mlab_app"
FLOW_COOKIE = "__Host-mlab_app_signin"  # binds a sign-in to the browser that started it
NEXT = "x-mlab-next"                    # where they were going, from nginx: it can't put it in an address safely
NO_STORE = {"Cache-Control": "no-store"}


def sign_ins(settings: Settings) -> dict[tuple[str, bool], Oidc]:
    """A client for each app and side: (app, whether from outside)."""
    return {(app.id, public): Oidc(settings.app_side(app, public), callback=CALLBACK)
            for app in settings.connected for public in ((False, True) if app.public_url else (False,))}


def open_address(settings: Settings, app: ConnectedApp, public: bool, path: str = "/") -> str:
    return f"{settings.app_side(app, public).dashboard_url}{PREFIX}/start?" + urlencode({"next": safe_next(path)})


def holders(settings: Settings, public: bool) -> list[Site]:
    """The sites where people sign in, on one side. Students can only at the start page (ADR 0038)."""
    home = [Site(admission.HOME_SITE, True)] if public and settings.home_url else []
    return [*home, Site(admission.PANEL_SITE, public)]


def alone(settings: Settings, app: ConnectedApp, public: bool) -> bool:
    """Whether people sign in at the app itself: where students may come in, but have no start page to do it at."""
    return admission.may_use_app(app, admission.STUDENT, public) and not (public and settings.home_url)


def knowing(settings: Settings, app: ConnectedApp, public: bool) -> list[Site]:
    """The sites that may know someone on the way to an app. Those where students sign in ask each other."""
    others = [Site(a.id, public) for a in settings.connected
              if a.id != app.id and (a.public_url if public else a.url) and alone(settings, a, public)]
    return holders(settings, public) + (others if alone(settings, app, public) else [])


def asking(settings: Settings, site: Site, state: str) -> str:
    """Where to ask a site whether it knows this browser."""
    path = GIVE if site.name in (admission.PANEL_SITE, admission.HOME_SITE) else GIVE_APP
    return address(settings, site) + path + "?" + urlencode({"state": state})


def address(settings: Settings, site: Site) -> str:
    if site.name == admission.HOME_SITE:
        return settings.home_url
    if site.name == admission.PANEL_SITE:
        return settings.public_url if site.public else settings.dashboard_url
    app = next(a for a in settings.connected if a.id == site.name)
    return app.public_url if site.public else app.url


def back_to(settings: Settings, site: Site, arrive: str, state: str, ticket: str | None = None) -> str:
    return address(settings, site) + arrive + "?" + urlencode({"state": state} | ({"ticket": ticket} if ticket else {}))


def routes(settings: Settings, db: Database, directory: Directory | None, clients: Mapping[tuple[str, bool], Oidc],
           devices: Devices, handovers: Handovers) -> list[Route]:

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

    def once_more(app: ConnectedApp, public: bool, path: str) -> str:
        """Authelia let them through without asking (Handovers.spend): it forgets them, and they start again."""
        return signout(public, f"/api/manage/connected/{app.id}?" + urlencode({"next": path}))

    async def check(request: Request) -> Response:
        """For nginx: 204 and who it is, or 401. Never a redirect: nginx decides what the browser gets."""
        found, token = settings.connected_at(request.headers.get("host")), request.cookies.get(COOKIE)
        session = await run_in_threadpool(devices.session, token, found[0].id) if found else None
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
        ask = knowing(settings, app, public)
        state = handovers.begin(Site(app.id, public), path, ask)
        response = RedirectResponse(asking(settings, ask[0], state), 303, headers=NO_STORE)
        remember(response, state, cookie(state))
        return response

    async def give(request: Request) -> Response:
        """Another app asks whether this browser is signed in here, as the dashboard is asked (manage.hand_over)."""
        if request.headers.get("sec-fetch-dest", "document") != "document":
            return Response(status_code=403)
        found, state = settings.connected_at(request.headers.get("host")), request.query_params.get("state", "")
        here, flow = Site(found[0].id, found[1]) if found else None, handovers.flow(state)
        if flow is None or here not in flow.ask:
            return gone()
        session = await run_in_threadpool(devices.session, request.cookies.get(COOKIE), here.name)
        if session and admission.may_use_app(found[0], session.role, here.public) and \
                admission.may_go_on(settings, session, flow.site) == admission.IN:
            url = back_to(settings, flow.site, ARRIVE, state, handovers.give(state, flow.site, session.device))
        elif rest := flow.ask[flow.ask.index(here) + 1:]:
            url = asking(settings, rest[0], state)
        else:
            url = back_to(settings, flow.site, ARRIVE, state)
        return RedirectResponse(url, 303, headers=NO_STORE)

    async def arrive(request: Request) -> Response:
        found, q = settings.connected_at(request.headers.get("host")), request.query_params
        if found is None:
            return gone()
        (app, public), site, state = found, Site(found[0].id, found[1]), q.get("state", "")
        flow = handovers.finish(state, request.cookies.get(cookie(state)), site)
        device = handovers.take(q.get("ticket", ""), state, site)
        if flow is None:
            log.warning("Going on to %s failed: not this browser's, or too late", app.id)
            return to(f"{dashboard(public).dashboard_url}/?giris=failed")
        given = await run_in_threadpool(devices.hand_on, device, app.id) if device else None
        if given is None:
            response = await sign_in(app, public, flow.next)
        else:
            token, session = given
            log.info("On to %s: %s (%s)", app.id, session.account, session.role)
            response = enter(flow.next, token, session.kept)
        response.delete_cookie(cookie(state), path="/", secure=True, httponly=True, samesite="lax")
        return response

    async def sign_in(app: ConnectedApp, public: bool, path: str) -> Response:
        """Nobody knows them: at a site that keeps sign-ins, so that the next app is open too. Where students may come in but
        have no such site, at the app itself."""
        if not alone(settings, app, public):
            return to(at_holder(app, public, path))
        try:
            url, state = await clients[app.id, public].start(path)
        except OidcError as e:
            log.error("Sign-in to %s: Authelia can't be reached: %s", app.id, e)
            return to(f"{dashboard(public).dashboard_url}/?giris=unavailable")
        response = RedirectResponse(url, 303, headers=NO_STORE)
        remember(response, state)
        return response

    def at_holder(app: ConnectedApp, public: bool, path: str, keep: bool = False) -> str:
        query = {"next": f"/api/manage/connected/{app.id}?" + urlencode({"next": path}), "direct": "1"}
        if word := handovers.promise(keep):
            query["k"] = word
        return address(settings, holders(settings, public)[0]) + "/api/manage/oidc/start?" + urlencode(query)

    def remember(response: Response, state: str, name: str = FLOW_COOKIE) -> None:
        response.set_cookie(name, state, max_age=FLOW_SECONDS, path="/", secure=True, httponly=True, samesite="lax")

    def enter(path: str, token: str, kept: bool) -> Response:
        response = to(path)
        # Lax: a link to the app from elsewhere, such as an email, should open it.
        response.set_cookie(COOKIE, token, max_age=COOKIE_AGE if kept else None, path="/", secure=True, httponly=True, samesite="lax")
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
        if not handovers.fresh(who.username, who.at):
            return to(once_more(app, public, path))
        verdict = await admission.judge(who, side, db, directory, admission.may_use_app(app, admission.STUDENT, public))
        person = verdict.person
        if verdict.answer in (admission.FAILED, admission.UNAVAILABLE):
            return to(f"{home}/?giris={verdict.answer}")
        if person is None or not admission.may_use_app(app, person.role, public):
            log.info("Sign-in to %s refused for %s", app.id, who.username)
            return to(signout(public, "/?giris=denied"))
        if person.role != admission.STUDENT:
            # Staff sign in where the other apps can find them. Authelia has just let them in, so it doesn't ask again;
            # whether a code is needed is settled there.
            return to(at_holder(app, public, path, who.keep))
        if not handovers.spend(who.username, who.at):
            return to(once_more(app, public, path))
        token, session = await run_in_threadpool(lambda: devices.open(
            person, app.id, password=True, kept=who.keep, agent=request.headers.get("user-agent"), old=request.cookies.get(COOKIE)))
        log.info("Sign-in to %s: %s (%s)", app.id, session.account, session.role)
        return enter(path, token, session.kept)

    async def leave(request: Request) -> Response:
        """Signs this browser out of everything: on a borrowed computer, the dashboard may be open in the next tab."""
        found = settings.connected_at(request.headers.get("host"))
        if found is None:
            return gone()
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            return Response(status_code=403)   # another site's link shouldn't sign anyone out
        if session := await run_in_threadpool(devices.session, request.cookies.get(COOKIE), found[0].id):
            await run_in_threadpool(devices.leave, session)
        response = to(signout(found[1], left(*found)))
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    return [Route(f"{PREFIX}/check", check, methods=["GET"]), Route(f"{PREFIX}/start", start, methods=["GET"]),
            Route(ARRIVE, arrive, methods=["GET"]), Route(GIVE_APP, give, methods=["GET"]), Route(CALLBACK, callback, methods=["GET"]),
            Route(f"{PREFIX}/signout", leave, methods=["GET"])]
