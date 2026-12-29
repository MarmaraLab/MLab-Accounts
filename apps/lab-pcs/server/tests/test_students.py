"""Students in connected apps and on the start page (ADR 0038), against a fake Authelia. Synthetic accounts."""

import dataclasses
from datetime import timedelta
from urllib.parse import urlencode

import httpx2 as httpx
import pytest

from mlab_pcs.app import create_app
from mlab_pcs.config import ConnectedApp, Settings, connected_apps
from mlab_pcs.connected import CALLBACK, COOKIE
from mlab_pcs.devices import Devices
from mlab_pcs.oidc import Oidc
from mlab_pcs.staff import Person, in_ou

from conftest import T0
from test_connected import DASHBOARD, AppAuthelia, at, enter
from test_launcher import HOME, START, WRITE
from test_manage import clock, world  # noqa: F401 (fixtures)
from test_oidc import ISSUER, authelia, directory, password_settings, password_sign_in  # noqa: F401
from test_passwords import FakePasswords
from test_public import AUTH, PANEL

CLUBS = ConnectedApp("clubs", "Kulüpler", "https://clubs.example.test:8444", "https://clubs.example.org", "users", "everywhere")
LAB = ConnectedApp("lab", "Sınıf", "https://lab.example.test:8444", "https://lab.example.org", "", "inside")
PRINT = ConnectedApp("print", "3D Baskı", "https://print.example.test:8444", "https://print.example.org")
APPS = {a.id: a for a in (CLUBS, LAB, PRINT)}


def fakes() -> dict[tuple[str, bool], AppAuthelia]:
    return {(a, public): AppAuthelia(f"mlab-app-{a}" + ("-public" if public else ""), AUTH if public else ISSUER)
            for a in APPS for public in (False, True)}


@pytest.fixture
def settings_(password_settings: Settings, tmp_path) -> Settings:  # noqa: F811
    return dataclasses.replace(password_settings, public_url=PANEL, public_issuer=AUTH, home_url=HOME, connected=tuple(APPS.values()),
                               files_dir=str(tmp_path / "shared"), files_url="https://files.example.org")


@pytest.fixture
def logins() -> dict:
    return {**fakes(), "home": AppAuthelia("mlab-dashboard-home", AUTH), "public": AppAuthelia("mlab-dashboard-public", AUTH)}


@pytest.fixture
def make(world, auth, directory, clock, authelia, logins):  # noqa: F811
    directory.people["1409"] = Person("1409", "Ayşe Örnek", student=True)
    directory.people["misafir"] = Person("misafir", "Misafir")     # neither staff nor in the students' OU

    def build(s: Settings, **more):
        def client(side: Settings, fake, **k) -> Oidc:
            return Oidc(side, transport=httpx.MockTransport(fake.handle), **k)
        app = create_app(s, world, auth, now=clock, directory=directory, oidc=client(s, authelia),
                          public_oidc=client(s.public_side(), logins["public"]), home_oidc=client(s.home_side(), logins["home"]),
                          app_sign_ins={key: client(s.app_side(APPS[key[0]], key[1]), logins[key], callback=CALLBACK) for key in fakes()},
                          **more)
        app.state.fakes = {"mlab-dashboard": authelia} | {f.client: f for f in logins.values()}
        return app
    return build


@pytest.fixture
def app(make, settings_):
    return make(settings_)


def address(a: ConnectedApp, public: bool) -> str:
    return a.public_url if public else a.url


@pytest.mark.parametrize(("name", "public", "allowed"), [("clubs", False, True), ("clubs", True, True), ("lab", False, True),
                                                         ("lab", True, False), ("print", False, False), ("print", True, False)])
def test_a_student_gets_in_where_the_app_lets_them(app, logins, name, public, allowed) -> None:
    browser = at(app, address(APPS[name], public))
    done = enter(browser, "1409", going="/")
    check = browser.get("/_mlab/check")
    if allowed:
        assert done.headers["location"] == "/" and check.status_code == 204
        assert (check.headers["x-mlab-user"], check.headers["x-mlab-role"]) == ("1409", "student")
    else:
        panel, issuer = (PANEL, AUTH) if public else (DASHBOARD, ISSUER)
        # Outside they sign in at the start page, which has other apps for them; inside at the app.
        assert done.headers["location"] == ("/?giris=app" if public else f"{issuer}/logout?" + urlencode({"rd": f"{panel}/?giris=denied"}))
        assert check.status_code == 401


def test_staff_are_as_before_there(app, logins, world) -> None:  # noqa: F811
    for account, role in (("ogretmen1", "teacher"), ("bt-yonetici", "admin")):
        browser = at(app, CLUBS.public_url)
        enter(browser, account)
        assert browser.get("/_mlab/check").headers["x-mlab-role"] == role
    world.set_second_factor("ogretmen1", True)
    browser = at(app, CLUBS.url)
    assert "kod=1" in enter(browser, "ogretmen1").headers["location"]
    for account in ("hesap-yonetici", "misafir", "yok"):
        browser = at(app, CLUBS.url)
        assert "denied" in enter(browser, account).headers["location"]
        assert browser.get("/_mlab/check").status_code == 401


def test_required_second_factors_are_for_staff(make, settings_, logins) -> None:
    app = make(dataclasses.replace(settings_, oidc_mfa="everyone"), second_factor=object())
    student, teacher = at(app, CLUBS.url), at(app, CLUBS.url)
    assert enter(student, "1409", going="/").headers["location"] == "/"
    assert "/account/" in enter(teacher, "ogretmen1").headers["location"].replace("%2F", "/")


def test_someone_in_the_students_ou_who_is_staff_is_staff(app, logins, directory, world) -> None:  # noqa: F811
    directory.people["1409"] = Person("1409", "A", "teacher", student=True)
    world.set_second_factor("1409", True)
    assert "kod=1" in enter(at(app, CLUBS.url), "1409").headers["location"]


def test_a_students_session_opens_nothing_else(app, logins, authelia) -> None:  # noqa: F811
    browser = at(app, LAB.url)
    enter(browser, "1409")
    token = browser.cookies[COOKIE]
    everywhere = [(LAB.public_url, "/_mlab/check"), (PRINT.url, "/_mlab/check"), (CLUBS.url, "/_mlab/check"),
                  (DASHBOARD, "/api/manage/me"), (PANEL, "/api/manage/me"), (HOME, START), (DASHBOARD, "/api/accounts/students")]
    for where, path in everywhere:
        for name in (COOKIE, "mlab_pcs_session"):
            assert at(app, where).get(path, headers={"Cookie": f"{name}={token}"}).status_code == 401, where
    panel = at(app, DASHBOARD)
    assert "denied" in password_sign_in(panel, authelia, "1409").headers["location"]
    outside = at(app, PANEL)
    assert "denied" in password_sign_in(outside, logins["public"], "1409").headers["location"]
    assert panel.get("/api/manage/me").status_code == outside.get("/api/manage/me").status_code == 401


def test_the_database_has_no_student_on_the_dashboard(world) -> None:  # noqa: F811
    devices = Devices(world, None, lambda: T0)
    student = Person("1409", "A", "student", student=True)
    with pytest.raises(ValueError):
        devices.open(student, "", password=True)
    token, session = devices.open(student, "clubs", password=True)
    assert devices.session(token, "clubs") and not devices.session(token, "") and devices.hand_on(session.device, "") is None


def test_changing_the_setting_counts_for_open_sessions(make, settings_, logins) -> None:
    browser = at(make(settings_), CLUBS.public_url)
    enter(browser, "1409")
    token = browser.cookies[COOKIE]
    closed = make(dataclasses.replace(settings_, connected=(dataclasses.replace(CLUBS, students="inside"), LAB, PRINT)))
    assert at(closed, CLUBS.public_url).get("/_mlab/check", headers={"Cookie": f"{COOKIE}={token}"}).status_code == 401
    assert at(closed, CLUBS.url).get("/_mlab/check", headers={"Cookie": f"{COOKIE}={token}"}).status_code == 204


def test_signing_out_leads_back_to_the_app(app, logins) -> None:
    for where, public, panel in ((CLUBS.url, False, DASHBOARD), (CLUBS.public_url, True, PANEL)):
        browser = at(app, where)
        enter(browser, "1409")
        out = browser.get("/_mlab/signout").headers["location"]
        assert out.endswith(urlencode({"rd": f"{panel}/api/manage/connected/clubs"}))
        assert at(app, panel).get("/api/manage/connected/clubs").headers["location"].startswith(where)
        assert browser.get("/_mlab/check").status_code == 401
    staff_only = at(app, PRINT.url)
    enter(staff_only, "ogretmen1")
    assert staff_only.get("/_mlab/signout").headers["location"].endswith(urlencode({"rd": f"{DASHBOARD}/"}))


@pytest.mark.parametrize("change", [{"active": False}, {"must_change": True}])
def test_a_disabled_student_or_one_with_a_temporary_password_stays_out(app, logins, directory, change) -> None:  # noqa: F811
    directory.people["1409"] = dataclasses.replace(directory.people["1409"], **change)
    browser = at(app, CLUBS.url)
    assert "denied" in enter(browser, "1409").headers["location"]


def test_disabling_a_student_ends_their_sessions_at_once(make, settings_, logins, directory) -> None:  # noqa: F811
    def registry(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"changes": []} if "changes" in request.url.path else {"ok": True})
    app = make(dataclasses.replace(settings_, registry_url="http://127.0.0.1:8450", registry_token="r" * 40),
               registry_transport=httpx.MockTransport(registry))
    browser, friend, teacher = at(app, CLUBS.url), at(app, CLUBS.url), at(app, CLUBS.url)
    directory.people["663"] = Person("663", "Can Deneme", student=True)
    enter(browser, "1409")
    enter(friend, "663")
    enter(teacher, "ogretmen1")
    directory.people["1409"] = dataclasses.replace(directory.people["1409"], active=False)
    office = at(app, DASHBOARD)
    office.get("/api/manage/login", headers={"Authorization": "Negotiate bt-yonetici@AD.MLAB.TEST"})
    assert office.patch("/api/accounts/students/1409", json={"active": False}, headers=WRITE).status_code == 200
    assert [b.get("/_mlab/check").status_code for b in (browser, friend, teacher)] == [401, 204, 204]


def test_a_renamed_or_deleted_student_is_out_everywhere(app, logins, world, clock) -> None:  # noqa: F811
    for n, new in enumerate(("1500", None)):
        browser, home = at(app, CLUBS.url), at(app, HOME)
        enter(browser, "1409")
        password_sign_in(home, logins["home"], "1409", next_path="/")
        world.change_account(f"old{n}", clock() - timedelta(minutes=1), "1409", new)   # the number's holder before them
        assert browser.get("/_mlab/check").status_code == 204
        world.log_change(clock(), "1409", "own password changed", "")
        world.change_account(f"c{n}", clock() + timedelta(seconds=1), "1409", new)
        assert browser.get("/_mlab/check").status_code == 401 and home.get(START).status_code == 401
        assert {c.by for c in world.changes() if c.action == "own password changed"} == ({"1500"} if new else set())
        world.change_account(f"x{n}", clock() + timedelta(seconds=1), "1500", None)


def test_the_start_page_lists_only_what_students_may_open(app, logins, world, directory) -> None:  # noqa: F811
    home = at(app, HOME)
    assert password_sign_in(home, logins["home"], "1409", next_path="/").headers["location"] == "/"
    page = home.get(START).json()
    assert page == {"apps": [{"id": "clubs", "title": "Kulüpler", "icon": "users", "url": f"{CLUBS.public_url}/_mlab/start?next=%2F"}],
                    "pins": [], "account": None}
    assert home.put(f"{START}/pins", json={"pins": ["clubs"]}, headers=WRITE).json()["pins"] == ["clubs"]
    for hidden in ("panel", "print", "lab", "files"):
        assert home.put(f"{START}/pins", json={"pins": [hidden]}, headers=WRITE).status_code == 400
    me = home.get("/api/manage/me").json()
    assert (me["account"], me["role"], me["apps"], me["screens"], me["accounts"]) == ("1409", "student", [], False, {"on": False, "admin": False})
    world.set_photo("ogretmen1", b"x", T0)
    assert home.get("/api/manage/photos/ogretmen1").status_code == 403
    for path in ("/api/manage/pcs", "/api/manage/files", "/api/manage/account", "/api/accounts/students", "/rooms/"):
        assert home.get(path).status_code == 404, path
    token = home.cookies["mlab_pcs_session"]
    for where in (PANEL, DASHBOARD):
        assert at(app, where).get("/api/manage/me", headers={"Cookie": f"mlab_pcs_session={token}"}).status_code == 401


def test_without_an_app_for_them_outside_theres_no_start_page(make, settings_, logins) -> None:
    home = at(make(dataclasses.replace(settings_, connected=(LAB, PRINT))), HOME)
    assert "denied" in password_sign_in(home, logins["home"], "1409").headers["location"]


def test_a_slips_password_is_replaced_outside_only_with_an_app_there(make, settings_, directory, monkeypatch) -> None:  # noqa: F811
    from mlab_pcs import manage
    monkeypatch.setattr(manage, "WRONG_PASSWORD_SECONDS", 0.0)
    directory.people["1409"] = dataclasses.replace(directory.people["1409"], must_change=True)
    for connected, inside, outside in (((CLUBS,), 200, 200), ((LAB,), 200, 403)):
        for where, status in (("https://auth.example.test:9091", inside), (AUTH, outside)):
            domain = FakePasswords()
            domain.now["1409"] = "slip-1234"
            page = at(make(dataclasses.replace(settings_, connected=connected), passwords=domain), where)
            answer = page.post("/api/signin/password", json={"username": "1409", "password": "slip-1234", "new": "yeni-parola"}, headers=WRITE)
            assert answer.status_code == status, (where, answer.text)
            assert domain.now["1409"] == ("yeni-parola" if status == 200 else "slip-1234")


def test_the_settings(settings_) -> None:
    assert connected_apps(f"clubs|Kulüpler|{CLUBS.url}|{CLUBS.public_url}|users|everywhere;lab|Sınıf|{LAB.url}|{LAB.public_url}||inside;"
                          f"print|3D Baskı|{PRINT.url}|{PRINT.public_url}|") == (CLUBS, LAB, PRINT)
    assert settings_.dashboard_problems() == []
    for students in ("yes", "Inside", "outside"):
        bad = dataclasses.replace(settings_, connected=(dataclasses.replace(PRINT, students=students),))
        assert "MLAB_PCS_CONNECTED" in " ".join(bad.dashboard_problems())
    assert "MLAB_PCS_STUDENTS_OU" in " ".join(dataclasses.replace(settings_, students_ou="Students").dashboard_problems())


def test_who_is_in_the_students_ou() -> None:
    ou, base = "OU=Students,OU=MLab", "DC=ad,DC=example,DC=test"
    assert in_ou("CN=1409,OU=students,OU=MLab,DC=ad,DC=example,DC=test", ou, base)
    for dn in ("CN=a.b,OU=Staff,OU=MLab,DC=ad,DC=example,DC=test", "CN=x,CN=Users,DC=ad,DC=example,DC=test",
               "CN=x,OU=NotStudents,OU=MLab,DC=ad,DC=example,DC=test", "OU=Students,OU=MLab,DC=ad,DC=example,DC=test"):
        assert not in_ou(dn, ou, base), dn
