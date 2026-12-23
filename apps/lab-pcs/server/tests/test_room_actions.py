"""Room actions (ADR 0016) against a fake Veyon WebAPI. Synthetic rooms, PCs and accounts."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import threading
from datetime import timedelta
from pathlib import Path

import httpx2 as httpx
import pytest
from starlette.testclient import TestClient

from mlab_pcs import actions, codes
from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.db import Database
from mlab_pcs.screens import INPUT_LOCK, KEY_SIGN_IN, SCREEN_LOCK, Screens
from mlab_pcs.staff import Person
from conftest import REALM, T0
from test_manage import WRITE, Clock, FakeDirectory, clock, sign_in  # noqa: F401 (fixtures)

KEY = "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n"
FEATURES = {"ScreenLock": "sl", "InputDevicesLock": "idl", "TextMessage": "tm", "OpenWebsite": "ow",
            "StartApp": "sa", "UserLogoff": "ul", "Reboot": "rb", "PowerDown": "pd"}
NAMES = {uid: name for name, uid in FEATURES.items()}


class FakeWebApi:
    """Sign-in with a key, connections by UID, a screen, and every feature a room action uses, with
    each PC's active features."""

    def __init__(self) -> None:
        self.trusted = {"teacher": KEY}
        self.connections: dict[str, str] = {}        # uid: host
        self.sign_ins: list[str] = []
        self.sign_outs: list[str] = []
        self.commands: list[tuple[str, str, bool, dict | None]] = []   # host, feature, active, arguments
        self.active: dict[str, set[str]] = {}
        self.down: set[str] = set()                    # sign-ins time out (408)
        self.hang: set[str] = set()                    # sign-ins that never answer
        self.missing: set[str] = set()                 # features this Veyon doesn't list
        self.setup = 0                                 # 503s for the screen until a new connection is up
        self._setup: dict[str, int] = {}               # connections not up yet: they report nothing...
        self._queued: dict[str, list] = {}             # ...and hold commands, lost if they're closed first
        self.reported_at_start: list[set[str]] = []    # what the PC had last reported when a feature started
        self.lag = 0                                   # feature lists still showing the old state after a command
        self.gate: threading.Event | None = None       # sign-ins wait for it
        self.entered = threading.Event()
        self.in_flight = 0
        self.most_in_flight = 0
        self._lag: dict[str, int] = {}
        self._reported: dict[str, set[str]] = {}       # what the PC last reported

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path.startswith("/api/v1/authentication/"):
            host = path.rsplit("/", 1)[1]
            if method == "DELETE":
                self._queued.pop(request.headers.get("connection-uid", ""), None)
                if self.connections.pop(request.headers.get("connection-uid", ""), None):
                    self.sign_outs.append(host)
                return httpx.Response(200, json={})
            body = json.loads(request.content)
            assert body["method"] == KEY_SIGN_IN
            self.sign_ins.append(host)
            uid = f"{{uid-{len(self.sign_ins)}}}"      # before the wait: others sign in meanwhile
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
            self.entered.set()
            try:
                while self.gate is not None and not self.gate.is_set():
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.01)              # others start meanwhile
                if host in self.hang:
                    await asyncio.sleep(60)
            finally:
                self.in_flight -= 1
            if self.trusted.get(body["credentials"]["keyname"]) != body["credentials"]["keydata"]:
                return httpx.Response(401, json={"error": {"code": 3, "message": "Authentication failed"}})
            if host in self.down:
                return httpx.Response(408, json={"error": {"code": 8, "message": "Connection timed out"}})
            self.connections[uid] = host
            self._setup[uid] = self.setup
            return httpx.Response(200, json={"connection-uid": uid, "validUntil": 0})
        host = self.connections.get(request.headers.get("connection-uid", ""))
        if host is None:
            return httpx.Response(401, json={"error": {"code": 2, "message": "Invalid connection"}})
        connection = request.headers["connection-uid"]
        active = self.active.setdefault(host, set())
        if path == "/api/v1/framebuffer":
            if self._setup[connection]:
                self._setup[connection] -= 1
                return httpx.Response(503, json={"error": {"code": 5, "message": "Framebuffer not available"}})
            for name, body in self._queued.pop(connection, []):
                self._command(host, name, body)
            return httpx.Response(200, content=b"jpeg", headers={"content-type": "image/jpeg"})
        if path == "/api/v1/feature":
            if self._lag.get(host):
                self._lag[host] -= 1                   # the PC hasn't reported the change yet
            else:
                self._reported[host] = set(active)
            shown = set() if self._setup[connection] else self._reported.get(host, set())
            return httpx.Response(200, json=[{"name": name, "uid": uid, "parentUid": "", "active": name in shown}
                                             for name, uid in FEATURES.items() if name not in self.missing])
        if path.startswith("/api/v1/feature/") and method == "PUT":
            name = NAMES[path.rsplit("/", 1)[1]]
            body = json.loads(request.content)
            if self._setup[connection]:
                self._queued.setdefault(connection, []).append((name, body))
            else:
                self._command(host, name, body)
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def _command(self, host: str, name: str, body: dict) -> None:
        if body["active"]:
            self.reported_at_start.append(set(self._reported.get(host, set())))
        self._lag[host] = self.lag
        self.commands.append((host, name, body["active"], body.get("arguments")))
        if name in (SCREEN_LOCK, INPUT_LOCK):
            active = self.active.setdefault(host, set())
            (active.add if body["active"] else active.discard)(name)

    def started(self, feature: str) -> list[str]:
        return [h for h, f, a, _ in self.commands if f == feature and a]


class Monotonic:
    """Screens' clock, moved on by its sleeps, so waits for a lock take no real time."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds
        await asyncio.sleep(0)


USER = {"sessions": [{"id": 2, "domain": "MLAB", "user": "26-9001", "state": "active"}]}


@pytest.fixture
def lab(db: Database) -> Database:
    """lab-1: two PCs in use, one off, one nobody's signed in to, and the teacher's PC; lab-2: one PC.
    ogretmen1 teaches in lab-1, ogretmen2 in lab-2."""
    for room in ("lab-1", "lab-2"):
        db.add_room(room, codes.new_secret(), T0)

    def pc(name: str, room: str, address: str, status: dict = USER, seen=T0, role: str = "lab") -> None:
        db.record_checkin(name, f"{name}$@{REALM}", seen, "0.9.1", None, address, status, [])
        db.assign(name, room)
        if role != "lab":
            db.set_role(name, role)

    pc("LAB1-PC01", "lab-1", "10.0.1.11")
    pc("LAB1-PC02", "lab-1", "10.0.1.12")
    pc("LAB1-PC03", "lab-1", "10.0.1.13", seen=T0 - timedelta(hours=2))
    pc("LAB1-PC04", "lab-1", "10.0.1.14", status={"sessions": []})
    pc("LAB1-OGRETMEN", "lab-1", "10.0.1.10", role="teacher")
    pc("LAB2-PC01", "lab-2", "10.0.2.11")
    db.set_room_teachers("lab-1", ["ogretmen1"])
    db.set_room_teachers("lab-2", ["ogretmen2"])
    return db


@pytest.fixture
def action_settings(settings: Settings, tmp_path: Path) -> Settings:
    key = tmp_path / "teacher.pem"
    key.write_text(KEY)
    return dataclasses.replace(settings, veyon_webapi="http://127.0.0.1:11080", veyon_private_key=str(key),
                               admin_groups=("MLab PC Admins",), ldap_url="ldaps://dc1.example.test")


@pytest.fixture
def webapi() -> FakeWebApi:
    return FakeWebApi()


@pytest.fixture
def people() -> FakeDirectory:
    d = FakeDirectory()
    d.people["ogretmen2"] = Person("ogretmen2", "Deneme İkinci", "teacher")
    d.people["hesap-yonetici"] = Person("hesap-yonetici", "Deneme Hesap", None, accounts=True)
    return d


@pytest.fixture
def web(action_settings: Settings, lab: Database, auth, people: FakeDirectory, clock: Clock, webapi: FakeWebApi):
    mono = Monotonic()
    screens = Screens(action_settings, transport=httpx.MockTransport(webapi.handle), clock=mono, sleep=mono.sleep)
    app = create_app(action_settings, lab, auth, now=clock, directory=people, screens=screens)
    with TestClient(app, base_url="https://testserver") as client:
        yield client


def act(web: TestClient, room: str, action: str, **body):
    return web.post(f"/api/manage/rooms/{room}/actions", json={"action": action, **body}, headers=WRITE)


# --- Who, and on which PCs --------------------------------------------------------------------

def test_a_teacher_locks_their_room_and_it_is_recorded(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    sign_in(web, "ogretmen1")
    r = act(web, "lab-1", "lock")
    assert r.status_code == 200
    assert r.json() == {"action": "lock", "counts": {"done": 2, "teacher": 1, "off": 1, "empty": 1}, "results": [
        {"pc": "LAB1-OGRETMEN", "result": "teacher"}, {"pc": "LAB1-PC01", "result": "done"},
        {"pc": "LAB1-PC02", "result": "done"}, {"pc": "LAB1-PC03", "result": "off"},
        {"pc": "LAB1-PC04", "result": "empty"}]}
    # The teacher's PC, the one that's off and the empty one were never asked.
    assert sorted(webapi.sign_ins) == ["10.0.1.11", "10.0.1.12"]
    # The keyboard lock is stopped first: the two locks exclude each other.
    assert [(f, a) for h, f, a, _ in webapi.commands if h == "10.0.1.11"] == [(INPUT_LOCK, False), (SCREEN_LOCK, True)]
    change = lab.changes()[0]
    assert (change.by, change.action, change.message) == ("ogretmen1", "screens locked", None)
    assert change.detail == "lab-1 · tümü · 2 kilitlendi, 1 öğretmen bilgisayarı, 1 kapalı, 1 boş"


def test_the_locks_exclude_each_other_and_unlock_stops_both(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "bt-yonetici")
    act(web, "lab-1", "lock")
    assert act(web, "lab-1", "input-lock").json()["counts"]["done"] == 2
    assert webapi.active["10.0.1.11"] == {INPUT_LOCK}
    r = act(web, "lab-1", "unlock")
    # Unlocking doesn't skip a PC nobody's signed in to.
    assert r.json()["counts"] == {"done": 3, "teacher": 1, "off": 1}
    assert webapi.active["10.0.1.11"] == set()
    assert [(f, a) for h, f, a, _ in webapi.commands if h == "10.0.1.14"] == [(SCREEN_LOCK, False), (INPUT_LOCK, False)]


def test_only_the_ticked_pcs_and_never_the_teachers(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    sign_in(web, "ogretmen1")
    r = act(web, "lab-1", "reboot", pcs=["lab1-pc02", "LAB1-OGRETMEN"])
    assert r.json()["results"] == [{"pc": "LAB1-OGRETMEN", "result": "teacher"}, {"pc": "LAB1-PC02", "result": "done"}]
    assert webapi.started("Reboot") == ["10.0.1.12"]
    assert lab.changes()[0].detail == "lab-1 · LAB1-OGRETMEN, LAB1-PC02 · 1 yeniden başlatıldı, 1 öğretmen bilgisayarı"
    # A PC of another room, even one the user may see, is refused as a whole.
    r = act(web, "lab-1", "reboot", pcs=["LAB1-PC01", "LAB2-PC01"])
    assert r.status_code == 404 and "LAB2-PC01" in r.json()["error"]
    assert webapi.started("Reboot") == ["10.0.1.12"]


def test_rooms_are_checked_on_every_request(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "ogretmen1")
    assert act(web, "lab-2", "shutdown").status_code == 404                       # another teacher's room
    assert web.post("/api/manage/rooms/lab-1/actions", json={"action": "lock"}).status_code == 403   # no header
    assert act(web, "lab-1", "format-c").status_code == 400
    assert act(web, "lab-1", "lock", pcs="LAB1-PC01").status_code == 400
    sign_in(web, "hesap-yonetici")                                                  # no lab role
    assert act(web, "lab-1", "lock").status_code == 403
    sign_in(web, "bt-yonetici")                                                     # admins: every room
    assert act(web, "lab-2", "shutdown").json()["counts"] == {"done": 1}
    assert webapi.started("PowerDown") == ["10.0.2.11"]


def test_sign_outs_skip_empty_pcs_restarts_dont(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    sign_in(web, "ogretmen1")
    assert act(web, "lab-1", "logoff").json()["counts"] == {"done": 2, "teacher": 1, "off": 1, "empty": 1}
    assert lab.changes()[0].detail == "lab-1 · tümü · 2 oturum kapatıldı, 1 öğretmen bilgisayarı, 1 kapalı, 1 boş"
    assert act(web, "lab-1", "shutdown").json()["counts"] == {"done": 3, "teacher": 1, "off": 1}
    assert sorted(webapi.started("UserLogoff")) == ["10.0.1.11", "10.0.1.12"]


def test_without_a_key_a_pc_is_skipped(web: TestClient, webapi: FakeWebApi, action_settings: Settings) -> None:
    Path(action_settings.veyon_private_key).unlink()
    sign_in(web, "ogretmen1")
    assert act(web, "lab-1", "lock").json()["counts"] == {"teacher": 1, "off": 1, "nokey": 3}
    assert webapi.sign_ins == []


# --- Messages, sites and programs --------------------------------------------------------------

def test_a_message_is_escaped_titled_with_the_sender_and_kept_a_week(
        web: TestClient, webapi: FakeWebApi, lab: Database, clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    sign_in(web, "ogretmen1")
    text = "Çalışmanızı kaydedin, <b>şimdi</b> & çıkın.\r\nİyi günler"
    r = act(web, "lab-1", "message", text=text)
    assert r.json()["counts"] == {"done": 2, "teacher": 1, "off": 1, "empty": 1}
    (_, _, _, arguments), *_ = [c for c in webapi.commands if c[1] == "TextMessage"]
    assert arguments == {"text": "Çalışmanızı kaydedin, &lt;b&gt;şimdi&lt;/b&gt; &amp; çıkın.<br>İyi günler",
                         "title": "Deneme Öğretmen", "icon": 1}
    change = lab.changes()[0]
    assert change.action == "message sent" and "Çalışmanızı" not in change.detail and change.message
    assert not any("Çalışmanızı" in record.getMessage() for record in caplog.records)

    # The sender and admins read it; another teacher doesn't.
    mine = web.get("/api/manage/messages").json()["messages"]
    assert [(m["room"], m["text"]) for m in mine] == [("lab-1", "Çalışmanızı kaydedin, <b>şimdi</b> & çıkın.\nİyi günler")]
    assert web.get(f"/api/manage/messages/{change.message}").status_code == 200
    sign_in(web, "ogretmen2")
    assert web.get(f"/api/manage/messages/{change.message}").status_code == 404
    assert web.get("/api/manage/messages").json() == {"messages": []}
    sign_in(web, "bt-yonetici")
    assert web.get(f"/api/manage/messages/{change.message}").json()["text"].startswith("Çalışmanızı")
    assert web.get("/api/manage/changes").json()["changes"][0]["message"] == change.message

    # A week later it's gone: no longer offered, and deleted at the next message.
    clock.t += timedelta(days=7, minutes=1)
    sign_in(web, "bt-yonetici")
    assert web.get(f"/api/manage/messages/{change.message}").status_code == 404
    assert web.get("/api/manage/changes").json()["changes"][0]["message"] is None
    act(web, "lab-2", "message", text="Deneme")
    assert [m.room for m in lab.messages("ogretmen1", T0 - timedelta(days=30))] == []


@pytest.mark.parametrize("text", ["", "   ", "x" * 501, 5, None])
def test_messages_have_text_of_at_most_500(web: TestClient, webapi: FakeWebApi, text) -> None:
    sign_in(web, "ogretmen1")
    assert act(web, "lab-1", "message", text=text).status_code == 400
    assert webapi.sign_ins == []


def test_a_site_opens_with_https_and_only_its_host_is_kept(
        web: TestClient, webapi: FakeWebApi, lab: Database, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    sign_in(web, "ogretmen1")
    r = act(web, "lab-1", "website", url="  eba.gov.tr/ders?ogrenci=26-9001 ", pcs=["LAB1-PC01"])
    assert r.json()["counts"] == {"done": 1}
    assert [a for _, f, _, a in webapi.commands if f == "OpenWebsite"] == [
        {"websiteUrls": ["https://eba.gov.tr/ders?ogrenci=26-9001"]}]
    assert lab.changes()[0].detail == "lab-1 · LAB1-PC01 · eba.gov.tr · 1 açıldı"
    assert not any("ogrenci=" in record.getMessage() for record in caplog.records)
    for bad in ("file:///C:/Windows", "javascript:alert(1)", "ms-settings:network", "ftp://example.test",
                "https://user@example.test", "//example.test", "", "a b.example.test"):
        assert act(web, "lab-1", "website", url=bad).status_code == 400, bad


def test_website_addresses() -> None:
    assert actions.website("eba.gov.tr") == ("https://eba.gov.tr", "eba.gov.tr")
    assert actions.website("HTTP://Example.TEST:8080/a") == ("HTTP://Example.TEST:8080/a", "example.test")
    assert actions.website("localhost:3000/x") == ("https://localhost:3000/x", "localhost")
    assert actions.website("http://10.0.0.9/") == ("http://10.0.0.9/", "10.0.0.9")
    assert actions.website("https://[fd00::9]/") == ("https://[fd00::9]/", "fd00::9")
    assert actions.website("örnek.example.test") == ("https://örnek.example.test", "örnek.example.test")
    for bad in ("mailto:a@example.test", "https://example.test\\@evil.test", "https://exa mple.test",
                "https://example.test:port", "https://", "data:text/html,x", "https://-x.example.test"):
        assert actions.website(bad) is None, bad


def test_programs_come_only_from_the_admins_list(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    command = r'"C:\Program Files\GeoGebra\GeoGebra.exe" --lang=tr'
    sign_in(web, "ogretmen1")
    assert web.post("/api/manage/programs", json={"name": "GeoGebra", "command": command},
                    headers=WRITE).status_code == 403
    sign_in(web, "bt-yonetici")
    r = web.post("/api/manage/programs", json={"name": " GeoGebra ", "command": command}, headers=WRITE)
    assert r.status_code == 201 and r.json()["name"] == "GeoGebra"
    program = r.json()["id"]
    assert web.post("/api/manage/programs", json={"name": "geogebra", "command": "x.exe"}, headers=WRITE).status_code == 409
    for bad in ({"name": "", "command": "x.exe"}, {"name": "X", "command": ""}, {"name": "X", "command": '"C:\\x.exe'},
                {"name": "X", "command": "a.exe\nb.exe"}, {"name": "X" * 65, "command": "x.exe"}):
        assert web.post("/api/manage/programs", json=bad, headers=WRITE).status_code == 400, bad

    lab.record_start_menu("LAB1-PC01", [("GeoGebra", command), ("Draw", '"C:\\Draw\\draw.exe"')])
    assert web.get("/api/manage/programs/found").json() == {
        "programs": [{"name": "Draw", "command": '"C:\\Draw\\draw.exe"', "pcs": 1}]}

    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/programs/found").status_code == 403
    assert [p["name"] for p in web.get("/api/manage/programs").json()["programs"]] == ["GeoGebra"]
    # A command line in the request is never run: only the list's entry, by its ID.
    r = act(web, "lab-1", "program", program=program, command="cmd.exe /c del", applications=["cmd.exe"])
    assert r.json()["counts"]["done"] == 2
    assert {json.dumps(a) for _, f, _, a in webapi.commands if f == "StartApp"} == {
        json.dumps({"applications": [command]})}
    assert lab.changes()[0].detail == "lab-1 · tümü · GeoGebra · 2 başlatıldı, 1 öğretmen bilgisayarı, 1 kapalı, 1 boş"
    assert act(web, "lab-1", "program", program=program + 1).status_code == 404
    assert act(web, "lab-1", "program", program=str(program)).status_code == 404

    sign_in(web, "bt-yonetici")
    assert web.delete(f"/api/manage/programs/{program}", headers=WRITE).json() == {"removed": program}
    assert web.delete(f"/api/manage/programs/{program}", headers=WRITE).status_code == 404
    assert [(c.action, c.detail) for c in lab.changes() if c.action.startswith("program ")][:3] == [
        ("program removed", "GeoGebra"), ("program started", lab.changes()[1].detail),
        ("program added", f"GeoGebra: {command}")]
    # A new entry never takes an old one's ID, so an old page can't start it by mistake.
    r = web.post("/api/manage/programs", json={"name": "Not Defteri", "command": "notepad.exe"}, headers=WRITE)
    assert r.json()["id"] > program


# --- How the server runs one ---------------------------------------------------------------------

def test_an_actions_own_connection_is_closed_one_the_screens_had_is_kept(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "ogretmen1")
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 200   # someone watches PC01
    act(web, "lab-1", "message", text="Merhaba")
    assert sorted(webapi.sign_ins) == ["10.0.1.11", "10.0.1.12"]           # PC01's connection was shared
    assert webapi.sign_outs == ["10.0.1.12"]                                # PC02's was the action's own
    assert sorted(webapi.connections.values()) == ["10.0.1.11"]
    assert web.get("/api/manage/pcs/LAB1-PC01/screen").status_code == 200
    assert len(webapi.sign_ins) == 2


def test_pcs_that_dont_answer_are_reported_and_left_alone(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    webapi.down.add("10.0.1.12")
    sign_in(web, "ogretmen1")
    r = act(web, "lab-1", "lock")
    assert r.json()["counts"] == {"done": 1, "teacher": 1, "off": 1, "empty": 1, "unreachable": 1}
    assert {"pc": "LAB1-PC02", "result": "unreachable", "error": "bilgisayara ulaşılamıyor"} in r.json()["results"]
    act(web, "lab-1", "unlock")                                # within 30 s: not asked again
    assert webapi.sign_ins.count("10.0.1.12") == 1
    assert lab.changes()[1].detail.endswith("1 kilitlendi, 1 öğretmen bilgisayarı, 1 kapalı, 1 boş, 1 ulaşılamadı")


def test_a_feature_veyon_lacks_or_a_lock_the_pc_never_reports_fails(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "ogretmen1")
    webapi.missing.add("PowerDown")
    r = act(web, "lab-1", "shutdown", pcs=["LAB1-PC01"])
    assert r.json()["results"] == [{"pc": "LAB1-PC01", "result": "failed", "error": "Veyon'da PowerDown yok"}]
    webapi.lag = 2                                             # the PC says so a moment later: fine
    assert act(web, "lab-1", "lock", pcs=["LAB1-PC01"]).json()["counts"] == {"done": 1}
    webapi.lag = 100                                           # never, within 3 s
    r = act(web, "lab-1", "unlock", pcs=["LAB1-PC01"])
    assert r.json()["results"] == [{"pc": "LAB1-PC01", "result": "failed", "error": "bilgisayar kilidi bildirmedi"}]


def test_nothing_is_sent_or_believed_before_the_connection_is_up(web: TestClient, webapi: FakeWebApi) -> None:
    """The WebAPI answers the sign-in before the PC's connection is up. Until then it shows no active
    features, and closing it drops the commands: an unlock looked done while the PC stayed locked."""
    sign_in(web, "ogretmen1")
    webapi.setup = 10
    assert act(web, "lab-1", "lock", pcs=["LAB1-PC01"]).json()["counts"] == {"done": 1}
    assert webapi.active["10.0.1.11"] == {SCREEN_LOCK}
    assert act(web, "lab-1", "unlock", pcs=["LAB1-PC01"]).json()["counts"] == {"done": 1}
    assert webapi.active["10.0.1.11"] == set()
    act(web, "lab-1", "message", pcs=["LAB1-PC01"], text="Merhaba")
    assert webapi.started("TextMessage") == ["10.0.1.11"]
    assert webapi.connections == {}


def test_one_lock_is_gone_before_the_other_starts(web: TestClient, webapi: FakeWebApi) -> None:
    """The keyboard lock shows the screen as it was when it started: the padlock, if that's still there."""
    sign_in(web, "ogretmen1")
    act(web, "lab-1", "lock", pcs=["LAB1-PC01"])
    webapi.lag = 3
    webapi.reported_at_start.clear()
    assert act(web, "lab-1", "input-lock", pcs=["LAB1-PC01"]).json()["counts"] == {"done": 1}
    assert webapi.reported_at_start == [set()]


def test_a_connection_that_never_comes_up_is_unreachable(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "ogretmen1")
    webapi.setup = 10_000
    r = act(web, "lab-1", "reboot", pcs=["LAB1-PC01"])
    assert r.json()["results"] == [{"pc": "LAB1-PC01", "result": "unreachable", "error": "bilgisayar yanıt vermedi"}]
    assert webapi.commands == [] and webapi.connections == {}


def test_eight_pcs_at_a_time(web: TestClient, webapi: FakeWebApi, lab: Database) -> None:
    for n in range(5, 25):
        name = f"LAB1-PC{n:02d}"
        lab.record_checkin(name, f"{name}$@{REALM}", T0, "0.9.1", None, f"10.0.1.{100 + n}", USER, [])
        lab.assign(name, "lab-1")
    sign_in(web, "ogretmen1")
    assert act(web, "lab-1", "lock").json()["counts"]["done"] == 22
    assert webapi.most_in_flight == actions.SLOTS


def test_whats_left_at_30_seconds_is_a_timeout(web: TestClient, webapi: FakeWebApi,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "ACTION_SECONDS", 0.5)
    webapi.hang.add("10.0.1.12")
    sign_in(web, "ogretmen1")
    r = act(web, "lab-1", "message", text="Merhaba")
    assert r.json()["counts"] == {"done": 1, "teacher": 1, "off": 1, "empty": 1, "timeout": 1}
    assert {"pc": "LAB1-PC02", "result": "timeout", "error": "30 saniyede bitmedi"} in r.json()["results"]


def test_one_action_per_room_at_a_time(web: TestClient, webapi: FakeWebApi) -> None:
    sign_in(web, "ogretmen1")
    webapi.gate = threading.Event()
    first: list = []
    worker = threading.Thread(target=lambda: first.append(act(web, "lab-1", "lock")))
    worker.start()
    try:
        assert webapi.entered.wait(5)
        r = act(web, "lab-1", "unlock")
        assert r.status_code == 409 and r.json()["error"] == "Bu derslikte bir işlem sürüyor."
    finally:
        webapi.gate.set()
        worker.join(10)
    assert first[0].status_code == 200


def test_without_the_webapi_there_are_no_room_actions(lab: Database, settings: Settings, auth, clock: Clock,
                                                      people: FakeDirectory) -> None:
    client = TestClient(create_app(settings, lab, auth, now=clock, directory=people), base_url="https://testserver")
    sign_in(client, "ogretmen1")
    assert act(client, "lab-1", "lock").status_code == 404


def test_message_text_is_cleaned() -> None:
    assert actions.message_text("  a\r\nb\rc\u202e\x07 ") == "a\nb\nc"
    assert actions.message_text("ş" * 500) == "ş" * 500
    assert actions.message_html("a < b\n\"c\"") == "a &lt; b<br>\"c\""
