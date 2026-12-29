"""The dashboard's API (ADR 0009): Kerberos sign-in, roles from AD groups, teachers limited to their
rooms, every change recorded."""

from __future__ import annotations

import dataclasses
import time
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import catalog, codes, winget
from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.db import Activity, App, Database, Event, InstalledApp, iso
from mlab_pcs.devices import WORKDAY
from mlab_pcs.manage import COOKIE
from mlab_pcs.staff import Person

from conftest import REALM, T0

STUDENT = "MLAB\\25-1409"


class FakeDirectory:
    def __init__(self) -> None:
        self.people = {
            "bt-yonetici": Person("bt-yonetici", "Deneme Yönetici", "admin"),
            "ogretmen1": Person("ogretmen1", "Deneme Öğretmen", "teacher"),
            "25-1409": Person("25-1409", "25-1409", None),
        }
        self.down = False
        self.asked: list[str] = []

    def lookup(self, account: str) -> Person | None:
        self.asked.append(account)
        if self.down:
            from mlab_pcs.staff import DirectoryError
            raise DirectoryError("DC unreachable")
        return self.people.get(account.lower())

    def states(self, accounts: list[str]) -> dict[str, Person]:
        return {a.lower(): person for a in accounts if (person := self.lookup(a))}

    def staff(self, accounts: bool = False) -> list[Person]:
        return [p for p in self.people.values() if p.role or (accounts and p.accounts)]


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def istanbul(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TZ", "Europe/Istanbul")  # "today" is the server's local day
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def directory() -> FakeDirectory:
    return FakeDirectory()


@pytest.fixture
def world(db: Database) -> Database:
    """Two rooms with a PC each; ogretmen1 teaches in lab-1 only."""
    for room in ("lab-1", "lab-2"):
        db.add_room(room, codes.new_secret(), T0)
    for pc, room in (("LAB1-PC01", "lab-1"), ("LAB2-PC01", "lab-2")):
        db.record_checkin(pc, f"{pc}$@{REALM}", T0, "0.7.0", None, "10.0.0.5",
                          {"sessions": [{"id": 2, "domain": "MLAB", "user": "25-1409", "state": "active"}]}, [])
        db.assign(pc, room)
    db.set_room_teachers("lab-1", ["ogretmen1"])
    return db


@pytest.fixture
def client(settings: Settings, world: Database, auth, directory: FakeDirectory, clock: Clock) -> TestClient:
    return TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")


def sign_in(client: TestClient, account: str):
    return client.get("/api/manage/login", headers={"Authorization": f"Negotiate {account}@{REALM}"})


WRITE = {"X-MLab-Dashboard": "1"}


def test_sign_in_asks_for_kerberos_and_sets_a_cookie(client: TestClient) -> None:
    r = client.get("/api/manage/login")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Negotiate"
    assert client.get("/api/manage/me").status_code == 401  # no challenge outside /login
    assert client.get("/api/manage/app").json() == {"origins": []}  # no password sign-in, no other site

    r = sign_in(client, "ogretmen1")
    assert r.status_code == 200
    assert r.json() == {"account": "ogretmen1", "name": "Deneme Öğretmen", "role": "teacher", "rooms": ["lab-1"],
                        "activity": {"on": [], "allowed": ["sessions", "apps", "web"], "days": 14},
                        "accounts": {"on": False, "admin": False}, "screens": False, "teacherApp": False,
                        "updates": False, "files": False, "apps": [], "photo": None, "master": False,
                        "mustAddSecondFactor": False, "remote": False, "strong": False}
    cookie = r.headers["set-cookie"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax")) and "Max-Age" not in cookie   # until the browser closes
    assert r.headers["www-authenticate"] == "Negotiate bXV0dWFs"  # mutual authentication
    assert client.get("/api/manage/me").json()["account"] == "ogretmen1"
    assert client.get("/api/manage/login").json()["account"] == "ogretmen1"  # the cookie, without a new ticket

    # Someone else at the same browser: their ticket wins, and the old session ends.
    old = client.cookies[COOKIE]
    assert sign_in(client, "bt-yonetici").json()["role"] == "admin"
    stale = TestClient(client.app, base_url="https://testserver", cookies={COOKIE: old})
    assert stale.get("/api/manage/me").status_code == 401


def test_only_teachers_and_admins_of_the_realm_get_in(client: TestClient, directory: FakeDirectory) -> None:
    assert sign_in(client, "25-1409").status_code == 403          # a student
    assert sign_in(client, "nobody").status_code == 403
    r = client.get("/api/manage/login", headers={"Authorization": f"Negotiate LAB1-PC01$@{REALM}"})
    assert r.status_code == 403                                     # a computer
    r = client.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@OTHER.REALM"})
    assert r.status_code == 403
    directory.down = True
    assert sign_in(client, "ogretmen1").status_code == 503
    assert COOKIE not in client.cookies


def test_without_groups_the_dashboard_is_off(settings: Settings, world: Database, auth) -> None:
    client = TestClient(create_app(settings, world, auth, now=lambda: T0), base_url="https://testserver")
    assert sign_in(client, "bt-yonetici").status_code == 503


def test_sessions_expire_and_end_at_sign_out(client: TestClient, clock: Clock, world: Database) -> None:
    sign_in(client, "ogretmen1")
    clock.t = T0 + WORKDAY - timedelta(seconds=1)
    assert client.get("/api/manage/me").status_code == 200
    clock.t = T0 + WORKDAY
    assert client.get("/api/manage/me").status_code == 401
    sign_in(client, "ogretmen1")
    assert client.get("/api/manage/me").status_code == 200
    assert client.post("/api/manage/logout").status_code == 200
    assert client.get("/api/manage/me").status_code == 401
    # The database holds only hashes of the session IDs.
    with world.connect() as conn:
        assert all(len(row[0]) == 64 for row in conn.execute("SELECT id_hash FROM web_session"))


def test_teachers_see_their_rooms_only_and_change_nothing(client: TestClient) -> None:
    sign_in(client, "ogretmen1")
    pcs = client.get("/api/manage/pcs").json()["pcs"]
    assert [(p["name"], p["room"], p["users"], p["online"]) for p in pcs] == [("LAB1-PC01", "lab-1", ["25-1409"], True)]
    assert pcs[0]["veyonHost"]  # where Veyon reaches it, for the teacher program's button
    assert [r["name"] for r in client.get("/api/manage/rooms").json()["rooms"]] == ["lab-1"]
    assert client.get("/api/manage/pcs/LAB2-PC01/apps").status_code == 404

    for method, path, body in (("PATCH", "/api/manage/pcs/LAB1-PC01", {"role": "teacher"}),
                               ("PUT", "/api/manage/rooms/lab-1/teachers", {"teachers": []}),
                               ("POST", "/api/manage/rooms", {"name": "lab-9"}), ("DELETE", "/api/manage/rooms/lab-1", None),
                               ("PUT", "/api/manage/activity/switch", {"on": ["web"]}),
                               ("POST", "/api/manage/apps", {"id": "Example.Zipper"}),
                               ("DELETE", "/api/manage/apps/Example.Zipper", None)):
        assert client.request(method, path, json=body, headers=WRITE).status_code == 403, path
    for path in ("/api/manage/changes", "/api/manage/staff", "/api/manage/activity/lookups", "/api/manage/jobs",
                 "/api/manage/pcs/LAB1-PC01/events"):
        assert client.get(path).status_code == 403, path


def test_changes_need_the_dashboard_header(client: TestClient) -> None:
    sign_in(client, "bt-yonetici")
    assert client.put("/api/manage/activity/switch", json={"on": ["sessions"]}).status_code == 403
    assert client.put("/api/manage/activity/switch", json={"on": ["sessions"]}, headers=WRITE).status_code == 200


def test_admins_manage_pcs_and_rooms_and_every_change_is_recorded(client: TestClient, world: Database) -> None:
    sign_in(client, "bt-yonetici")
    assert len(client.get("/api/manage/pcs").json()["pcs"]) == 2
    r = client.patch("/api/manage/pcs/lab2-pc01", json={"room": "lab-1", "role": "teacher"}, headers=WRITE)
    assert r.status_code == 200 and (r.json()["room"], r.json()["role"]) == ("lab-1", "teacher")
    assert client.patch("/api/manage/pcs/LAB2-PC01", json={"room": "nowhere"}, headers=WRITE).status_code == 400
    assert client.patch("/api/manage/pcs/GHOST", json={"room": None}, headers=WRITE).status_code == 404

    r = client.put("/api/manage/rooms/lab-2/teachers", json={"teachers": ["ogretmen1", "OGRETMEN1", "ogretmen2"]},
                   headers=WRITE)
    assert r.json() == {"name": "lab-2", "teachers": ["OGRETMEN1", "ogretmen2"]}
    assert client.put("/api/manage/rooms/lab-2/teachers", json={"teachers": ["a,b"]}, headers=WRITE).status_code == 400
    assert world.teacher_rooms("ogretmen1") == ["lab-1", "lab-2"]

    changes = client.get("/api/manage/changes").json()["changes"]
    assert [(c["by"], c["action"], c["detail"]) for c in changes] == [
        ("bt-yonetici", "room's teachers set", "lab-2: OGRETMEN1, ogretmen2"),
        ("bt-yonetici", "PC changed", "LAB2-PC01: derslik lab-1, öğretmen bilgisayarı"),
    ]
    assert [p["account"] for p in client.get("/api/manage/staff").json()["staff"]] == ["bt-yonetici", "ogretmen1"]


def add_activity(db: Database, clock: Clock) -> None:
    db.record_checkin("LAB1-PC01", "p", clock.t, "0.7.0", None, None, {}, [], activity=[
        Activity("old", "LAB1-PC01", STUDENT, iso(T0 - timedelta(days=2)), "web", "eba.gov.tr", "Edge"),
        Activity("a", "LAB1-PC01", STUDENT, iso(T0 - timedelta(minutes=1)), "sign-in", STUDENT),
        Activity("b", "LAB1-PC01", STUDENT, iso(T0 + timedelta(minutes=1)), "web", "youtube.com", "Google Chrome"),
    ])
    db.record_checkin("LAB2-PC01", "p", clock.t, "0.7.0", None, None, {}, [], activity=[
        Activity("c", "LAB2-PC01", STUDENT, iso(T0), "web", "example.com", "Google Chrome"),
    ])


def test_teachers_read_their_rooms_activity_for_today_and_each_read_is_recorded(
        client: TestClient, world: Database, clock: Clock) -> None:
    world.set_activity_parts(("sessions", "apps", "web"))
    add_activity(world, clock)

    sign_in(client, "ogretmen1")
    r = client.get("/api/manage/activity?since=2020-01-01T00:00:00Z").json()
    assert [e["id"] for e in r["entries"]] == ["a", "b"]            # not lab-2's, not the day before
    assert r["limited"] and r["since"] == "2025-12-05T21:00:00Z"    # midnight in Istanbul
    assert [e["id"] for e in client.get("/api/manage/activity?kind=web").json()["entries"]] == ["b"]
    assert client.get("/api/manage/activity?kind=screens").status_code == 400

    sign_in(client, "bt-yonetici")
    assert [e["id"] for e in client.get("/api/manage/activity").json()["entries"]] == ["old", "a", "c", "b"]
    lookups = client.get("/api/manage/activity/lookups").json()["lookups"]
    assert [(x["by"], x["rows"]) for x in lookups] == [
        ("bt-yonetici (dashboard)", 4), ("ogretmen1 (dashboard)", 1), ("ogretmen1 (dashboard)", 2)]


def test_switching_a_part_off_deletes_its_entries_at_once(client: TestClient, world: Database, clock: Clock) -> None:
    world.set_activity_parts(("sessions", "web"))
    add_activity(world, clock)
    sign_in(client, "bt-yonetici")
    r = client.put("/api/manage/activity/switch", json={"on": ["sessions"]}, headers=WRITE).json()
    assert r["on"] == ["sessions"] and r["deleted"] == 3
    assert [a.kind for a in world.activity()] == ["sign-in"]
    assert client.get("/api/manage/changes").json()["changes"][0]["detail"] == "oturumlar"


def test_the_servers_lock_beats_the_switch(settings: Settings, world: Database, auth, directory, clock) -> None:
    locked = dataclasses.replace(settings, activity_allowed=())
    client = TestClient(create_app(locked, world, auth, now=clock, directory=directory), base_url="https://testserver")
    sign_in(client, "bt-yonetici")
    assert client.put("/api/manage/activity/switch", json={"on": ["web"]}, headers=WRITE).status_code == 403
    assert client.put("/api/manage/activity/switch", json={"on": []}, headers=WRITE).status_code == 200
    assert client.get("/api/manage/me").json()["activity"]["allowed"] == []


def test_apps_are_added_in_the_background_and_removed(client: TestClient, world: Database, settings: Settings,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    package = winget.Package("Example.Zipper", "Zipper", "2.1")
    monkeypatch.setattr(catalog, "pick", lambda db, s, target, pc, version: catalog.Pick(package, version or "2.1", None))

    def fake_add(db, s, chosen, report):
        report("downloaded")
        app = App(chosen.package.id, chosen.package.name, chosen.version, "a" * 64, "exe", "/S", None,
                  "https://example.org/zipper.exe", iso(T0))
        db.put_app(app)
        return app
    monkeypatch.setattr(catalog, "add", fake_add)
    monkeypatch.setattr(catalog, "search", lambda s, text, limit: [package])

    sign_in(client, "bt-yonetici")
    assert client.post("/api/manage/apps", json={}, headers=WRITE).status_code == 400
    r = client.post("/api/manage/apps", json={"id": "Example.Zipper"}, headers=WRITE)
    assert r.status_code == 202
    client.app.state.jobs.wait()
    job = client.get("/api/manage/jobs").json()["jobs"][0]
    assert (job["state"], job["label"], job["lines"]) == ("done", "Zipper 2.1 ekleniyor", ["downloaded"])
    apps = client.get("/api/manage/apps").json()["apps"]
    assert [(a["id"], a["onPcs"], a["ofPcs"]) for a in apps] == [("Example.Zipper", None, 0)]
    assert client.get("/api/manage/apps/search?q=zip").json()["packages"][0]["inCatalog"] is True

    assert client.delete("/api/manage/apps/Example.Zipper", headers=WRITE).status_code == 200
    assert client.delete("/api/manage/apps/Example.Zipper", headers=WRITE).status_code == 404
    assert [c["action"] for c in client.get("/api/manage/changes").json()["changes"]] == ["app removed", "app added"]


def test_apps_show_where_they_are_installing_and_why_they_failed(client: TestClient, world: Database,
                                                                 clock: Clock) -> None:
    world.put_app(App("Example.Zipper", "Zipper", "2.1", "a" * 64, "exe", "/S", "ZipperKey",
                      "https://example.org/zipper.exe", iso(T0)))

    def events(pc: str, *items: tuple[str, str, dict[str, str]]) -> None:
        world.record_checkin(pc, f"{pc}$@{REALM}", clock.t, "0.7.0", None, "10.0.0.5", {},
                             [Event(f"{pc}-{kind}-{at}", pc, at, kind, data) for at, kind, data in items])

    zipper = {"id": "Example.Zipper", "version": "2.1"}
    events("LAB1-PC01", (iso(T0), "app-installing", zipper))
    events("LAB2-PC01", (iso(T0), "app-installing", zipper),
           (iso(T0 + timedelta(seconds=40)), "app-failed", {**zipper, "error": "the installer exited with code 1603"}))
    # An older version's failure, and another app, don't count.
    events("LAB3-PC01", (iso(T0), "app-failed", {"id": "Example.Zipper", "version": "2.0", "error": "old"}),
           (iso(T0), "app-installing", {"id": "Example.Other", "version": "1"}))

    def zip_row() -> dict:
        return next(a for a in client.get("/api/manage/apps").json()["apps"] if a["id"] == "Example.Zipper")

    sign_in(client, "bt-yonetici")
    row = zip_row()
    assert (row["installing"], row["failed"]) == (1, 1)
    assert row["failures"] == [{"pc": "LAB2-PC01", "error": "the installer exited with code 1603"}]

    # A PC that went quiet mid-install isn't installing any more; a failure stays until it's fixed.
    clock.t = T0 + timedelta(minutes=10)
    assert (zip_row()["installing"], zip_row()["failed"]) == (0, 1)
    world.record_checkin("LAB2-PC01", f"LAB2-PC01$@{REALM}", clock.t, "0.7.0", None, "10.0.0.5", {}, [],
                         [InstalledApp("ZipperKey", "Zipper", "2.1", "Example")])
    assert zip_row()["failed"] == 0

    events("LAB1-PC01", (iso(clock.t), "app-failed", {**zipper, "error": "no disk space"}))
    other = TestClient(client.app, base_url="https://testserver")
    sign_in(other, "ogretmen1")
    row = next(a for a in other.get("/api/manage/apps").json()["apps"] if a["id"] == "Example.Zipper")
    assert (row["failed"], row["failures"]) == (1, [])


def test_a_failed_job_says_why(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_such(*args):
        raise catalog.CatalogError("no winget package Nope.Nope")
    monkeypatch.setattr(catalog, "pick", no_such)
    sign_in(client, "bt-yonetici")
    client.post("/api/manage/apps", json={"id": "Nope.Nope"}, headers=WRITE)
    client.app.state.jobs.wait()
    job = client.get("/api/manage/jobs").json()["jobs"][0]
    assert (job["state"], job["message"]) == ("failed", "no winget package Nope.Nope")


def test_the_built_dashboard_is_served_with_security_headers(settings: Settings, world: Database, auth,
                                                             tmp_path: Path) -> None:
    site = tmp_path / "out"
    (site / "pcs").mkdir(parents=True)
    (site / "index.html").write_text("<html>dashboard</html>")
    (site / "pcs" / "index.html").write_text("<html>pcs</html>")
    client = TestClient(create_app(dataclasses.replace(settings, dashboard_dir=str(site)), world, auth,
                                   now=lambda: T0), base_url="https://testserver")
    r = client.get("/pcs/")
    assert r.text == "<html>pcs</html>"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in client.get("/api/agent/wallpaper").headers  # agents' API: untouched
    assert client.get("/api/manage/me").headers["content-security-policy"]


def test_dashboard_settings_are_checked(settings: Settings, tmp_path: Path) -> None:
    on = dataclasses.replace(settings, teacher_groups=("MLab Teachers",))
    assert "MLAB_PCS_LDAP_URL must be an ldaps:// address of a domain controller" in on.dashboard_problems()
    assert dataclasses.replace(on, ldap_url="ldaps://dc1.ad.mlab.test").dashboard_problems() == []
    assert dataclasses.replace(settings, admin_groups=("a/b",)).dashboard_problems()
    assert dataclasses.replace(settings, dashboard_dir=str(tmp_path)).dashboard_problems()  # no index.html
    assert settings.base_dn() == "DC=ad,DC=mlab,DC=test"


def test_staff_download_the_program(settings: Settings, world: Database, auth, directory: FakeDirectory,
                                    clock: Clock, tmp_path) -> None:
    """ADR 0014: from the dashboard, for staff's own Windows PCs."""
    program = tmp_path / "mlab-teacher-0.1.0.exe"
    program.write_bytes(b"synthetic teacher program")
    client = TestClient(create_app(dataclasses.replace(settings, teacher_app=str(program)), world, auth, now=clock,
                                   directory=directory), base_url="https://testserver")
    assert client.get("/api/manage/teacher-app").status_code == 401
    assert sign_in(client, "ogretmen1").json()["teacherApp"] is True
    r = client.get("/api/manage/teacher-app")
    assert r.content == b"synthetic teacher program"
    assert r.headers["content-disposition"] == 'attachment; filename="mlab-teacher-0.1.0.exe"'


def test_the_general_role_needs_a_new_enough_agent(client: TestClient, world: Database) -> None:
    sign_in(client, "bt-yonetici")
    pc = "/api/manage/pcs/LAB1-PC01"
    r = client.patch(pc, json={"room": None, "role": "general"}, headers=WRITE)
    assert r.status_code == 409 and world.pc("LAB1-PC01").room == "lab-1"   # nothing half done
    world.record_checkin("LAB1-PC01", f"LAB1-PC01$@{REALM}", T0, "0.14.0", None, "10.0.0.5", {"signInLimited": True}, [])
    r = client.patch(pc, json={"role": "general"}, headers=WRITE)
    assert r.status_code == 200 and (r.json()["role"], r.json()["signInLimited"]) == ("general", True)
    assert client.patch(pc, json={"role": "boss"}, headers=WRITE).status_code == 400


def test_admins_add_and_remove_rooms(client: TestClient, world: Database) -> None:
    sign_in(client, "bt-yonetici")
    r = client.post("/api/manage/rooms", json={"name": "lab-9"}, headers=WRITE)
    assert r.status_code == 201 and r.json() == {"name": "lab-9", "pcs": 0, "teachers": []}
    room = world.room("lab-9")
    assert room is not None and room.secret and room.veyon_key and room.secret != world.room("lab-1").secret
    assert room.secret not in r.text
    assert client.post("/api/manage/rooms", json={"name": "lab-9"}, headers=WRITE).status_code == 409
    assert world.room("lab-9").secret == room.secret
    for bad in ("Lab 9", "", "-lab", "none", "ğ", "a" * 33, 9, None):
        assert client.post("/api/manage/rooms", json={"name": bad}, headers=WRITE).status_code == 400, bad
    assert client.post("/api/manage/rooms", json={"name": "lab-10"}).status_code == 403  # not from our page

    assert client.patch("/api/manage/pcs/LAB1-PC01", json={"room": "lab-9"}, headers=WRITE).status_code == 200
    assert client.delete("/api/manage/rooms/lab-9", headers=WRITE).status_code == 200
    assert client.delete("/api/manage/rooms/lab-9", headers=WRITE).status_code == 404
    pc = next(p for p in client.get("/api/manage/pcs").json()["pcs"] if p["name"] == "LAB1-PC01")
    assert pc["room"] is None
    assert [c["action"] for c in client.get("/api/manage/changes").json()["changes"]][:3] == ["room removed", "PC changed", "room added"]
