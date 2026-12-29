"""Staying signed in, trusted devices and the code asked for again (ADR 0039). Synthetic accounts."""

import dataclasses
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.db import STRONG, parse_iso
from mlab_pcs.devices import CHECK, COOKIE_AGE, GRACE, LATE, RETRY, WORKDAY, Devices, label
from mlab_pcs.manage import COOKIE
from mlab_pcs.secondfactor import SecondFactor
from mlab_pcs.staff import Person

from browser import journey
from conftest import T0
from test_account import code_of, page  # noqa: F401 (fixtures)
from test_connected import DASHBOARD, at
from test_launcher import HOME, START
from test_manage import WRITE, clock, sign_in, world  # noqa: F401 (fixtures)
from test_oidc import authelia, directory, password_settings  # noqa: F401
from test_passwords import FakePasswords
from test_public import AUTH, PANEL
from test_students import CLUBS, LAB, PRINT, logins, make, settings_  # noqa: F401

DEVICES, CODE = "/api/manage/account/devices", ("pwd", "otp", "mfa")
FIREFOX = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"}


@pytest.fixture
def app(make, settings_, page):  # noqa: F811
    s = dataclasses.replace(settings_, oidc_notice_file=str(page.notice))
    app = make(s, passwords=FakePasswords(), second_factor=SecondFactor(s, transport=httpx.MockTransport(page.handle)))
    app.state.settings = s
    return app


@pytest.fixture
def devices(world, directory, clock) -> Devices:  # noqa: F811
    return Devices(world, directory, clock)


def come_in(app, account="ogretmen1", keep=False, address=DASHBOARD, **more) -> TestClient:  # noqa: F811
    browser = at(app, address)
    browser.headers.update(WRITE)
    done = journey(browser, "/api/manage/oidc/start?next=/", account, keep=keep, **more)
    assert done.headers["location"] == "/", done.headers["location"]
    return browser


def me(browser: TestClient) -> int:
    return browser.get("/api/manage/me").status_code


# --- How long -----------------------------------------------------------------------------------

def test_a_kept_device_stays_for_thirty_days_from_its_last_use(app, clock) -> None:  # noqa: F811
    browser = at(app, DASHBOARD)
    done = journey(browser, "/api/manage/oidc/start?next=/", "ogretmen1", keep=True)
    assert f"Max-Age={COOKIE_AGE}" in next(c for c in done.headers.get_list("set-cookie") if c.startswith(COOKIE))
    for _ in range(3):
        clock.t += timedelta(days=29)
        assert me(browser) == 200
    clock.t += timedelta(days=30)
    assert me(browser) == 401


def test_otherwise_its_a_working_day_however_busy(app, clock) -> None:  # noqa: F811
    browser = come_in(app)
    for _ in range(11):
        clock.t += timedelta(hours=1)
        assert me(browser) == 200
    clock.t = T0 + WORKDAY
    assert me(browser) == 401


def test_the_cookie_goes_with_the_browser_unless_kept(app) -> None:
    for keep, kept in ((None, False), (False, False), (True, True)):
        for start, name in (("/api/manage/oidc/start?next=/", COOKIE), (f"{PRINT.url}/_mlab/start", "__Host-mlab_app=")):
            browser = at(app, DASHBOARD)
            done = journey(browser, start, "ogretmen1", keep=keep)
            cookie = next(c for c in done.headers.get_list("set-cookie") if c.startswith(name))
            assert ("Max-Age" in cookie) is kept, (keep, start)


def test_no_code_on_a_kept_device_until_it_signs_out(app, clock, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    browser = at(app, HOME)
    # The box is ticked before the code is asked for: the choice comes back with them.
    sent = journey(browser, f"{PRINT.public_url}/_mlab/start?next=/jobs", "ogretmen1", keep=True).headers["location"]
    q = parse_qs(urlparse(sent).query)
    assert sent.startswith(f"{AUTH}/?kod=1") and q["k"]
    back = f"{PANEL}/api/manage/oidc/start?" + str(httpx.QueryParams(next=q["next"][0], k=q["k"][0]))
    assert journey(browser, back, "ogretmen1", CODE).headers["location"] == "/jobs"
    clock.t += timedelta(days=25)
    assert browser.get(f"{PRINT.public_url}/_mlab/check").status_code == 204
    assert journey(browser, f"{CLUBS.public_url}/_mlab/start").headers["location"] == "/"     # nor in another app
    browser.post(f"{HOME}/api/manage/logout")
    assert "kod=1" in journey(browser, back, "ogretmen1").headers["location"]


def test_only_the_server_can_say_that_a_sign_in_is_kept(app) -> None:
    browser = at(app, DASHBOARD)
    for k in ("1", "true", "x" * 22):
        journey(browser, f"/api/manage/oidc/start?next=/&k={k}", "ogretmen1")
        assert browser.get(DEVICES).json()["devices"][0]["kept"] is False
        browser.post("/api/manage/logout")
    page_ = at(app, "https://auth.example.test:9091")
    assert page_.post("/api/signin/keep", json={"keep": True}).status_code == 403                # another site's form
    for body in ({}, {"keep": "yes"}, {"state": 1, "keep": True}, {"state": "x"}, {"keep": False}):
        assert page_.post("/api/signin/keep", json=body, headers=WRITE).status_code == 400, body
    assert page_.post("/api/signin/keep", json={"state": "x", "keep": True}, headers=WRITE).json() == {"ok": False}
    k = page_.post("/api/signin/keep", json={"keep": True}, headers=WRITE).json()["k"]           # nothing under way yet
    journey(browser, f"/api/manage/oidc/start?next=/&k={k}", "ogretmen1")
    assert browser.get(DEVICES).json()["devices"][0]["kept"] is True


def test_it_can_be_switched_off(make, settings_) -> None:  # noqa: F811
    assert settings_.keep_days == 30
    app = make(dataclasses.replace(settings_, keep_days=0))
    assert at(app, "https://auth.example.test:9091").get("/api/signin/info").json()["keepDays"] == 0
    assert come_in(app, keep=True).get(DEVICES).json()["devices"][0]["kept"] is False
    for bad in (-1, 91):
        assert "MLAB_PCS_KEEP_DAYS" in " ".join(dataclasses.replace(settings_, keep_days=bad).dashboard_problems())


@pytest.mark.parametrize(("start", "check"), [(f"{LAB.url}/_mlab/start", f"{LAB.url}/_mlab/check"),
                                              (f"{HOME}/api/manage/oidc/start?next=/", HOME + START)])
def test_students_can_stay_signed_in_too(app, clock, directory, start, check) -> None:  # noqa: F811
    directory.people["1409"] = dataclasses.replace(directory.people["1409"], password_set="1")
    browser = at(app, DASHBOARD)
    assert journey(browser, start, "1409", keep=True).headers["location"] == "/"
    clock.t += timedelta(days=20)
    assert browser.get(check).status_code in (200, 204)
    directory.people["1409"] = dataclasses.replace(directory.people["1409"], password_set="2")
    assert browser.get(check).status_code in (200, 204)     # just looked: noticed within the hour
    clock.t += LATE + timedelta(seconds=1)
    assert browser.get(check).status_code == 401


# --- Whether they still may ---------------------------------------------------------------------

def test_roles_are_read_again_without_a_sign_in(app, devices, directory, clock) -> None:  # noqa: F811
    browser = come_in(app, keep=True)
    assert browser.get("/api/manage/me").json()["role"] == "teacher"
    directory.people["ogretmen1"] = Person("ogretmen1", "Yeni Ad", "admin", accounts=True)
    devices.round()
    assert browser.get("/api/manage/me").json()["role"] == "teacher"       # not its turn yet
    clock.t += CHECK
    devices.round()
    now = browser.get("/api/manage/me").json()
    assert (now["role"], now["name"], now["accounts"]["admin"]) == ("admin", "Yeni Ad", True)


@pytest.mark.parametrize("change", [None, {"active": False}, {"must_change": True}, {"role": None}, {"password_set": "2"}])
def test_whoever_may_not_come_in_any_more_is_out(app, devices, directory, clock, change) -> None:  # noqa: F811
    directory.people["ogretmen1"] = Person("ogretmen1", "Deneme", "teacher", password_set="1")
    browser, colleague = come_in(app, keep=True), come_in(app, "bt-yonetici", keep=True)
    journey(browser, f"{PRINT.url}/_mlab/start")
    if change is None:
        del directory.people["ogretmen1"]
    else:
        directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], **change)
    clock.t += CHECK
    devices.round()
    assert (me(browser), browser.get(f"{PRINT.url}/_mlab/check").status_code, me(colleague)) == (401, 401, 200)


def test_someone_who_becomes_staff_or_a_student_signs_in_again(app, devices, directory, clock) -> None:  # noqa: F811
    browser = at(app, HOME)
    journey(browser, f"{HOME}/api/manage/oidc/start?next=/", "1409", keep=True)
    directory.people["1409"] = Person("1409", "A", "teacher", student=True)     # staff need their second factor
    clock.t += CHECK
    devices.round()
    assert browser.get(HOME + START).status_code == 401


def test_a_short_silence_from_ad_signs_nobody_out(app, devices, directory, clock) -> None:  # noqa: F811
    browser = come_in(app, keep=True)
    directory.down = True
    for _ in range(4):
        clock.t += timedelta(hours=5)
        devices.round()
        assert me(browser) == 200
    clock.t = T0 + GRACE + timedelta(minutes=2)
    assert me(browser) == 401               # too long to trust what was true then
    directory.down = False
    clock.t += RETRY
    assert me(browser) == 200               # still signed in, once AD answers


def test_after_the_server_was_off_ad_is_asked_first(app, directory, clock) -> None:  # noqa: F811
    browser = come_in(app, keep=True)
    clock.t += timedelta(days=3)
    directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], active=False)
    assert me(browser) == 401


def test_waiting_visitors_dont_flood_a_silent_ad(app, directory, clock) -> None:  # noqa: F811
    browser = come_in(app, keep=True)
    directory.down = True
    clock.t += LATE + timedelta(minutes=1)
    directory.asked.clear()
    for _ in range(5):
        assert me(browser) == 200
    assert len(directory.asked) == 1


def test_changing_accounts_in_the_dashboard_counts_at_once(make, settings_, directory) -> None:  # noqa: F811
    def registry(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"changes": []} if "changes" in request.url.path else {"ok": True})
    app = make(dataclasses.replace(settings_, registry_url="http://127.0.0.1:8450", registry_token="r" * 40),
               registry_transport=httpx.MockTransport(registry))
    directory.people["ogretmen1"] = Person("ogretmen1", "Deneme", "teacher", password_set="1")
    teacher, office = come_in(app, keep=True), come_in(app, "bt-yonetici", keep=True)
    office.post("/api/accounts/staff/x/reset", json={})
    assert me(teacher) == 200
    directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], password_set="2")
    directory.down = True
    office.post("/api/accounts/staff/ogretmen1/reset", json={})
    assert me(teacher) == 200           # the hourly look will do it
    directory.down = False
    office.post("/api/accounts/staff/ogretmen1/reset", json={})
    assert (me(teacher), me(office)) == (401, 200)


def test_a_renamed_or_deleted_accounts_devices_go(app, world, clock) -> None:  # noqa: F811
    browser = come_in(app, keep=True)
    world.change_account("c0", T0 - timedelta(days=1), "ogretmen1", None)     # whoever had the name before
    assert me(browser) == 200
    world.change_account("c1", clock() + timedelta(seconds=1), "OGRETMEN1", "yeni.ad")
    assert me(browser) == 401 and world.devices() == []


# --- One's devices --------------------------------------------------------------------------------

def test_the_list_and_signing_one_or_all_out(app, clock) -> None:  # noqa: F811
    first = come_in(app, keep=True)
    clock.t += timedelta(minutes=6)
    phone, borrowed, other = come_in(app, keep=True), come_in(app), come_in(app, "bt-yonetici", keep=True)
    phone.headers.update(FIREFOX)
    listed = first.get(DEVICES).json()["devices"]
    assert [d["current"] for d in listed].count(True) == 1 and len(listed) == 3
    assert set(listed[0]) == {"id", "label", "usedAt", "kept", "current"}       # no address, nothing else
    theirs = other.get(DEVICES).json()["devices"][0]["id"]
    assert first.delete(f"{DEVICES}/{theirs}").status_code == 404 and me(other) == 200
    mine = next(d["id"] for d in phone.get(DEVICES).json()["devices"] if d["current"])
    assert first.delete(f"{DEVICES}/{mine}", headers={"X-MLab-Dashboard": "0"}).status_code == 403
    assert len(first.delete(f"{DEVICES}/{mine}").json()["devices"]) == 2
    assert (me(phone), me(borrowed)) == (401, 200)
    assert [d["current"] for d in first.delete(DEVICES).json()["devices"]] == [True]
    assert (me(first), me(borrowed), me(other)) == (200, 401, 200)


def test_last_used_is_known_to_five_minutes(app, world, clock) -> None:  # noqa: F811
    browser = come_in(app)
    clock.t += timedelta(minutes=4)
    me(browser)
    assert parse_iso(world.devices()[0].used_at) == T0
    clock.t += timedelta(minutes=2)
    me(browser)
    assert parse_iso(world.devices()[0].used_at) == clock()


def test_signing_out_leaves_only_other_kept_devices(app) -> None:
    here, borrowed, phone, other = come_in(app, keep=True), come_in(app), come_in(app, keep=True), come_in(app, "bt-yonetici")
    here.post("/api/manage/logout")
    assert [me(b) for b in (here, borrowed, phone, other)] == [401, 401, 200, 200]


def test_someone_else_in_the_same_browser(app, world) -> None:  # noqa: F811
    browser = at(app, DASHBOARD)
    sign_in(browser, "ogretmen1")
    journey(browser, f"{PRINT.url}/_mlab/start")
    app_cookie = {"Cookie": "__Host-mlab_app=" + browser.cookies.get("__Host-mlab_app", domain="print.example.test")}
    sign_in(browser, "ogretmen1")                   # again: the same device, a new cookie
    assert len(world.devices()) == 1 and at(app, PRINT.url).get("/_mlab/check", headers=app_cookie).status_code == 204
    sign_in(browser, "bt-yonetici")
    assert [d.account for d in world.devices()] == ["bt-yonetici"]
    assert at(app, PRINT.url).get("/_mlab/check", headers=app_cookie).status_code == 401


def test_a_new_password_ends_the_others_and_not_this_one(app, devices, directory, clock) -> None:  # noqa: F811
    directory.people["ogretmen1"] = Person("ogretmen1", "Deneme", "teacher", password_set="1")
    here, phone = come_in(app, keep=True), come_in(app, keep=True)

    class Domain(FakePasswords):
        def change(self, ticket, new):
            super().change(ticket, new)
            directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], password_set="2")
    s = app.state.settings
    changing = create_app(s, devices.db, None, now=clock, directory=directory, passwords=(own := Domain()))
    own.now["ogretmen1"] = "eski-parola"
    r = at(changing, DASHBOARD).post("/api/manage/password", json={"password": "eski-parola", "new": "yeni-parola"},
                                     headers={**WRITE, "Cookie": f"{COOKIE}={here.cookies[COOKIE]}"})
    assert r.status_code == 200, r.text
    assert (me(here), me(phone)) == (200, 401)
    clock.t += CHECK
    devices.round()
    assert me(here) == 200
    directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], password_set="3")    # someone resets it
    clock.t += CHECK
    devices.round()
    assert me(here) == 401


@pytest.mark.parametrize(("agent", "shown"), [
    (FIREFOX["User-Agent"], "Firefox · Linux"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0", "Edge · Windows"),
    ("Mozilla/5.0 (Linux; Android 15; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36", "Chrome · Android"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "Safari · iPhone"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15", "Safari · Mac"),
    ("curl/8", "Bilinmeyen cihaz"), ("<script>", "Bilinmeyen cihaz"), ("", "Bilinmeyen cihaz"), (None, "Bilinmeyen cihaz")])
def test_devices_are_named_by_browser_and_system(agent, shown) -> None:
    assert label(agent) == shown


# --- A code given recently --------------------------------------------------------------------------

def test_the_dangerous_things_take_a_code_from_the_last_hours(app, page, world, clock) -> None:  # noqa: F811
    world.set_second_factor("bt-yonetici", True)
    page.on.add("bt-yonetici")
    web = come_in(app, "bt-yonetici", keep=True, amr=CODE)
    give = lambda: web.put("/api/manage/pc-admins/ogretmen1", json={"all": True, "rooms": [], "pcs": []})  # noqa: E731
    clock.t += STRONG - timedelta(seconds=1)
    assert give().status_code == 200
    clock.t += timedelta(seconds=1)
    assert code_of(give()) == (403, "strong") and web.get("/api/manage/me").json()["strong"] is False

    ask = lambda **body: web.post("/api/manage/account/code", json=body)  # noqa: E731
    assert code_of(ask(password="yanlis", code="654321")) == (403, "wrong")
    assert code_of(ask(password=page.password, code="111111")) == (403, "code") and code_of(ask(password=page.password)) == (403, "code")
    assert give().status_code == 403
    assert ask(password=page.password, code="654321").json()["strong"] is True     # in place: the same session goes on
    assert give().status_code == 200 and web.get(DEVICES).json()["devices"][0]["kept"] is True
    clock.t += STRONG
    assert code_of(give()) == (403, "strong")


def test_that_code_is_only_for_whoever_has_one_and_not_for_guessing(app, page, world) -> None:  # noqa: F811
    web = come_in(app, "bt-yonetici")
    ask = lambda **body: web.post("/api/manage/account/code", json=body)  # noqa: E731
    assert code_of(ask(password=page.password, code="654321")) == (409, "none")
    world.set_second_factor("bt-yonetici", True)
    page.on.add("bt-yonetici")
    assert [ask(password=page.password, code="000000").status_code for _ in range(6)] == [403] * 5 + [429]
    assert web.get("/api/manage/me").json()["strong"] is False
    assert at(app, DASHBOARD).post("/api/manage/account/code", json={}, headers=WRITE).status_code == 401


def test_a_code_taken_off_counts_no_more(app, world) -> None:  # noqa: F811
    web = come_in(app, "bt-yonetici", keep=True, amr=CODE)
    assert web.get("/api/manage/me").json()["strong"] is True
    world.set_second_factor("bt-yonetici", False)
    assert web.get("/api/manage/me").json()["strong"] is False


def test_what_authelia_remembers_doesnt_bring_a_removed_device_back(app) -> None:
    web, other = come_in(app), come_in(app)
    fakes = {id(f): f for f in app.state.fakes.values()}.values()
    device = next(d["id"] for d in web.get(DEVICES).json()["devices"] if not d["current"])
    assert web.delete(f"{DEVICES}/{device}", headers=WRITE).status_code == 200 and me(other) == 401
    last = max(f.at for f in fakes)
    for fake in fakes:         # Authelia still knows that browser, and lets it through without asking
        fake.asks, fake.at = False, last
    for start in ("/api/manage/oidc/start?next=/", f"{PRINT.url}/_mlab/start?next=/queue"):
        with pytest.raises(AssertionError, match="never ends"):     # the fake never forgets; the real one does at /logout
            journey_through_signout(other, start)
        assert me(other) == 401


def journey_through_signout(browser, path) -> None:
    for _ in range(3):
        to = journey(browser, path, "ogretmen1").headers["location"]
        assert urlparse(to).path == "/logout", to
        path = parse_qs(urlparse(to).query)["rd"][0]
        assert path.startswith((DASHBOARD, PRINT.url))
    raise AssertionError("it never ends")


def test_nor_does_an_old_sign_in_at_authelia(app) -> None:
    for fake in app.state.fakes.values():
        fake.asks, fake.at = False, int(time.time()) - 700
    browser = at(app, DASHBOARD)
    assert "/logout?" in journey(browser, "/api/manage/oidc/start?next=/", "ogretmen1").headers["location"] and me(browser) == 401
