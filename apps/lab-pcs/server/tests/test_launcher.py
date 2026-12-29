"""The start page (ADR 0037): the apps an account may open, at an address of its own. Synthetic accounts."""

import dataclasses
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.config import Settings, connected_apps
from mlab_pcs.connected import CALLBACK
from mlab_pcs.oidc import Oidc

from conftest import T0
from browser import journey
from test_connected import DASHBOARD, INSIDE, OTHER, OUTSIDE, PRINT, AppAuthelia, at, enter
from test_manage import clock, world  # noqa: F401 (fixtures)
from test_oidc import FakeAuthelia, authelia, directory, password_settings, password_sign_in  # noqa: F401
from test_public import AUTH, PANEL

HOME = "https://example.org"
START = "/api/manage/start-page"
WRITE = {"X-MLab-Dashboard": "1"}


def through(path: str) -> str:
    return f"{PANEL}/api/manage/oidc/start?" + urlencode({"next": path})


@pytest.fixture
def started(password_settings: Settings, tmp_path: Path) -> Settings:  # noqa: F811
    pages = tmp_path / "out"
    for page, text in (("", "panel"), ("ana/", "start"), ("rooms/", "rooms"), ("_next/static/", "asset")):
        (pages / page).mkdir(parents=True, exist_ok=True)
        (pages / page / "index.html").write_text(text)
    return dataclasses.replace(password_settings, public_url=PANEL, public_issuer=AUTH, home_url=HOME, dashboard_dir=str(pages),
                               connected=(dataclasses.replace(PRINT, icon="printer"), OTHER), files_dir=str(tmp_path / "shared"))


@pytest.fixture
def outside() -> dict[str, AppAuthelia]:
    return {name: AppAuthelia(f"mlab-dashboard-{name}", AUTH) for name in ("home", "public")}


@pytest.fixture
def door() -> AppAuthelia:
    return AppAuthelia("mlab-app-print-public", AUTH)


@pytest.fixture
def make(world, auth, directory, clock, authelia, outside, door):  # noqa: F811
    def build(s: Settings, **extra):
        def client(side: Settings, fake: FakeAuthelia, **more) -> Oidc:
            return Oidc(side, transport=httpx.MockTransport(fake.handle), **more)
        app = create_app(s, world, auth, now=clock, directory=directory, oidc=client(s, authelia),
                         public_oidc=client(s.public_side(), outside["public"]), home_oidc=client(s.home_side(), outside["home"]),
                         app_sign_ins={("print", True): client(s.app_side(PRINT, True), door, callback=CALLBACK)}, **extra)
        app.state.fakes = {"mlab-dashboard": authelia, door.client: door} | {f.client: f for f in outside.values()}
        return app
    return build


@pytest.fixture
def app(make, started):
    return make(started)


@pytest.fixture
def home(app) -> TestClient:
    return at(app, HOME)


def test_signing_in_there_and_what_it_lists(home, outside) -> None:
    login = home.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"})
    assert login.status_code == 401 and "www-authenticate" not in login.headers     # no Windows sign-in from outside
    assert login.json()["password"] is True and login.json()["school"] == DASHBOARD
    q = parse_qs(urlparse(journey(home, "/api/manage/oidc/start").headers["location"]).query)
    assert q["redirect_uri"] == [f"{HOME}/api/manage/oidc/callback"] and q["client_id"] == ["mlab-dashboard-home"]

    done = password_sign_in(home, outside["home"], "ogretmen1", next_path="/")
    assert done.headers["location"] == "/"
    cookie = next(c for c in done.headers.get_list("set-cookie") if c.startswith("mlab_pcs_session="))
    assert "domain" not in cookie.lower() and "samesite=lax" in cookie.lower()   # for this one host
    assert home.get(START).json() == {
        "apps": [{"id": "panel", "title": "Panel", "icon": "layout-dashboard", "url": through("/")},
                 {"id": "files", "title": "Dosyalar", "icon": "folder", "url": through("/files/")},
                 {"id": "print", "title": "3D Baskı", "icon": "printer", "url": f"{OUTSIDE}/_mlab/start?next=%2F"}],
        "pins": [], "account": through("/account/")}     # "other" has no public address


def test_inside_its_a_page_of_the_dashboard_with_the_windows_sign_in(app) -> None:
    inside = at(app, DASHBOARD)
    assert inside.get("/ana/").text == "start" and inside.get("/").text == "panel"
    assert inside.get(START).status_code == 401
    assert inside.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"}).status_code == 200
    page = inside.get(START).json()
    assert [(a["id"], a["url"]) for a in page["apps"]] == [("panel", "/"), ("files", "/files/"),
                                                          ("print", f"{INSIDE}/_mlab/start?next=%2F"),
                                                          ("other", f"{OTHER.url}/_mlab/start?next=%2F")]
    assert page["account"] == "/account/"


@pytest.mark.parametrize("account", ["ogretmen1", "bt-yonetici", "hesap-yonetici"])
def test_what_is_listed_lets_them_in_and_nothing_else_does(app, home, outside, door, account) -> None:
    password_sign_in(home, outside["home"], account)
    listed = {a["id"] for a in home.get(START).json()["apps"]}
    panel, print_app = at(app, PANEL), at(app, OUTSIDE)
    password_sign_in(panel, outside["public"], account)
    enter(print_app, account)
    opens = {"panel": panel.get("/api/manage/me"), "files": panel.get("/api/manage/files"), "print": print_app.get("/_mlab/check")}
    assert listed == {name for name, answer in opens.items() if answer.status_code < 300}


def test_students_dont_get_in(home, outside) -> None:
    refused = password_sign_in(home, outside["home"], "25-1409")
    # Authelia returns only to the dashboard's address, which sends them on.
    assert refused.headers["location"] == f"{AUTH}/logout?" + urlencode({"rd": f"{PANEL}{START}/return?giris=denied"})
    assert home.get(START).status_code == 401
    by_policy = home.get("/api/manage/oidc/callback", params={"error": "access_denied", "state": "x"})
    assert by_policy.headers["location"] == refused.headers["location"]


def test_the_way_back_from_authelia_leads_nowhere_else(app, home, started, make) -> None:
    panel = at(app, PANEL)
    for query, to in (("giris=denied", "/?giris=denied"), ("out", "/"), ("", "/api/manage/oidc/start?next=%2F"),
                      ("giris=//evil.example", "/?giris=failed"), ("next=https://evil.example", "/api/manage/oidc/start?next=%2F")):
        assert panel.get(f"{START}/return?{query}").headers["location"] == HOME + to
    assert home.get(f"{START}/return").status_code == 404
    assert at(make(dataclasses.replace(started, home_url="")), PANEL).get(f"{START}/return").status_code == 404


def test_the_code_is_asked_for_there_too(home, outside, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    refused = password_sign_in(home, outside["home"], "ogretmen1")
    assert refused.headers["location"] == f"{AUTH}/?" + urlencode({"kod": "1", "next": f"{START}/return?next=%2Faccounts%2F"})
    assert home.get(START).status_code == 401
    password_sign_in(home, outside["home"], "ogretmen1", amr=("pwd", "otp", "mfa"))
    assert home.get(START).status_code == 200


def test_whoever_must_add_a_code_does_it_in_the_dashboard(make, started, outside) -> None:
    home = at(make(dataclasses.replace(started, oidc_mfa="everyone"), second_factor=object()), HOME)
    assert password_sign_in(home, outside["home"], "ogretmen1").headers["location"] == "/account/"
    assert home.get(f"{PANEL}/api/manage/me").json()["mustAddSecondFactor"] is True
    assert home.get(START).status_code == 401


def test_a_session_there_doesnt_open_the_dashboard_nor_the_other_way_round(app, home, outside) -> None:
    password_sign_in(home, outside["home"], "ogretmen1")
    panel = at(app, PANEL)
    password_sign_in(panel, outside["public"], "ogretmen1")
    for browser, address, path in ((home, PANEL, "/api/manage/me"), (home, DASHBOARD, START), (panel, HOME, START)):
        cookie = {"Cookie": f"mlab_pcs_session={browser.cookies['mlab_pcs_session']}"}
        assert at(app, address).get(path, headers=cookie).status_code == 401


def test_signing_out_ends_both(app, home, outside) -> None:
    panel = at(app, PANEL)
    for leaving, staying, rd in ((home, panel, f"{PANEL}{START}/return?out"), (panel, home, f"{PANEL}/")):
        password_sign_in(home, outside["home"], "ogretmen1")
        password_sign_in(panel, outside["public"], "ogretmen1")
        assert leaving.post("/api/manage/logout").json()["signout"] == f"{AUTH}/logout?" + urlencode({"rd": rd})
        assert staying.get("/api/manage/me").status_code == 401


def test_pins_are_the_accounts_own_and_follow_it(app, home, outside, world, clock) -> None:  # noqa: F811
    password_sign_in(home, outside["home"], "ogretmen1")
    assert home.put(f"{START}/pins", json={"pins": ["print"]}).status_code == 403    # another site's form
    assert home.put(f"{START}/pins", json={"pins": ["print", "panel"]}, headers=WRITE).json()["pins"] == ["print", "panel"]
    for bad in (None, "print", [1], ["print", "print"], ["none"], ["other"]):       # "other" can't be opened from here
        assert home.put(f"{START}/pins", json={"pins": bad}, headers=WRITE).status_code == 400, bad
    inside = at(app, DASHBOARD)
    inside.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"})
    assert inside.get(START).json()["pins"] == ["print", "panel"]
    colleague = at(app, DASHBOARD)
    colleague.get("/api/manage/login", headers={"Authorization": "Negotiate bt-yonetici@AD.MLAB.TEST"})
    assert colleague.get(START).json()["pins"] == []

    world.change_account("c0", T0 - timedelta(days=1), "ogretmen1", None)            # the name's holder before them
    assert world.pins("ogretmen1") == ["print", "panel"]
    world.change_account("c1", clock() + timedelta(days=1), "OGRETMEN1", "yeni.ad")
    assert (world.pins("ogretmen1"), world.pins("yeni.ad")) == ([], ["print", "panel"])
    world.change_account("c2", clock() + timedelta(days=2), "yeni.ad", None)
    assert world.pinners() == set()


def test_a_pinned_app_thats_gone_isnt_shown(make, started, outside, world) -> None:  # noqa: F811
    world.set_pins("ogretmen1", ["print", "panel"], T0)
    home = at(make(dataclasses.replace(started, connected=())), HOME)
    password_sign_in(home, outside["home"], "ogretmen1")
    assert home.get(START).json()["pins"] == ["panel"]


def test_pins_go_when_someone_no_longer_works_here(make, started, world, directory) -> None:  # noqa: F811
    for account in ("Ogretmen1", "bt-yonetici", "25-1409", "ayrilan"):
        world.set_pins(account, ["panel"], T0)
    directory.people["bt-yonetici"] = dataclasses.replace(directory.people["bt-yonetici"], active=False)
    with TestClient(make(started), base_url=DASHBOARD):
        for _ in range(200):
            if world.pinners() == {"ogretmen1"}:
                break
            __import__("time").sleep(0.01)
    assert world.pinners() == {"ogretmen1"}


def test_nothing_but_the_page_is_at_its_address(app, home) -> None:
    assert home.get("/").text == "start" and home.get("/_next/static/index.html").text == "asset"
    assert "frame-ancestors 'none'" in home.get("/").headers["content-security-policy"]
    for path in ("/rooms/", "/index.html", "/api/manage/pcs", "/api/manage/files", "/api/manage/account", "/api/manage/connected/none",
                 "/api/accounts/students", "/api/agent/wallpaper", "/api/signin/info", "/healthz", "/f/x/y", "/_mlab/check",
                 f"{HOME}//rooms/", "/_next/static/../../rooms/", "/_next/static/%2e%2e/%2e%2e/rooms/index.html"):
        assert home.get(path).status_code == 404, path


def test_its_off_by_default(make, started, authelia) -> None:  # noqa: F811
    assert Settings().home_url == "" and not Settings().is_home("") and not Settings().is_home(None)
    off = make(dataclasses.replace(started, home_url=""))
    inside = at(off, DASHBOARD)
    password_sign_in(inside, authelia, "ogretmen1")
    assert inside.get(START).status_code == 404
    assert inside.put(f"{START}/pins", json={"pins": []}, headers=WRITE).status_code == 404


def test_the_settings(started) -> None:
    assert started.dashboard_problems() == []
    for change in ({"home_url": "http://example.org"}, {"home_url": "https://example.org:8443"}, {"home_url": PANEL},
                   {"home_url": AUTH}, {"public_url": "", "public_issuer": "", "connected": ()}):
        assert "MLAB_PCS_HOME_URL" in " ".join(dataclasses.replace(started, **change).dashboard_problems()), change
    assert connected_apps(f"print|3D Baskı|{INSIDE}|{OUTSIDE}|printer;") == (dataclasses.replace(PRINT, icon="printer"),)
    for bad in ({"icon": "Printer!"}, {"id": "panel"}, {"public_url": HOME}):
        assert "MLAB_PCS_CONNECTED" in " ".join(
            dataclasses.replace(started, connected=(dataclasses.replace(PRINT, **bad),)).dashboard_problems()), bad
