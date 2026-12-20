"""PCs' screens through Veyon's WebAPI, against a fake WebAPI. Synthetic PCs and accounts."""
from __future__ import annotations

import dataclasses
import json
from datetime import timedelta
from pathlib import Path

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs import manage
from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.db import Database
from mlab_pcs.screens import KEY_SIGN_IN, Screens
from mlab_pcs.staff import Person
from test_manage import WRITE, Clock, FakeDirectory, clock, sign_in, world  # noqa: F401 (fixtures)

KEY = "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n"


class FakeWebApi:
    """Sign-in with the key, connections by UID, screens, and the screen lock."""

    def __init__(self) -> None:
        self.attempts: list[str] = []
        self.connections: dict[str, str] = {}
        self.down: set[str] = set()
        self.not_ready = 0          # 503s after each sign-in, before the first picture
        self.fail_after: int | None = None
        self.frames = 0
        self.locked = False
        self.lock_lag = 0           # feature lists that still show the old lock state after a change
        self._lag = 0
        self._pending = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path.startswith("/api/v1/authentication/"):
            host = path.rsplit("/", 1)[1]
            if method == "DELETE":
                self.connections.pop(request.headers.get("connection-uid", ""), None)
                return httpx.Response(200, json={})
            body = json.loads(request.content)
            assert body == {"method": KEY_SIGN_IN, "credentials": {"keyname": "teacher", "keydata": KEY}}
            self.attempts.append(host)
            if host in self.down:
                return httpx.Response(408, json={"error": {"code": 8, "message": "Connection timed out"}})
            uid = f"{{uid-{len(self.attempts)}}}"
            self.connections[uid] = host
            self._pending = self.not_ready
            return httpx.Response(200, json={"connection-uid": uid, "validUntil": 0})
        if request.headers.get("connection-uid") not in self.connections:
            return httpx.Response(401, json={"error": {"code": 2, "message": "Invalid connection"}})
        if path == "/api/v1/framebuffer":
            if self._pending:
                self._pending -= 1
                return httpx.Response(503, json={"error": {"code": 5, "message": "Framebuffer not available"}})
            self.frames += 1
            if self.fail_after is not None and self.frames > self.fail_after:
                return httpx.Response(500, json={"error": {"code": 1, "message": "Connection lost"}})
            assert request.url.params["format"] == "jpeg"
            return httpx.Response(200, content=f"jpeg-{request.url.params['width']}-{self.frames}".encode(),
                                  headers={"content-type": "image/jpeg"})
        if path == "/api/v1/feature":
            shown = self.locked if self._lag == 0 else not self.locked
            self._lag = max(0, self._lag - 1)
            return httpx.Response(200, json=[{"name": "TextMessage", "uid": "tm", "parentUid": "", "active": False},
                                             {"name": "ScreenLock", "uid": "sl", "parentUid": "", "active": shown}])
        if path == "/api/v1/feature/sl" and method == "PUT":
            self.locked = json.loads(request.content)["active"]
            self._lag = self.lock_lag
            return httpx.Response(200, json={})
        return httpx.Response(404)

    @property
    def sign_ins(self) -> int:
        return len(self.attempts)


async def no_sleep(_: float) -> None:
    pass


@pytest.fixture
def screen_settings(settings: Settings, tmp_path: Path) -> Settings:
    key = tmp_path / "teacher.pem"
    key.write_text(KEY)
    return dataclasses.replace(settings, veyon_webapi="http://127.0.0.1:11080", veyon_private_key=str(key),
                               admin_groups=("MLab PC Admins",), ldap_url="ldaps://dc1.example.test")


@pytest.fixture
def webapi() -> FakeWebApi:
    return FakeWebApi()


@pytest.fixture
def directory() -> FakeDirectory:
    d = FakeDirectory()
    d.people["hesap-yonetici"] = Person("hesap-yonetici", "Deneme Hesap", None, accounts=True)
    return d


@pytest.fixture
def web(screen_settings: Settings, world: Database, auth, directory: FakeDirectory, clock: Clock, webapi: FakeWebApi):
    screens = Screens(screen_settings, transport=httpx.MockTransport(webapi.handle), sleep=no_sleep)
    app = create_app(screen_settings, world, auth, now=clock, directory=directory, screens=screens)
    with TestClient(app, base_url="https://testserver") as client:   # one event loop for the shared connections
        yield client


def test_a_teacher_sees_their_rooms_screens_only(web: TestClient, webapi: FakeWebApi, clock: Clock) -> None:
    assert sign_in(web, "ogretmen1").json()["screens"] is True
    r = web.get("/api/manage/pcs/LAB1-PC01/screen", params={"w": 480})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == b"jpeg-480-1"
    assert r.headers["cache-control"] == "no-store"
    assert web.get("/api/manage/pcs/LAB2-PC01/screen").status_code == 404   # another teacher's room
    assert web.get("/api/manage/pcs/NOPE/screen").status_code == 404
    assert webapi.attempts == ["10.0.0.5"]
    clock.t += timedelta(hours=1)                                             # it stopped checking in
    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 409


def test_account_admins_without_a_lab_role_see_no_screens(web: TestClient) -> None:
    assert sign_in(web, "hesap-yonetici").json()["screens"] is False
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 403


def test_one_connection_per_pc_signed_in_again_when_dropped(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "bt-yonetici")
    webapi.not_ready = 2                       # the first picture comes a moment after signing in
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").content == b"jpeg-320-1"
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").content == b"jpeg-320-2"
    assert webapi.sign_ins == 1
    webapi.connections.clear()                 # the WebAPI dropped it after a minute without requests
    webapi.not_ready = 0
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 200
    assert webapi.sign_ins == 2


def test_a_pc_that_doesnt_answer_is_left_alone_for_a_while(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "bt-yonetici")
    webapi.down.add("10.0.0.5")
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 504
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 504
    assert webapi.sign_ins == 1                # the second didn't wait another 15 s for it


def test_live_view_sends_changed_pictures_until_the_pc_goes(web: TestClient, webapi: FakeWebApi,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manage, "LIVE_FPS", 1000)
    sign_in(web, "ogretmen1")
    webapi.fail_after = 3
    r = web.get("/api/manage/pcs/LAB1-PC01/live", params={"w": 1280})
    assert r.status_code == 200 and r.headers["content-type"].startswith("multipart/x-mixed-replace; boundary=frame")
    assert r.content.startswith(b"--frame\r\n") and r.content.count(b"\r\n--frame\r\n") == 6   # each twice
    assert b"jpeg-1280-3" in r.content


def test_teachers_lock_their_rooms_screens_and_it_is_recorded(web: TestClient, webapi: FakeWebApi,
                                                              world: Database) -> None:
    sign_in(web, "ogretmen1")
    webapi.lock_lag = 2                        # the PC says so a moment later
    assert web.get("/api/manage/pcs/LAB1-PC01/lock").json() == {"locked": False}
    assert web.put("/api/manage/pcs/LAB1-PC01/lock", json={"locked": True}).status_code == 403   # no header
    r = web.put("/api/manage/pcs/LAB1-PC01/lock", json={"locked": True}, headers=WRITE)
    assert r.status_code == 200 and r.json() == {"locked": True} and webapi.locked
    assert web.put("/api/manage/pcs/LAB2-PC01/lock", json={"locked": True}, headers=WRITE).status_code == 404
    assert web.put("/api/manage/pcs/LAB1-PC01/lock", json={"locked": "yes"}, headers=WRITE).status_code == 400
    change = world.changes()[0]
    assert (change.by, change.action, change.detail) == ("ogretmen1", "Screen locked", "LAB1-PC01")


def test_without_the_webapi_there_are_no_screens(world: Database, settings: Settings, auth, clock: Clock) -> None:
    client = TestClient(create_app(settings, world, auth, now=clock, directory=FakeDirectory()),
                        base_url="https://testserver")
    assert sign_in(client, "ogretmen1").json()["screens"] is False
    assert client.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 404


def test_screen_settings_are_checked(screen_settings: Settings) -> None:
    assert screen_settings.dashboard_problems() == []
    remote = dataclasses.replace(screen_settings, veyon_webapi="http://10.0.0.9:11080")
    assert any("https://" in p for p in remote.dashboard_problems())
    assert dataclasses.replace(remote, veyon_webapi="https://veyon.example.test:11080").dashboard_problems() == []
    assert any("PRIVATE_KEY" in p for p in dataclasses.replace(screen_settings, veyon_private_key="").dashboard_problems())
    assert any("KEY_NAME" in p for p in dataclasses.replace(screen_settings, veyon_key_name="a b").dashboard_problems())
