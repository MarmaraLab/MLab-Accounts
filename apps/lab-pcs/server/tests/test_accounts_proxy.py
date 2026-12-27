"""The dashboard's Accounts section (ADR 0010): who gets in, and what the registry is told about them.
The registry is a fake here; its own tests are in registry/tests/test_server.py."""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import timedelta

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.cli import NoQuery
from mlab_pcs.config import Settings
from mlab_pcs.db import Activity, Database, iso
from mlab_pcs.staff import Person

from conftest import REALM, T0
from test_manage import WRITE, Clock, FakeDirectory, clock, directory, istanbul, sign_in, world  # noqa: F401 (fixtures)

TOKEN = "r" * 40


class FakeRegistry:
    """Records what it was sent and answers like the registry would."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.status = 200
        self.changes: list[dict] = []   # deleted and renamed accounts (ADR 0030)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/system/account-changes":
            assert request.headers["authorization"] == f"Bearer {TOKEN}" or self.status == 401
            if request.method == "POST":
                done = json.loads(request.content)["done"]
                self.changes = [c for c in self.changes if c["id"] not in done]
            return httpx.Response(200, json={"changes": self.changes})
        self.seen.append(request)
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "not from the PC server"})
        return httpx.Response(self.status, json={"ok": True, "path": request.url.path})


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
def people(directory: FakeDirectory) -> FakeDirectory:
    directory.people["hesap.yonetici"] = Person("hesap.yonetici", "Deneme Hesap", None, accounts=True)
    directory.people["bt-yonetici"] = Person("bt-yonetici", "Deneme Yönetici", "admin", accounts=True)
    return directory


@pytest.fixture
def client(settings: Settings, world: Database, auth, people: FakeDirectory, clock: Clock,
           registry: FakeRegistry) -> TestClient:
    settings = dataclasses.replace(settings, registry_url="http://127.0.0.1:8450", registry_token=TOKEN)
    app = create_app(settings, world, auth, now=clock, directory=people,
                     registry_transport=httpx.MockTransport(registry))
    return TestClient(app, base_url="https://testserver")


def test_teachers_may_reset_and_the_registry_is_told_so(client: TestClient, registry: FakeRegistry) -> None:
    me = sign_in(client, "ogretmen1").json()
    assert me["accounts"] == {"on": True, "admin": False}
    r = client.get("/api/accounts/students", params={"q": "yılmaz"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    sent = registry.seen[-1]
    assert (sent.method, sent.url.path, sent.url.params["q"]) == ("GET", "/api/accounts/students", "yılmaz")
    assert (sent.headers["x-mlab-user"], sent.headers["x-mlab-can"]) == ("ogretmen1", "reset")

    # Changes need the dashboard's header, like every other change.
    assert client.post("/api/accounts/students/26-1409/reset").status_code == 403
    assert client.post("/api/accounts/students/26-1409/reset", headers=WRITE).status_code == 200
    assert registry.seen[-1].method == "POST"


def test_account_admins_without_a_lab_role_get_accounts_only(client: TestClient, registry: FakeRegistry) -> None:
    me = sign_in(client, "hesap.yonetici").json()
    assert (me["role"], me["rooms"], me["accounts"]) == (None, [], {"on": True, "admin": True})
    assert client.get("/api/manage/pcs").status_code == 403
    assert client.get("/api/manage/apps").status_code == 403
    data = "Öğrenci No,Adı,Soyadı,Sınıfı\n1409,Ayşe,Yılmaz,9-A\n".encode()
    r = client.post("/api/accounts/import/preview?name=liste.csv&year=2026", content=data,
                    headers={**WRITE, "Content-Type": "text/csv"})
    assert r.status_code == 200
    sent = registry.seen[-1]
    assert sent.content == data and sent.headers["content-type"] == "text/csv"
    assert sent.headers["x-mlab-can"] == "reset,accounts"

    sign_in(client, "bt-yonetici")
    assert client.get("/api/manage/pcs").status_code == 200  # both


def test_strangers_odd_paths_and_setup_faults(client: TestClient, settings: Settings, world: Database, auth,
                                               people: FakeDirectory, registry: FakeRegistry) -> None:
    assert client.get("/api/accounts/students").status_code == 401  # not signed in
    assert sign_in(client, "25-1409").status_code == 403             # a student
    sign_in(client, "ogretmen1")
    assert client.get("/api/accounts/..%2Fhistory").status_code == 404
    assert registry.seen == []
    registry.status = 409
    assert client.get("/api/accounts/history").status_code == 409  # the registry's answer, passed on

    # Tokens that differ are a setup fault, said so, not passed on as "sign in".
    wrong = dataclasses.replace(settings, registry_url="http://127.0.0.1:8450", registry_token="x" * 40)
    other = TestClient(create_app(wrong, world, auth, now=lambda: T0, directory=people,
                                  registry_transport=httpx.MockTransport(registry)), base_url="https://testserver")
    sign_in(other, "ogretmen1")
    r = other.get("/api/accounts/history")
    assert r.status_code == 502 and "anahtar" in r.json()["error"]

    # Without a registry, the section is off.
    off = TestClient(create_app(settings, world, auth, now=lambda: T0, directory=people), base_url="https://testserver")
    assert sign_in(off, "ogretmen1").json()["accounts"]["on"] is False
    assert off.get("/api/accounts/students").status_code == 503


def test_registry_settings_are_checked(settings: Settings) -> None:
    ok = dataclasses.replace(settings, registry_url="http://127.0.0.1:8450", registry_token=TOKEN)
    assert ok.dashboard_problems() == []
    far = dataclasses.replace(ok, registry_url="http://10.0.0.9:8450")
    assert any("MLAB_PCS_REGISTRY_URL" in e for e in far.dashboard_problems())
    short = dataclasses.replace(ok, registry_token="short")
    assert any("MLAB_PCS_REGISTRY_TOKEN" in e for e in short.dashboard_problems())


def test_search_terms_stay_out_of_the_log(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    sign_in(client, "ogretmen1")
    with caplog.at_level(logging.INFO):
        client.get("/api/accounts/students", params={"q": "yılmaz"})
    assert "lmaz" not in caplog.text


def test_access_log_lines_lose_their_query_strings() -> None:
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("10.0.0.5:5000", "GET", "/api/accounts/students?q=yilmaz", "1.1", 200), None)
    NoQuery().filter(record)
    assert record.getMessage() == '10.0.0.5:5000 - "GET /api/accounts/students HTTP/1.1" 200'


def test_deleted_and_renamed_students_take_their_log_and_flags_along(client: TestClient, registry: FakeRegistry,
                                                                     world: Database) -> None:
    def entry(id: str, account: str, minutes: int) -> Activity:
        return Activity(id, "PC-1", account, iso(T0 + timedelta(minutes=minutes)), "app-open", "Notepad")

    def send(*entries: Activity) -> None:
        world.record_checkin("PC-1", "PC-1$@" + REALM, T0, "0.14.1", None, "10.0.0.5", {}, [], None, list(entries))

    def logged() -> list[tuple[str, str]]:
        return [(a.id, a.account) for a in world.activity()]

    send(entry("a", "MLAB\\1409", 0), entry("b", "MLAB\\663", 0), entry("c", "MLAB\\11409", 0), entry("d", "MLAB\\1409", 30))
    for account in ("1409", "663", "11409"):
        world.add_flag(account, T0, "ogretmen1", "not", None, 50)
    at = (T0 + timedelta(minutes=10)).isoformat()
    registry.changes = [{"id": "1", "at": at, "username": "1409", "newUsername": None},
                        {"id": "2", "at": at, "username": "663", "newUsername": "700"}]
    sign_in(client, "hesap.yonetici")
    assert client.get("/api/accounts/term").status_code == 200 and len(registry.changes) == 2  # only after a change
    client.delete("/api/accounts/students/1409", headers=WRITE)
    assert registry.changes == []
    # "d" is from after the deletion: it's the number's next holder's.
    assert logged() == [("b", "MLAB\\700"), ("c", "MLAB\\11409"), ("d", "MLAB\\1409")]
    assert sorted(f.account for f in world.flags()) == ["11409", "700"]

    # A PC that was off the network sends what it still had.
    send(entry("e", "MLAB\\1409", 5), entry("f", "MLAB\\663", 5), entry("g", "MLAB\\663", 15))
    assert {i: a for i, a in logged() if i in "efg"} == {"f": "MLAB\\700", "g": "MLAB\\663"}

    # The same change again does nothing: 1409 is someone else now.
    world.add_flag("1409", T0, "ogretmen1", "yeni", None, 50)
    registry.changes = [{"id": "1", "at": at, "username": "1409", "newUsername": None}]
    client.post("/api/accounts/students/bulk", json={}, headers=WRITE)
    assert registry.changes == [] and "1409" in [f.account for f in world.flags()]


def test_the_browser_cant_reach_the_registrys_own_list(client: TestClient, registry: FakeRegistry) -> None:
    sign_in(client, "hesap.yonetici")
    for path in ("../system/account-changes", "%2e%2e/system/account-changes", "..%2fsystem/account-changes"):
        client.get(f"/api/accounts/{path}")
    assert not [r for r in registry.seen if "system" in r.url.path]


def test_what_a_signed_in_student_did_after_the_change_is_cleared_later(world: Database) -> None:
    def at(minutes: int) -> str:
        return iso(T0 + timedelta(minutes=minutes))

    log = [Activity(id, "PC-1", f"MLAB\\{account}", at(60), "app-open", "Notepad")
           for id, account in (("a", "26-501"), ("b", "663"), ("c", "800"), ("d", "11800"))]
    world.record_checkin("PC-1", "PC-1$@" + REALM, T0, "0.14.1", None, "10.0.0.5", {}, [], None, log)
    assert world.changed_accounts() == []
    for n, (username, new) in enumerate((("26-501", "501"), ("501", None), ("663", "700"), ("800", None))):
        world.change_account(str(n), T0 + timedelta(minutes=n), username, new)
    names = world.changed_accounts()
    assert names == ["26-501", "501", "663", "800"]
    for name in names:
        if name != "800":   # a new student has it
            world.finish_change(name)
    assert [(a.id, a.account) for a in world.activity()] == [("b", "MLAB\\700"), ("c", "MLAB\\800"), ("d", "MLAB\\11800")]
    assert world.finish_change("nobody") == 0
