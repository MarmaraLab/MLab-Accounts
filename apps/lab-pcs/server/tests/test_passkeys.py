"""Passkeys (ADR 0039), against a fake Authelia, which has the keys and checks them. Synthetic accounts."""

import dataclasses
import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2 as httpx
import pytest

from mlab_pcs.cli import main
from mlab_pcs.db import Database
from mlab_pcs.secondfactor import PASSKEY_WAIT, SecondFactor

from browser import journey
from conftest import T0
from test_account import MASTER, FakeSettingsPage, code_of
from test_connected import DASHBOARD, at
from test_devices import CODE, come_in, me
from test_launcher import HOME
from test_manage import WRITE, clock, world  # noqa: F401 (fixtures)
from test_oidc import ISSUER, authelia, directory, password_settings  # noqa: F401
from test_passwords import FakePasswords
from test_public import AUTH, PANEL
from test_students import CLUBS, PRINT, logins, make, settings_  # noqa: F401

KEYS, INSIDE_AUTH = "/api/manage/account/passkeys", ISSUER
KEY = ("pop", "swk", "user", "pin")       # what Authelia writes for a passkey that asked for a finger, face or PIN
LIST, REGISTER = "/api/secondfactor/webauthn/credentials", "/api/secondfactor/webauthn/credential/register"


class FakeKeys(FakeSettingsPage):
    """Authelia's part for passkeys, too: one list for each account and address."""

    def __init__(self, notice: Path) -> None:
        super().__init__(notice)
        self.keys: list[dict] = []
        self.ids = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, host = request.url.path, request.headers.get("x-forwarded-host", "inside")
        if "/webauthn/" not in path:
            return super().handle(request)
        self.seen.append(f"{request.method} {path} {host}")
        if self.down:
            return httpx.Response(502)
        visit = self.visits.get(request.headers.get("cookie", "").removeprefix("authelia_session="))
        no, body = httpx.Response(403, json={"status": "KO"}), json.loads(request.content or b"{}")
        ok = lambda data=None, status=200: httpx.Response(status, json={"status": "OK", "data": data})  # noqa: E731
        if visit is None:
            return no
        mine = [k for k in self.keys if k["who"] == visit["who"] and k["host"] == host]
        if path == LIST:
            return ok([{"id": k["id"], "kid": k["kid"], "description": k["name"]} for k in mine] or None)
        if not visit["raised"]:
            return no
        if path == REGISTER and request.method == "PUT":
            if any(k["name"] == body["description"] for k in mine):
                return httpx.Response(409, json={"status": "KO"})
            visit["making"] = body["description"]
            return ok({"publicKey": {"challenge": "Y2hhbGxlbmdl", "rp": {"id": host}, "user": {"name": visit["who"]}}})
        if path == REGISTER:
            if body.get("id") != "good" or "making" not in visit:
                return no
            self.add(visit["who"], host, visit.pop("making"))
            return ok(status=201)
        self.keys = [k for k in self.keys if not (k in mine and k["id"] == int(path.rsplit("/", 1)[1]))]
        return ok()

    def add(self, who: str, host: str, name: str) -> None:
        self.ids += 1
        self.keys.append({"id": self.ids, "kid": f"kid{self.ids}", "who": who, "host": host, "name": name})


@pytest.fixture
def page(tmp_path: Path) -> FakeKeys:
    return FakeKeys(tmp_path / "notification.txt")


@pytest.fixture
def factor(settings_, page):  # noqa: F811
    t = [0.0]
    s = dataclasses.replace(settings_, oidc_notice_file=str(page.notice))
    factor = SecondFactor(s, transport=httpx.MockTransport(page.handle), clock=lambda: t[0])
    factor.t = t
    return factor


class MasterPasswords(FakePasswords):
    def check(self, account, password):
        return None


@pytest.fixture
def app(make, settings_, factor, page):  # noqa: F811
    return make(dataclasses.replace(settings_, oidc_notice_file=str(page.notice)), passwords=MasterPasswords(), second_factor=factor)


def ticket_of(answer) -> str:
    assert answer.status_code == 200, answer.text
    return answer.json()["url"].partition("#anahtar=")[2]


def sign_in_page(app, address=INSIDE_AUTH):
    page = at(app, address)
    page.headers.update(WRITE)
    return page


def add(app, web, page, address=INSIDE_AUTH, **body) -> None:
    ticket = ticket_of(web.post(KEYS, json={"password": page.password, **body}))
    door = sign_in_page(app, address)
    assert door.post("/api/signin/passkey", json={"ticket": ticket}).json() == {"account": web.get("/api/manage/me").json()["account"]}
    assert door.post("/api/signin/passkey", json={"ticket": ticket, "begin": True}).json()["options"]["challenge"] == "Y2hhbGxlbmdl"
    assert door.put("/api/signin/passkey", json={"ticket": ticket, "response": {"id": "good"}}).status_code == 200


def with_key(app, account="ogretmen1", address=DASHBOARD, amr=KEY, start="/api/manage/oidc/start?next=/"):
    browser = at(app, address)
    browser.headers.update(WRITE)
    return browser, journey(browser, start, account, amr).headers["location"]


def test_a_passkey_is_made_and_signs_in_instead_of_password_and_code(app, page, world) -> None:  # noqa: F811
    web = come_in(app)
    assert web.get("/api/manage/account").json()["passkeys"] == []
    assert with_key(app)[1].endswith("giris%3Dpasskey")          # Authelia may know one; it doesn't count until it's added here
    add(app, web, page)
    add(app, web, page)
    assert [(k["name"], k["public"]) for k in web.get("/api/manage/account").json()["passkeys"]] == [
        ("Bilinmeyen cihaz", False), ("Bilinmeyen cihaz 2", False)]
    browser, to = with_key(app)
    assert to == "/" and browser.get("/api/manage/me").json()["strong"] is True
    assert not world.second_factor("ogretmen1")                   # the password alone still works for them
    assert me(come_in(app)) == 200
    world.set_second_factor("ogretmen1", True)
    assert with_key(app)[1] == "/"                                # and no code after a passkey
    for start in (f"{PRINT.url}/_mlab/start", f"{CLUBS.url}/_mlab/start"):
        assert with_key(app, start=start)[1] == "/"
    assert [c.action for c in world.changes()][:2] == ["passkey added"] * 2


def test_it_stands_for_both_only_with_a_finger_face_or_pin(app, page) -> None:
    add(app, come_in(app), page)
    for amr in (("pop", "swk", "user"), ("pop",)):
        browser, to = with_key(app, amr=amr)
        assert to.endswith("giris%3Dpasskey") and me(browser) == 401


def test_a_required_code_is_met_by_a_passkey(make, settings_, factor, page) -> None:  # noqa: F811
    app = make(dataclasses.replace(settings_, oidc_notice_file=str(page.notice), oidc_mfa="everyone"), second_factor=factor)
    web = come_in(app, amr=CODE)
    page.on.add("ogretmen1")
    add(app, web, page, code="654321")
    browser, to = with_key(app)
    assert to == "/" and browser.get("/api/manage/me").json()["mustAddSecondFactor"] is False


def test_whoever_has_a_code_gives_it_to_add_one(app, page, world) -> None:  # noqa: F811
    web = come_in(app)
    world.set_second_factor("ogretmen1", True)
    page.on.add("ogretmen1")
    ask = lambda **body: web.post(KEYS, json=body)  # noqa: E731
    assert code_of(ask(password=page.password)) == (403, "code")
    assert code_of(ask(password=page.password, code="111111")) == (403, "code")
    assert code_of(ask(password="yanlis", code="654321")) == (403, "wrong")
    assert page.keys == [] and web.post(KEYS, json={}, headers={"X-MLab-Dashboard": "0"}).status_code == 403
    add(app, web, page, code="654321")
    assert len(page.keys) == 1


def test_inside_and_outside_are_apart(app, page) -> None:
    outside = come_in(app, address=PANEL)
    answer = outside.post(KEYS, json={"password": page.password})
    assert answer.json()["url"].startswith(f"{AUTH}/#anahtar=")
    add(app, outside, page, AUTH)
    assert page.keys[0]["host"] == AUTH.removeprefix("https://")
    assert outside.get("/api/manage/account").json()["passkeys"][0]["public"] is True
    assert with_key(app, address=PANEL)[1] == "/" and with_key(app, address=HOME)[1] == "/"
    assert "passkey" in with_key(app)[1]
    # Taken away from inside, it goes at the address it's for.
    inside = come_in(app)
    key = inside.get("/api/manage/account").json()["passkeys"][0]["id"]
    assert inside.request("DELETE", f"{KEYS}/{key}", json={"password": page.password}).json()["passkeys"] == []
    assert page.keys == [] and "passkey" in with_key(app, address=PANEL)[1]


def test_removing_takes_the_password_and_is_for_ones_own(app, page, world) -> None:  # noqa: F811
    web, other = come_in(app), come_in(app, "bt-yonetici")
    add(app, web, page)
    key = web.get("/api/manage/account").json()["passkeys"][0]["id"]
    assert code_of(web.request("DELETE", f"{KEYS}/{key}", json={"password": "yanlis"})) == (403, "wrong")
    assert other.request("DELETE", f"{KEYS}/{key}", json={"password": page.password}).status_code == 404
    page.down = True
    assert web.request("DELETE", f"{KEYS}/{key}", json={"password": page.password}).status_code == 503
    page.down = False
    assert len(page.keys) == 1 and with_key(app)[1] == "/"
    assert web.request("DELETE", f"{KEYS}/{key}", json={"password": page.password}).status_code == 200
    assert page.keys == [] and "passkey" in with_key(app)[1]


def test_a_ticket_is_short_and_works_once(app, page, factor) -> None:
    web, door = come_in(app), sign_in_page(app)
    ticket = ticket_of(web.post(KEYS, json={"password": page.password}))
    send = lambda t=ticket, response={"id": "good"}, **h: door.put(  # noqa: B006, E731
        "/api/signin/passkey", json={"ticket": t, "response": response}, **h)
    assert send(headers={"X-MLab-Dashboard": "0"}).status_code == 409 and send("x").status_code == 409 and send(None).status_code == 409
    assert send(response="x").status_code == 400
    door.post("/api/signin/passkey", json={"ticket": ticket, "begin": True})
    assert code_of(send(response={"id": "bad"})) == (400, "refused")       # Authelia didn't take it
    assert send().status_code == 409 and page.keys == []
    late = ticket_of(web.post(KEYS, json={"password": page.password}))
    factor.t[0] += PASSKEY_WAIT
    assert door.post("/api/signin/passkey", json={"ticket": late}).status_code == 409 and send(late).status_code == 409
    gone = ticket_of(web.post(KEYS, json={"password": page.password}))
    door.post("/api/signin/passkey", json={"ticket": gone, "begin": True})
    web.post("/api/manage/logout")
    assert send(gone).status_code == 409 and page.keys == []


def test_after_a_lost_phone_the_old_ones_count_no_more(app, page, world, directory) -> None:  # noqa: F811
    directory.people["bt-yonetici"] = dataclasses.replace(directory.people["bt-yonetici"], accounts=True)
    web, admin = come_in(app), come_in(app, "bt-yonetici", amr=CODE)
    add(app, web, page)
    assert next(a for a in admin.get(MASTER).json()["accounts"] if a["account"] == "ogretmen1")["passkey"] is True
    assert admin.request("DELETE", f"{MASTER}/ogretmen1/second-factor", json={"password": "x"}).status_code == 200
    assert me(web) == 401 and "passkey" in with_key(app)[1]
    assert len(page.keys) == 1                                    # Authelia can't be told without their password
    add(app, come_in(app), page)
    assert [k["kid"] for k in page.keys] == ["kid2"] and with_key(app)[1] == "/"


def test_the_next_holder_of_a_number_doesnt_get_in_with_the_last_ones(app, page, world, clock) -> None:  # noqa: F811
    add(app, come_in(app), page)
    world.change_account("c0", T0 - timedelta(days=1), "ogretmen1", None)
    assert with_key(app)[1] == "/"
    world.change_account("c1", clock() + timedelta(seconds=1), "OGRETMEN1", "yeni.ad")
    assert "passkey" in with_key(app)[1]


def test_students_have_none_and_a_temporary_password_keeps_everyone_out(app, page, directory) -> None:  # noqa: F811
    assert "denied" in with_key(app, "1409", start=f"{CLUBS.url}/_mlab/start")[1]
    add(app, come_in(app), page)
    directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], must_change=True)
    assert "denied" in with_key(app)[1]


def test_the_command_takes_them_off_too(world, settings, monkeypatch, tmp_path) -> None:  # noqa: F811
    monkeypatch.setenv("MLAB_PCS_DB", str(settings.db_path))
    db = Database(settings.db_path)
    db.add_passkey("ogretmen1", True, "Chrome · Android", "kid", "", T0)
    assert main(["--env", str(tmp_path / "none.env"), "second-factor", "off", "Ogretmen1"]) == 0
    assert db.passkeys("ogretmen1") == [] and db.changes(1)[0].action == "second factor taken off"


def test_the_sign_in_page_hears_whether_theyre_set_up(app, make, settings_) -> None:  # noqa: F811
    assert sign_in_page(app).get("/api/signin/info").json()["passkeys"] is True
    assert sign_in_page(make(settings_)).get("/api/signin/info").json()["passkeys"] is False


def test_another_password_ends_them(app, page, directory, world) -> None:  # noqa: F811
    was = directory.people["ogretmen1"]
    directory.people["ogretmen1"] = dataclasses.replace(was, password_set="1")
    web = come_in(app)
    add(app, web, page)
    late = ticket_of(web.post(KEYS, json={"password": page.password}))
    sign_in_page(app).post("/api/signin/passkey", json={"ticket": late, "begin": True})
    assert with_key(app)[1] == "/"
    directory.people["ogretmen1"] = dataclasses.replace(was, password_set="2")      # reset, wherever that was
    assert "passkey" in with_key(app)[1] and world.passkeys("ogretmen1") == []
    # Nor one that was being made meanwhile.
    assert sign_in_page(app).put("/api/signin/passkey", json={"ticket": late, "response": {"id": "good"}}).status_code == 409
    web = come_in(app)
    add(app, web, page)
    assert len(page.keys) == 1 and with_key(app)[1] == "/"       # Authelia's old ones went when this one came
    assert web.post("/api/manage/password", json={"password": "Eski-sifre-1", "new": "yeni-sifre-1"}).status_code == 200
    assert world.passkeys("ogretmen1") == []


def test_a_passkey_used_again_opens_what_takes_a_recent_one(app, page, clock) -> None:  # noqa: F811
    web = come_in(app, keep=True)
    add(app, web, page)
    again = "/api/manage/oidc/start?" + "next=/master/&again=1"
    strong = lambda: web.get("/api/manage/me").json()["strong"]  # noqa: E731
    assert strong() is False
    assert journey(web, again, "ogretmen1", KEY).headers["location"] == "/master/" and strong() is True
    assert journey(web, "/api/manage/oidc/start?next=/x").headers["location"] == "/x"     # else whoever is in isn't asked
    clock.t += timedelta(hours=13)
    assert strong() is False
    # Authelia still knows them and doesn't ask: it's made to, although they're signed in here.
    fakes = app.state.fakes.values()
    last = max(f.at for f in fakes)
    for fake in fakes:
        fake.asks, fake.at = False, last
    to = urlparse(journey(web, again, "ogretmen1", KEY).headers["location"])
    assert to.path == "/logout"
    for fake in fakes:
        fake.asks = True
    assert journey(web, parse_qs(to.query)["rd"][0], "ogretmen1", KEY).headers["location"] == "/master/" and strong() is True
