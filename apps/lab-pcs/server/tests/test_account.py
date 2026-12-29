"""One's own account: the second factor and the photo (ADR 0026), against a fake Authelia. Synthetic accounts."""

from __future__ import annotations

import dataclasses
import json
import secrets
from pathlib import Path

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs import photos
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.oidc import Oidc
from mlab_pcs.passwords import WrongPassword
from mlab_pcs.secondfactor import WAIT, SecondFactor
from mlab_pcs.staff import Person

from test_manage import clock, sign_in, world  # noqa: F401 (fixtures)
from test_remote import strengthen
from test_oidc import (  # noqa: F401
    ISSUER, FakeAuthelia, FakeDirectory, directory, password_settings, password_sign_in,
)

FACTOR = "/api/manage/account/second-factor"
WRITE = {"X-MLab-Dashboard": "1"}


class FakeSettingsPage:
    """Authelia's own rules: a password first, then the code from the notice, before anything changes."""

    def __init__(self, notice: Path) -> None:
        self.notice = notice
        self.password = "dogru-1234"
        self.visits: dict[str, dict] = {}
        self.on: set[str] = set()
        self.others = 0       # notices for someone else that arrive right after ours
        self.down = False
        self.seen: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, json.loads(request.content or b"{}")
        self.seen.append(f"{request.method} {path}")
        if self.down:
            return httpx.Response(502)
        visit = self.visits.get(request.headers.get("cookie", "").removeprefix("authelia_session="))
        no, yes = httpx.Response(403, json={"status": "KO"}), httpx.Response(200, json={"status": "OK"})
        if path == "/api/firstfactor":
            if body["password"] != self.password:
                return httpx.Response(401, json={"status": "KO", "message": "Authentication failed."})
            name = secrets.token_hex(8)
            self.visits[name] = {"who": body["username"], "raised": False, "code": None, "level": 1}
            return httpx.Response(200, json={"status": "OK"}, headers={"set-cookie": f"authelia_session={name}; path=/"})
        if visit is None:
            return no
        if path == "/api/user/session/elevation" and request.method == "POST":
            visit["code"] = secrets.token_hex(4).upper()
            shown = "OTHERS12" if self.others else visit["code"]
            self.others = max(0, self.others - 1)
            self.notice.write_text(f"Recipient: {{Deneme }}\n\nHi,\n\n-----\n\n{shown}\n\n-----\n", encoding="utf-8")
            return yes
        if path == "/api/user/session/elevation":
            visit["raised"] = body["otc"] == visit["code"]
            return yes if visit["raised"] else no
        if path == "/api/secondfactor/totp/register":
            if not visit["raised"]:
                return no
            if request.method == "PUT":
                return httpx.Response(200, json={"status": "OK", "data": {
                    "base32_secret": "SECRETSECRET", "otpauth_url": f"otpauth://totp/MLab:{visit['who']}?secret=SECRETSECRET"}})
            if body["token"] != "123456":
                return no
            self.on.add(visit["who"])
            return yes
        if path == "/api/secondfactor/totp" and request.method == "POST":
            visit["level"] = 2 if visit["who"] in self.on and body["token"] == "654321" else 1
            return yes if visit["level"] == 2 else no
        if path == "/api/secondfactor/totp":
            if not visit["raised"] or visit["level"] != 2:
                return no
            self.on.discard(visit["who"])
            return yes
        return yes if path == "/api/logout" else httpx.Response(404)


@pytest.fixture
def page(tmp_path: Path) -> FakeSettingsPage:
    return FakeSettingsPage(tmp_path / "notification.txt")


@pytest.fixture
def web(password_settings, world, auth, clock, directory, page) -> TestClient:  # noqa: F811
    s = dataclasses.replace(password_settings, oidc_notice_file=str(page.notice))
    app = create_app(s, world, auth, now=clock, directory=directory,
                     second_factor=SecondFactor(s, transport=httpx.MockTransport(page.handle)))
    return TestClient(app, base_url="https://pcs.example.test:8443", headers=WRITE)


def code_of(answer) -> tuple[int, str | None]:
    return answer.status_code, answer.json().get("code")


def test_turning_it_on_and_off(web, page, world, caplog) -> None:  # noqa: F811
    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/account").json()["secondFactor"] is False
    assert code_of(web.post(FACTOR, json={"password": "yanlis"})) == (403, "wrong")

    begun = web.post(FACTOR, json={"password": page.password})
    assert begun.status_code == 200 and begun.json()["secret"] == "SECRETSECRET"
    assert begun.json()["svg"].startswith("data:image/svg+xml") and begun.headers["cache-control"] == "no-store"
    assert not world.second_factor("ogretmen1")   # not before a code from the phone has worked
    assert code_of(web.put(FACTOR, json={"code": "000000"})) == (403, "code")
    assert web.put(FACTOR, json={"code": "123456"}).status_code == 200
    assert page.on == {"ogretmen1"} and web.get("/api/manage/account").json()["secondFactor"] is True
    assert web.post(FACTOR, json={"password": page.password}).status_code == 409   # already on

    # Off takes both: the password alone, or a wrong code, isn't enough.
    assert code_of(web.request("DELETE", FACTOR, json={"password": page.password})) == (403, "code")
    assert code_of(web.request("DELETE", FACTOR, json={"password": page.password, "code": "111111"})) == (403, "code")
    assert code_of(web.request("DELETE", FACTOR, json={"password": "yanlis", "code": "654321"})) == (403, "wrong")
    assert page.on == {"ogretmen1"} and world.second_factor("ogretmen1")
    assert web.request("DELETE", FACTOR, json={"password": page.password, "code": "654321"}).status_code == 200
    assert not page.on and not world.second_factor("ogretmen1")

    assert [c.action for c in world.changes()][:2] == ["second factor off", "second factor on"]
    for secret in (page.password, "SECRETSECRET", "123456", "654321"):
        assert secret not in caplog.text and secret not in str(world.changes())


def test_turning_it_on_ends_the_accounts_other_sessions(web, page, world) -> None:  # noqa: F811
    other = TestClient(web.app, base_url=str(web.base_url), headers=WRITE)
    colleague = TestClient(web.app, base_url=str(web.base_url), headers=WRITE)
    for who, account in ((web, "ogretmen1"), (other, "ogretmen1"), (colleague, "bt-yonetici")):
        sign_in(who, account)
    web.post(FACTOR, json={"password": page.password})
    assert web.put(FACTOR, json={"code": "123456"}).status_code == 200
    assert [c.get("/api/manage/me").status_code for c in (web, other, colleague)] == [200, 401, 200]


def test_only_the_session_that_began_can_confirm(web, page) -> None:
    other = TestClient(web.app, base_url=str(web.base_url), headers=WRITE)
    sign_in(web, "ogretmen1")
    sign_in(other, "bt-yonetici")
    web.post(FACTOR, json={"password": page.password})
    assert code_of(other.put(FACTOR, json={"code": "123456"})) == (409, "expired")
    assert not page.on


def test_someone_elses_notice_in_between(web, page) -> None:
    sign_in(web, "ogretmen1")
    page.others = 1
    assert web.post(FACTOR, json={"password": page.password}).status_code == 200
    page.others = 2
    assert code_of(web.post(FACTOR, json={"password": page.password})) == (503, "unavailable")


def test_five_wrong_tries_block_it(web, page) -> None:
    sign_in(web, "ogretmen1")
    answers = [web.post(FACTOR, json={"password": "yanlis"}).status_code for _ in range(6)]
    assert answers == [403] * 5 + [429]
    asked = len(page.seen)
    assert web.post(FACTOR, json={"password": page.password}).status_code == 429 and len(page.seen) == asked


def test_it_needs_a_session_and_the_header_and_authelia(web, page, clock) -> None:  # noqa: F811
    assert web.post(FACTOR, json={"password": page.password}).status_code == 401
    sign_in(web, "ogretmen1")
    assert web.post(FACTOR, json={"password": page.password}, headers={"X-MLab-Dashboard": "0"}).status_code == 403
    for body in ({}, {"password": 5}, {"password": "a\0b"}, {"password": "\ud800"}):
        assert web.post(FACTOR, content=json.dumps(body)).status_code == 403
    page.down = True
    assert code_of(web.post(FACTOR, json={"password": page.password})) == (503, "unavailable")


@pytest.mark.anyio
async def test_the_first_code_has_ten_minutes(password_settings, page) -> None:  # noqa: F811
    t = [0.0]
    s = dataclasses.replace(password_settings, oidc_notice_file=str(page.notice))
    factor = SecondFactor(s, transport=httpx.MockTransport(page.handle), clock=lambda: t[0])
    await factor.begin("session", "ogretmen1", page.password)
    t[0] = WAIT
    assert await factor.confirm("session", "ogretmen1", "123456") is False and not page.on


def test_without_authelia_there_is_none(world, auth, clock, directory, password_settings) -> None:  # noqa: F811
    app = create_app(password_settings, world, auth, now=clock, directory=directory)
    web = TestClient(app, base_url="https://pcs.example.test:8443", headers=WRITE)
    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/account").json()["secondFactor"] is None
    assert web.post(FACTOR, json={"password": "x"}).status_code == 404


# --- Photos ---------------------------------------------------------------------------------

def segment(kind: int, body: bytes) -> bytes:
    return bytes((0xFF, kind)) + (len(body) + 2).to_bytes(2, "big") + body


def jpeg(side: int = 256, extra: bytes = b"") -> bytes:
    frame = segment(0xC0, b"\x08" + side.to_bytes(2, "big") * 2 + b"\x01\x01\x11\x00")
    return (b"\xff\xd8" + segment(0xE0, b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0") + extra + segment(0xDB, bytes(65)) + frame
            + segment(0xC4, bytes(20)) + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"picture\xff\xd9")


def test_only_the_picture_is_kept() -> None:
    assert photos.cleaned(jpeg()) == jpeg()
    where = segment(0xE1, b"Exif\0\0GPS 41.0 29.0") + segment(0xFE, b"a comment") + segment(0xE2, b"ICC_PROFILE")
    assert photos.cleaned(jpeg(extra=where)) == jpeg()
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
    for bad in (b"", svg, b"\x89PNG\r\n\x1a\n" + bytes(50), jpeg(513), jpeg(0), jpeg()[:-2], jpeg()[:40] + b"\xff\xd9",
                b"\xff\xd8" + svg + b"\xff\xd9", b"\xff\xd8\xff\xd9", jpeg(extra=bytes(photos.MAX_BYTES))):
        assert photos.cleaned(bad) is None, bad[:40]


def test_a_photo_is_set_seen_by_staff_and_removed(web, world, directory) -> None:  # noqa: F811
    assert web.get("/api/manage/photos").status_code == 401
    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/me").json()["photo"] is None
    assert web.put("/api/manage/account/photo", content=b"<svg/>").status_code == 400
    assert web.put("/api/manage/account/photo", content=bytes(photos.MAX_BYTES + 1)).status_code == 413
    set_at = web.put("/api/manage/account/photo", content=jpeg()).json()["photo"]
    assert set_at and web.get("/api/manage/photos").json() == {"photos": {"ogretmen1": set_at}}

    colleague = TestClient(web.app, base_url=str(web.base_url), headers=WRITE)
    sign_in(colleague, "bt-yonetici")
    seen = colleague.get("/api/manage/photos/Ogretmen1")
    assert seen.content == jpeg() and seen.headers["content-type"] == "image/jpeg"
    assert seen.headers["x-content-type-options"] == "nosniff"
    assert colleague.request("DELETE", "/api/manage/account/photo").status_code == 200   # their own, not this one
    assert colleague.get("/api/manage/photos/ogretmen1").status_code == 200
    assert web.request("DELETE", "/api/manage/account/photo").json()["photo"] is None
    assert web.get("/api/manage/photos/ogretmen1").status_code == 404


def test_the_photos_of_people_who_left_go(web, world, directory, clock) -> None:  # noqa: F811
    for account in ("ogretmen1", "bt-yonetici", "ayrilan", "devredisi"):
        world.set_photo(account, jpeg(), clock())
    world.set_second_factor("devredisi", True)
    directory.people["devredisi"] = Person("devredisi", "Deneme Kapali", "teacher", active=False)
    with web:   # runs the hourly clean-up once
        for _ in range(100):
            if len(world.photos()) == 2:
                break
            web.portal.call(__import__("anyio").sleep, 0.02)
    assert set(world.photos()) == {"ogretmen1", "bt-yonetici"} and world.second_factor("devredisi")


def test_the_command_marks_accounts(world, settings, monkeypatch, capsys, tmp_path) -> None:  # noqa: F811
    monkeypatch.setenv("MLAB_PCS_DB", str(settings.db_path))
    env = tmp_path / "none.env"
    run = lambda *a: main(["--env", str(env), "second-factor", *a])  # noqa: E731
    assert run("found", "lab.yonetici", "deneme.ogretmen") == 0   # bootstrap.sh: Authelia has one for them
    assert world.second_factors() == ["deneme.ogretmen", "lab.yonetici"]
    assert run("off", "Lab.Yonetici") == 0 and world.second_factors() == ["deneme.ogretmen"]
    before = len(world.changes())
    assert run("found", "lab.yonetici") == 0 and run("off", "lab.yonetici") == 0   # taken off here: stays off
    assert world.second_factors() == ["deneme.ogretmen"] and len(world.changes()) == before
    run("list")
    assert "deneme.ogretmen" in capsys.readouterr().out


# --- What else takes a shell on the server ----------------------------------------------------

MASTER = "/api/manage/master/accounts"


class FakePasswords:
    def check(self, account: str, password: str) -> None:
        if password != "yonetici-1234":
            raise WrongPassword

    def change(self, ticket, new: str) -> None:
        raise AssertionError("not here")


@pytest.fixture
def staffed(password_settings, world, auth, clock, directory, page):  # noqa: F811
    """Someone who is both kinds of admin (bt-yonetici), and one of each."""
    directory.people["bt-yonetici"] = dataclasses.replace(directory.people["bt-yonetici"], accounts=True)
    directory.people["pc-yonetici"] = Person("pc-yonetici", "Deneme Pc", "admin")
    directory.people["hesap-yonetici"] = Person("hesap-yonetici", "Deneme Hesap", None, accounts=True)
    s = dataclasses.replace(password_settings, oidc_notice_file=str(page.notice))
    app = create_app(s, world, auth, now=clock, directory=directory, passwords=FakePasswords(),
                     second_factor=SecondFactor(s, transport=httpx.MockTransport(page.handle)))

    def client(account: str, code: bool = False) -> TestClient:
        web = TestClient(app, base_url="https://pcs.example.test:8443", headers=WRITE)
        assert sign_in(web, account).status_code == 200
        if code:
            strengthen(world, web)
        return web
    return client


def test_only_those_who_are_both_kinds_of_admin(staffed, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    for account in ("ogretmen1", "pc-yonetici", "hesap-yonetici"):
        web = staffed(account)
        assert web.get("/api/manage/me").json()["master"] is False
        assert web.get(MASTER).status_code == 403
        for what in ("second-factor", "sessions"):
            assert web.request("DELETE", f"{MASTER}/ogretmen1/{what}", json={"password": "yonetici-1234"}).status_code == 403
    assert world.second_factor("ogretmen1")
    web = staffed("bt-yonetici")
    assert web.get("/api/manage/me").json()["master"] is True
    listed = web.get(MASTER).json()
    assert listed["secondFactorFor"] == "off"
    rows = {a["account"]: a for a in listed["accounts"]}
    assert rows["ogretmen1"]["secondFactor"] and rows["ogretmen1"]["sessions"] == 1
    assert rows["hesap-yonetici"]["role"] is None and rows["hesap-yonetici"]["accounts"]
    assert not rows["bt-yonetici"]["secondFactor"]


def test_a_lost_phones_code_is_taken_off_with_the_admins_password(staffed, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    teacher, web = staffed("ogretmen1"), staffed("bt-yonetici")
    off = lambda account, **body: web.request("DELETE", f"{MASTER}/{account}/second-factor", json=body)  # noqa: E731
    assert code_of(off("ogretmen1", password="yonetici-1234")) == (403, "strong")   # and a code given recently (ADR 0039)
    strengthen(world, web)
    assert code_of(off("ogretmen1")) == (403, "wrong") and code_of(off("ogretmen1", password="yanlis")) == (403, "wrong")
    assert world.second_factor("ogretmen1") and teacher.get("/api/manage/me").status_code == 200
    assert off("Ogretmen1", password="yonetici-1234").status_code == 200
    assert not world.second_factor("ogretmen1") and teacher.get("/api/manage/me").status_code == 401
    assert (world.changes()[0].by, world.changes()[0].action) == ("bt-yonetici", "second factor taken off")
    assert off("ogretmen1", password="yonetici-1234").status_code == 409   # nothing to take off
    assert off("bt-yonetici", password="yonetici-1234").status_code == 400   # their own takes a code, in Hesabım


def test_wrong_passwords_there_are_limited(staffed, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    web = staffed("bt-yonetici", code=True)
    tries = [web.request("DELETE", f"{MASTER}/ogretmen1/second-factor", json={"password": "yanlis"}).status_code
             for _ in range(6)]
    assert tries == [403] * 5 + [429]


def test_ending_someones_sessions(staffed, world) -> None:  # noqa: F811
    first, second, web, again = staffed("ogretmen1"), staffed("ogretmen1"), staffed("bt-yonetici"), staffed("bt-yonetici")
    assert web.delete(f"{MASTER}/OGRETMEN1/sessions").json() == {"ended": 2}
    assert {c.get("/api/manage/me").status_code for c in (first, second)} == {401}
    assert web.delete(f"{MASTER}/bt-yonetici/sessions").json() == {"ended": 1}   # not the one that asks
    assert (web.get("/api/manage/me").status_code, again.get("/api/manage/me").status_code) == (200, 401)
    before = len(world.changes())
    assert web.delete(f"{MASTER}/ogretmen1/sessions").json() == {"ended": 0} and len(world.changes()) == before


def test_whoever_must_have_one_gets_nothing_else_until_then(password_settings, world, auth, clock, directory,  # noqa: F811
                                                            page) -> None:
    s = dataclasses.replace(password_settings, oidc_notice_file=str(page.notice), oidc_mfa="admins")
    authelia = FakeAuthelia()
    app = create_app(s, world, auth, now=clock, directory=directory, oidc=Oidc(s, transport=httpx.MockTransport(authelia.handle)),
                     second_factor=SecondFactor(s, transport=httpx.MockTransport(page.handle)))
    web = TestClient(app, base_url="https://pcs.example.test:8443", headers=WRITE, follow_redirects=False)
    assert password_sign_in(web, authelia, "ogretmen1", amr=["pwd"]).headers["location"] == "/accounts/"
    assert web.get("/api/manage/me").json()["mustAddSecondFactor"] is False
    web.cookies.clear()

    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd"]).headers["location"] == "/accounts/"
    assert web.get("/api/manage/me").json()["mustAddSecondFactor"] is True
    allowed = {"/api/manage/me", "/api/manage/account"}
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith(("/api/manage/", "/api/accounts")) and "GET" in (route.methods or ()) and path not in allowed \
                and not path.startswith(("/api/manage/oidc", "/api/manage/login", "/api/manage/app",
                                         "/api/manage/start-page/return", "/api/manage/handover",
                                         "/api/manage/connected")):   # only redirects: the other address asks
            address = path.replace(":path", "").replace(":int", "")
            for name in ("{path}", "{id}", "{app}", "{name}", "{account}", "{room}", "{pc}", "{kb}", "{host}"):
                address = address.replace(name, "1")
            answer = web.get(address)
            assert answer.status_code == 403 and answer.json()["code"] == "second-factor", path
    assert web.put("/api/manage/account/photo", content=jpeg()).status_code == 403

    web.post(FACTOR, json={"password": page.password})
    assert web.put(FACTOR, json={"code": "123456"}).status_code == 200
    assert web.get("/api/manage/me").json()["mustAddSecondFactor"] is False
    assert web.get("/api/manage/pcs").status_code == 200
    web.cookies.clear()
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd"]).headers["location"].startswith(f"{ISSUER}/?kod=1")
