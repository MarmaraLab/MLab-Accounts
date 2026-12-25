"""Connected apps (ADR 0028): the door in front of another app, against a fake Authelia. Synthetic accounts."""

import base64
import dataclasses
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.config import ConnectedApp, Settings, connected_apps
from mlab_pcs.connected import CALLBACK, COOKIE
from mlab_pcs.oidc import Oidc

from test_manage import clock, world  # noqa: F401 (fixtures)
from test_oidc import ISSUER, FakeAuthelia, authelia, directory, password_settings, password_sign_in  # noqa: F401
from test_public import AUTH, PANEL

DASHBOARD = "https://pcs.example.test:8443"
INSIDE, OUTSIDE = "https://print.example.test:8444", "https://print.example.org"
PRINT = ConnectedApp("print", "3D Baskı", INSIDE, OUTSIDE)
OTHER = ConnectedApp("other", "Diğer", "https://other.example.test:8444", "")


class AppAuthelia(FakeAuthelia):
    """The fake knows one client: this one answers as another, at the inside or the public address."""

    def __init__(self, client: str, issuer: str):
        super().__init__()
        self.client, self.issuer = client, issuer
        self.tamper = {"iss": issuer, "aud": [client]}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if (auth := request.headers.get("authorization", "")).startswith("Basic "):
            user, secret = base64.b64decode(auth[6:]).decode().split(":")
            assert user == self.client
            request.headers["authorization"] = "Basic " + base64.b64encode(f"mlab-dashboard:{secret}".encode()).decode()
        answer = super().handle(request)
        return httpx.Response(answer.status_code, content=answer.content.replace(ISSUER.encode(), self.issuer.encode()))


@pytest.fixture
def connected(password_settings: Settings) -> Settings:  # noqa: F811
    return dataclasses.replace(password_settings, public_url=PANEL, public_issuer=AUTH, connected=(PRINT, OTHER))


@pytest.fixture
def logins() -> dict:
    return {("print", False): AppAuthelia("mlab-app-print", ISSUER), ("print", True): AppAuthelia("mlab-app-print-public", AUTH),
            ("other", False): AppAuthelia("mlab-app-other", ISSUER)}


@pytest.fixture
def make(world, auth, directory, clock, authelia, logins):  # noqa: F811
    def build(settings: Settings):
        apps = {a.id: a for a in settings.connected}
        return create_app(settings, world, auth, now=clock, directory=directory,
                          oidc=Oidc(settings, transport=httpx.MockTransport(authelia.handle)),
                          app_sign_ins={key: Oidc(settings.app_side(apps[key[0]], key[1]), callback=CALLBACK,
                                                  transport=httpx.MockTransport(a.handle)) for key, a in logins.items()})
    return build


@pytest.fixture
def app(make, connected):
    return make(connected)


def at(app, address: str) -> TestClient:
    return TestClient(app, base_url=address, follow_redirects=False)


def enter(browser: TestClient, fake: FakeAuthelia, username: str, amr=("pwd",), going="/jobs?status=queued&x=1"):
    start = browser.get("/_mlab/start", headers={"X-MLab-Next": going})
    assert start.status_code == 303, start.text
    code = fake.authorize(start.headers["location"], username, list(amr))
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return browser.get(CALLBACK, params={"code": code, "state": state})


@pytest.mark.parametrize(("address", "issuer", "public"), [(INSIDE, ISSUER, False), (OUTSIDE, AUTH, True)])
def test_a_teacher_goes_through_the_door(app, logins, address, issuer, public) -> None:
    browser = at(app, address)
    assert browser.get("/_mlab/check").status_code == 401
    start = browser.get("/_mlab/start").headers["location"]
    assert start.startswith(f"{issuer}/api/oidc/authorization?") and urlencode({"redirect_uri": address + CALLBACK}) in start
    done = enter(browser, logins["print", public], "ogretmen1")
    assert done.status_code == 303 and done.headers["location"] == "/jobs?status=queued&x=1"
    who = browser.get("/_mlab/check")
    assert who.status_code == 204
    assert (who.headers["x-mlab-user"], who.headers["x-mlab-role"]) == ("ogretmen1", "teacher")
    assert who.headers["x-mlab-name"].isascii()


def test_a_session_opens_one_app_and_not_the_dashboard(app, logins, authelia) -> None:  # noqa: F811
    browser = at(app, INSIDE)
    enter(browser, logins["print", False], "ogretmen1")
    token = browser.cookies[COOKIE]
    for address, path in ((OTHER.url, "/_mlab/check"), (DASHBOARD, "/api/manage/me")):
        for name in (COOKIE, "mlab_pcs_session"):
            assert at(app, address).get(path, headers={"Cookie": f"{name}={token}"}).status_code == 401
    panel = at(app, DASHBOARD)
    password_sign_in(panel, authelia, "ogretmen1")
    mine = panel.cookies["mlab_pcs_session"]
    assert browser.get("/_mlab/check", headers={"Cookie": f"{COOKIE}={mine}"}).status_code == 401


def test_it_ends_after_an_hour_and_with_the_accounts_other_sessions(app, logins, clock, world) -> None:  # noqa: F811
    browser = at(app, INSIDE)
    enter(browser, logins["print", False], "ogretmen1")
    clock.t += timedelta(minutes=59)
    assert browser.get("/_mlab/check").status_code == 204
    clock.t += timedelta(minutes=2)
    assert browser.get("/_mlab/check").status_code == 401
    enter(browser, logins["print", False], "ogretmen1")
    world.end_other_web_sessions("ogretmen1")   # a new password, or an admin in Sunucu işlemleri
    assert browser.get("/_mlab/check").status_code == 401


def test_students_and_account_admins_stay_out(app, logins) -> None:
    for account in ("26-101", "hesap-yonetici"):
        browser = at(app, INSIDE)
        refused = enter(browser, logins["print", False], account)
        assert refused.headers["location"] == f"{ISSUER}/logout?" + urlencode({"rd": f"{DASHBOARD}/?giris=denied"})
        assert browser.get("/_mlab/check").status_code == 401


def test_a_second_factor_turned_on_is_needed_here_too(app, logins, world, authelia) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    browser = at(app, OUTSIDE)
    asked = enter(browser, logins["print", True], "ogretmen1").headers["location"]
    assert asked.startswith(f"{AUTH}/?") and browser.get("/_mlab/check").status_code == 401
    back = parse_qs(urlparse(asked).query)["next"][0]
    onward = at(app, PANEL).get(back)     # the dashboard's address, once the code is given
    assert onward.headers["location"] == f"{OUTSIDE}/_mlab/start?" + urlencode({"next": "/jobs?status=queued&x=1"})
    enter(browser, logins["print", True], "ogretmen1", amr=("pwd", "otp", "mfa"))
    assert browser.get("/_mlab/check").status_code == 204


def test_who_must_add_a_second_factor_does_it_in_the_dashboard(make, connected, logins) -> None:
    browser = at(make(dataclasses.replace(connected, oidc_mfa="everyone")), INSIDE)
    assert enter(browser, logins["print", False], "ogretmen1").headers["location"] == (
        f"{DASHBOARD}/api/manage/oidc/start?" + urlencode({"next": "/account/"}))
    assert browser.get("/_mlab/check").status_code == 401


def test_signing_out_ends_the_dashboard_too(app, logins, authelia) -> None:  # noqa: F811
    browser, panel = at(app, INSIDE), at(app, DASHBOARD)
    enter(browser, logins["print", False], "ogretmen1")
    password_sign_in(panel, authelia, "ogretmen1")
    assert browser.get("/_mlab/signout", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert browser.get("/_mlab/check").status_code == 204
    out = browser.get("/_mlab/signout")
    assert out.headers["location"] == f"{ISSUER}/logout?" + urlencode({"rd": f"{DASHBOARD}/"})
    assert browser.get("/_mlab/check").status_code == 401 and panel.get("/api/manage/me").status_code == 401
    # And the other way round.
    enter(browser, logins["print", False], "ogretmen1")
    password_sign_in(panel, authelia, "ogretmen1")
    assert panel.post("/api/manage/logout", headers={"X-MLab-Dashboard": "1"}).status_code == 200
    assert browser.get("/_mlab/check").status_code == 401


def test_only_paths_on_the_app_are_returned_to(app, logins) -> None:
    for going in ("https://evil.example/", "//evil.example", "/\\evil.example", "/_mlab/signout"):
        assert enter(at(app, INSIDE), logins["print", False], "ogretmen1", going=going).headers["location"] == "/"


def test_nothing_else_answers_at_an_apps_address(app) -> None:
    for address in (INSIDE, OUTSIDE):
        for path in ("/", "/api/manage/me", "/api/agent/wallpaper", "/healthz", "/api/signin/info"):
            assert at(app, address).get(path).status_code == 404
    for path in ("/_mlab/start", "/_mlab/signout"):
        assert at(app, DASHBOARD).get(path).status_code == 404
    assert at(app, DASHBOARD).get("/_mlab/check").status_code == 401


def test_the_menu_lists_them(app, authelia) -> None:  # noqa: F811
    panel = at(app, DASHBOARD)
    password_sign_in(panel, authelia, "ogretmen1")
    assert panel.get("/api/manage/me").json()["apps"] == [{"id": "print", "title": "3D Baskı"}, {"id": "other", "title": "Diğer"}]
    assert panel.get("/api/manage/connected/print").headers["location"] == f"{INSIDE}/_mlab/start?next=%2F"
    assert at(app, PANEL).get("/api/manage/connected/print").headers["location"] == f"{OUTSIDE}/_mlab/start?next=%2F"
    assert at(app, PANEL).get("/api/manage/connected/other").status_code == 404   # no public address
    assert panel.get("/api/manage/connected/none").status_code == 404
    account_admin = at(app, DASHBOARD)
    password_sign_in(account_admin, authelia, "hesap-yonetici")
    assert account_admin.get("/api/manage/me").json()["apps"] == []


def test_the_settings(connected: Settings) -> None:
    assert connected_apps(f"print|3D Baskı|{INSIDE}/|{OUTSIDE}; other|Diğer|{OTHER.url}|;") == (PRINT, OTHER)
    assert connected_apps("") == () and connected.dashboard_problems() == []
    assert dataclasses.replace(connected, connected=(dataclasses.replace(PRINT, id="3dp"),)).dashboard_problems() == []
    for bad in ((dataclasses.replace(PRINT, id="-print"),), (dataclasses.replace(PRINT, id="Print"),), (dataclasses.replace(PRINT, title=""),), (PRINT, PRINT),
                (dataclasses.replace(PRINT, url="http://print.example.test"),), (dataclasses.replace(PRINT, public_url=PANEL),),
                (dataclasses.replace(PRINT, public_url="https://print.example.org:8444"),)):
        assert "MLAB_PCS_CONNECTED" in " ".join(dataclasses.replace(connected, connected=bad).dashboard_problems()), bad
    assert "MLAB_PCS_CONNECTED" in " ".join(dataclasses.replace(connected, public_url="", public_issuer="").dashboard_problems())
