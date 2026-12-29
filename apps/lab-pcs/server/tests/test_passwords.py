"""Changing one's own password (ADR 0024), against a fake domain. Synthetic accounts."""

from __future__ import annotations

import dataclasses
import json

import pytest
from starlette.testclient import TestClient

from mlab_pcs import manage
from mlab_pcs.app import create_app
from mlab_pcs.passwords import Limiter, Refused, Unavailable, WrongPassword
from mlab_pcs.staff import Person

from test_manage import clock, world  # noqa: F401 (fixtures)
from test_oidc import FakeDirectory, directory, password_settings  # noqa: F401

INSIDE, PUBLIC_AUTH = "https://auth.example.test:9091", "https://auth.example.org"
WRITE = {"X-MLab-Dashboard": "1"}


class FakePasswords:
    def __init__(self) -> None:
        self.now = {"ogretmen1": "gecici-1234", "25-1409": "slip-1234", "bt-yonetici": "kalici-1234"}
        self.asked = 0
        self.down = False

    def check(self, account: str, password: str) -> str:
        self.asked += 1
        if self.down:
            raise Unavailable("no KDC")
        if self.now.get(account.lower()) != password:
            raise WrongPassword
        return account.lower()

    def change(self, ticket: str, new: str) -> None:
        if new == "reddedilen":
            raise Refused
        self.now[ticket] = new


@pytest.fixture
def domain(directory: FakeDirectory) -> FakePasswords:  # noqa: F811
    directory.people["ogretmen1"] = dataclasses.replace(directory.people["ogretmen1"], must_change=True)
    directory.people["25-1409"] = Person("25-1409", "25-1409", None, must_change=True)
    return FakePasswords()


@pytest.fixture
def app(password_settings, world, auth, clock, directory, domain, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manage, "WRONG_PASSWORD_SECONDS", 0.0)
    settings = dataclasses.replace(password_settings, public_url="https://panel.example.org", public_issuer=PUBLIC_AUTH)
    return create_app(settings, world, auth, now=clock, directory=directory, passwords=domain)


@pytest.fixture
def page(app) -> TestClient:
    return TestClient(app, base_url=INSIDE, headers=WRITE)


def replace(page: TestClient, username: str, old: str, new: str = "yeni-parola"):
    return page.post("/api/signin/password", json={"username": username, "password": old, "new": new})


def test_a_temporary_password_is_replaced_and_recorded_without_either(page, domain, world, caplog) -> None:  # noqa: F811
    assert replace(page, " ogretmen1 ", "gecici-1234").json() == {"ok": True}
    assert domain.now["ogretmen1"] == "yeni-parola"
    change = world.changes(1)[0]
    assert (change.by, change.action) == ("ogretmen1", "own password changed")
    assert "gecici-1234" not in repr(change) + caplog.text and "yeni-parola" not in repr(change) + caplog.text


def test_the_new_password_must_fit_the_rules(page, domain) -> None:
    for new, code in (("altili", "short"), ("a" * 129, "short"), ("gecici-1234", "same"), ("reddedilen", "refused")):
        answer = replace(page, "ogretmen1", "gecici-1234", new)
        assert (answer.status_code, answer.json()["code"]) == (400, code)
    assert domain.now["ogretmen1"] == "gecici-1234"
    assert replace(page, "ogretmen1", "gecici-1234", "yedi-07").json() == {"ok": True}    # 7 characters are enough


def test_the_page_can_ask_whether_a_password_is_temporary(page, domain, world) -> None:  # noqa: F811
    ask = lambda name, password: page.post("/api/signin/password", json={"username": name, "password": password})  # noqa: E731
    assert ask("ogretmen1", "gecici-1234").json() == {"temporary": True}
    assert ask("bt-yonetici", "kalici-1234").json()["code"] == "permanent"
    assert ask("ogretmen1", "yanlis").json()["code"] == "wrong"
    assert domain.now["ogretmen1"] == "gecici-1234" and not world.changes(1)


def test_a_password_that_isnt_temporary_stays(page, domain) -> None:
    answer = replace(page, "bt-yonetici", "kalici-1234")
    assert (answer.status_code, answer.json()["code"]) == (409, "permanent")
    assert domain.now["bt-yonetici"] == "kalici-1234"


def test_an_unknown_account_looks_like_a_wrong_password(page) -> None:
    unknown, wrong = replace(page, "yok", "x"), replace(page, "ogretmen1", "x")
    assert unknown.status_code == wrong.status_code == 403 and unknown.json() == wrong.json()
    for name in ("a@b", "ogretmen\u0131", "a\\b", "a/b", ""):
        assert replace(page, name, "gecici-1234").json()["code"] == "wrong"
    for odd in ("gecici-1234\0x", "\ud800"):
        answer = page.post("/api/signin/password", content=json.dumps({"username": "ogretmen1", "password": odd, "new": "yeni-parola"}))
        assert answer.json()["code"] == "wrong"


def test_five_wrong_passwords_block_the_account(page, domain) -> None:
    for _ in range(5):
        assert replace(page, "Ogretmen1", "yanlis").status_code == 403
    blocked = replace(page, "ogretmen1", "gecici-1234")
    assert (blocked.status_code, blocked.json()["code"], domain.asked) == (429, "blocked", 5)
    assert replace(page, "25-1409", "slip-1234").status_code == 200  # only that account


def test_the_block_ends() -> None:
    t = [0.0]
    limiter = Limiter(lambda: t[0])
    assert all(limiter.attempt("a") for _ in range(4))
    t[0] = 130.0
    assert all(limiter.attempt("a") for _ in range(5))   # the first four are too old to count
    assert not limiter.attempt("A")
    t[0] = 731.0
    assert limiter.attempt("a")


def test_a_right_password_clears_the_count() -> None:
    limiter = Limiter(lambda: 0.0)
    for _ in range(3):
        assert all(limiter.attempt("a") for _ in range(5))
        limiter.right("a")


def test_only_staff_from_outside(app, domain) -> None:
    outside = TestClient(app, base_url=PUBLIC_AUTH, headers=WRITE)
    assert replace(outside, "25-1409", "slip-1234").json()["code"] == "staff"
    assert replace(outside, "25-1409", "yanlis").json()["code"] == "wrong"
    assert domain.now["25-1409"] == "slip-1234"
    assert replace(outside, "ogretmen1", "gecici-1234").status_code == 200
    assert outside.get("/api/signin/info").json() == {"dashboard": "https://panel.example.org", "keepDays": 30, "passkeys": False}


def test_another_site_cant_send_it(app) -> None:
    plain = TestClient(app, base_url=INSIDE)
    assert replace(plain, "ogretmen1", "gecici-1234").status_code == 403


def test_from_a_session_any_password_of_ones_own(app, domain) -> None:
    web = TestClient(app, base_url="https://pcs.example.test:8443", headers=WRITE)
    body = {"password": "kalici-1234", "new": "yeni-parola", "username": "ogretmen1"}
    assert web.post("/api/manage/password", json=body).status_code == 401
    web.get("/api/manage/login", headers={"Authorization": "Negotiate bt-yonetici@AD.MLAB.TEST"})
    assert web.post("/api/manage/password", json=body).status_code == 200
    assert domain.now["bt-yonetici"] == "yeni-parola" and domain.now["ogretmen1"] == "gecici-1234"
    assert web.post("/api/manage/password", json=body, headers={"X-MLab-Dashboard": ""}).status_code == 403


def test_a_domain_that_doesnt_answer(page, domain) -> None:
    domain.down = True
    assert replace(page, "ogretmen1", "gecici-1234").status_code == 503
