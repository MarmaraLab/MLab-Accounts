"""The dashboard's public address (ADR 0022), against a fake Authelia. Synthetic accounts."""

import base64
import dataclasses
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.oidc import Oidc, OidcError

from test_manage import clock, world  # noqa: F401 (fixtures)
from test_oidc import ISSUER, FakeAuthelia, authelia, directory, password_settings, password_sign_in  # noqa: F401

PANEL = "https://panel.example.org"
AUTH = "https://auth.example.org"


@pytest.fixture
def both(password_settings: Settings) -> Settings:  # noqa: F811
    return dataclasses.replace(password_settings, public_url=PANEL, public_issuer=AUTH)


class PublicAuthelia(FakeAuthelia):
    """The same Authelia as the proxy in front of it names it: it answers at its inside address."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert f"https://{request.url.netloc.decode()}" == ISSUER, "must not go out to the internet"
        assert request.headers["x-forwarded-host"] == "auth.example.org"
        assert request.headers["x-forwarded-proto"] == "https"
        if auth := request.headers.get("authorization"):
            if auth.startswith("Basic "):
                user, secret = base64.b64decode(auth[6:]).decode().split(":")
                assert user == "mlab-dashboard-public"
                request.headers["authorization"] = "Basic " + base64.b64encode(f"mlab-dashboard:{secret}".encode()).decode()
        answer = super().handle(request)
        return httpx.Response(answer.status_code, content=answer.content.replace(ISSUER.encode(), AUTH.encode()),
                              headers={"content-type": "application/json"})


@pytest.fixture
def outside(both: Settings) -> PublicAuthelia:
    a = PublicAuthelia()
    a.tamper = {"iss": AUTH, "aud": ["mlab-dashboard-public"]}
    return a


@pytest.fixture
def app(both, world, auth, directory, clock, authelia, outside):  # noqa: F811
    return create_app(both, world, auth, now=clock, directory=directory,
                      oidc=Oidc(both, transport=httpx.MockTransport(authelia.handle)),
                      public_oidc=Oidc(both.public_side(), transport=httpx.MockTransport(outside.handle)))


@pytest.fixture
def panel(app) -> TestClient:
    return TestClient(app, base_url=PANEL, follow_redirects=False)


def test_signing_in_from_outside_stays_on_the_public_names(panel: TestClient, outside: PublicAuthelia) -> None:
    start = panel.get("/api/manage/oidc/start")
    location = urlparse(start.headers["location"])
    q = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}" == AUTH
    assert q["redirect_uri"] == [f"{PANEL}/api/manage/oidc/callback"] and q["client_id"] == ["mlab-dashboard-public"]

    done = password_sign_in(panel, outside, "ogretmen1", amr=("pwd", "otp", "mfa"))
    assert done.headers["location"] == "/accounts/"
    assert panel.get("/api/manage/me").json()["account"] == "ogretmen1"
    assert panel.get("/api/manage/app").json() == {"origins": [AUTH]}
    assert panel.post("/api/manage/logout").json()["signout"] == f"{AUTH}/logout?" + urlencode({"rd": f"{PANEL}/"})


def test_a_second_factor_turned_on_is_needed_outside_too(panel: TestClient, outside: PublicAuthelia, world) -> None:  # noqa: F811
    assert password_sign_in(panel, outside, "ogretmen1", amr=("pwd",)).headers["location"] == "/accounts/"
    panel.cookies.clear()
    world.set_second_factor("ogretmen1", True)
    refused = password_sign_in(panel, outside, "ogretmen1", amr=("pwd",))
    assert refused.headers["location"] == f"{AUTH}/?" + urlencode({"kod": "1", "next": "/accounts/"})
    assert panel.get("/api/manage/me").status_code == 401


def test_someone_authelia_refuses_can_try_another_account(panel: TestClient) -> None:
    back = panel.get("/api/manage/oidc/callback", params={"error": "access_denied", "state": "x"})
    assert back.headers["location"] == f"{AUTH}/logout?" + urlencode({"rd": f"{PANEL}/?giris=denied"})


def test_the_public_address_has_no_windows_sign_in_and_no_agents(panel: TestClient) -> None:
    for host in ("panel.example.org", "PANEL.example.org", "panel.example.org:443"):
        login = panel.get("/api/manage/login", headers={"Host": host, "Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"})
        assert login.status_code == 401 and login.json()["password"] is True
        assert login.json()["school"] == "https://pcs.example.test:8443"   # from the settings, not the request (ADR 0036)
        assert "www-authenticate" not in login.headers and "set-cookie" not in login.headers
        for path in ("/api/agent/wallpaper", "/api/agent/apps/" + "0" * 64, "/healthz"):
            assert panel.get(path, headers={"Host": host}).status_code == 404
        assert panel.post("/api/agent/checkin", json={}, headers={"Host": host}).status_code == 404


def test_the_inside_address_is_as_before(app, authelia: FakeAuthelia) -> None:  # noqa: F811
    inside = TestClient(app, base_url="https://pcs.example.test:8443", follow_redirects=False)
    assert password_sign_in(inside, authelia, "ogretmen1").headers["location"] == "/accounts/"
    assert inside.post("/api/manage/logout").json()["signout"].startswith(f"{ISSUER}/logout?")
    assert inside.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"}).status_code == 200
    assert inside.post("/api/agent/checkin", json={}).status_code == 401  # asks for a ticket: it's there
    inside.cookies.clear()
    assert "school" not in inside.get("/api/manage/login").json()


def test_a_sign_in_started_inside_cant_finish_outside(app, authelia: FakeAuthelia) -> None:  # noqa: F811
    client = TestClient(app, base_url="https://pcs.example.test:8443", follow_redirects=False)
    start = client.get("/api/manage/oidc/start").headers
    code = authelia.authorize(start["location"], "ogretmen1", ["pwd"])
    state = parse_qs(urlparse(start["location"]).query)["state"][0]
    done = client.get("/api/manage/oidc/callback", params={"code": code, "state": state},
                      headers={"Host": "panel.example.org", "Cookie": start["set-cookie"].split(";")[0]})
    assert done.headers["location"] == "/?giris=failed"


def test_only_authelias_own_addresses_are_asked(both: Settings) -> None:
    oidc = Oidc(both.public_side())
    assert oidc._inside(f"{AUTH}/jwks.json")[0] == f"{ISSUER}/jwks.json"
    for other in ("https://evil.example/jwks.json", f"{AUTH}.evil.example/jwks.json"):
        with pytest.raises(OidcError):
            oidc._inside(other)


def test_the_settings_are_checked(both: Settings) -> None:
    assert both.dashboard_problems() == []
    for change in ({"public_url": ""}, {"public_issuer": ""}, {"public_url": "http://panel.example.org"},
                   {"public_url": "https://panel.example.org:8443"}, {"public_issuer": "https://auth.example.org/x"},
                   {"public_url": "https://panel.example.org", "dashboard_url": "https://panel.example.org"},
                   {"oidc_issuer": ""}):
        assert "MLAB_PCS_PUBLIC" in " ".join(dataclasses.replace(both, **change).dashboard_problems()), change
    without = dataclasses.replace(both, public_url="", public_issuer="")
    assert without.dashboard_problems() == [] and not without.is_public("") and not without.is_public(None)
