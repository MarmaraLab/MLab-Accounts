"""What staff flag about a student (ADR 0027): kept until it's cleared. Synthetic accounts."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.db import iso
from mlab_pcs.manage import MAX_FLAG_NOTE, MAX_FLAGS

from conftest import T0
from test_manage import WRITE, add_activity, client, clock, directory, sign_in, world  # noqa: F401 (fixtures)

FLAGS = "/api/manage/flags"
STUDENT = "25-1409"


@pytest.fixture
def staff(client, world, clock):  # noqa: F811
    world.set_activity_parts(("sessions", "apps", "web"))
    add_activity(world, clock)

    def get(account: str) -> TestClient:
        web = TestClient(client.app, base_url="https://testserver", headers=WRITE)
        assert sign_in(web, account).status_code == 200
        return web
    return get


def entries(web: TestClient) -> list[dict]:
    return [e for s in web.get(FLAGS).json()["students"] for e in s["entries"]]


def test_an_activity_is_kept_after_the_log_has_forgotten_it(staff, world, clock) -> None:  # noqa: F811
    web = staff("ogretmen1")
    assert web.post(f"{FLAGS}/{STUDENT}", json={"activity": "b", "note": "ders sırasında"}).status_code == 201
    assert web.post(f"{FLAGS}/{STUDENT}", json={"activity": "b"}).status_code == 409   # once is enough
    world.set_activity_parts(())
    world.prune_activity(clock.t + timedelta(days=30), set(), clock.t)
    assert world.activity() == []
    (kept,) = entries(web)
    assert kept["seen"] == {"at": iso(T0 + timedelta(minutes=1)), "pc": "LAB1-PC01", "kind": "web", "name": "youtube.com",
                            "detail": "Google Chrome"}
    assert (kept["note"], kept["by"], kept["at"]) == ("ders sırasında", "ogretmen1", iso(clock.t))
    assert world.changes()[0].action == "student flagged" and "youtube" not in str(world.changes())


def test_teachers_flag_only_what_the_log_shows_them(staff) -> None:
    web = staff("ogretmen1")
    for entry in ("c", "old", "nothing"):   # lab-2's, two days old, made up
        assert web.post(f"{FLAGS}/{STUDENT}", json={"activity": entry}).status_code == 404
    admin = staff("bt-yonetici")
    for entry in ("c", "old"):
        assert admin.post(f"{FLAGS}/{STUDENT}", json={"activity": entry}).status_code == 201
    assert [e["seen"]["name"] for e in entries(web)] == ["eba.gov.tr", "example.com"]   # teachers see what others flagged


def test_an_activity_goes_only_to_the_student_who_did_it(staff, directory) -> None:  # noqa: F811
    directory.people["25-7"] = dataclasses.replace(directory.people[STUDENT], account="25-7")
    assert staff("bt-yonetici").post(f"{FLAGS}/25-7", json={"activity": "b"}).status_code == 404


def test_notes_and_who_can_have_them(staff, directory) -> None:  # noqa: F811
    web = staff("ogretmen1")
    assert web.post(f"{FLAGS}/{STUDENT}", json={"note": "  kulaklığı \n kırdı "}).status_code == 201
    assert entries(web)[0]["note"] == "kulaklığı kırdı" and entries(web)[0]["seen"] is None
    for body in ({}, {"note": "  "}, {"note": 5}, {"note": "x" * (MAX_FLAG_NOTE + 1)}, {"note": "a\0b"}, {"activity": 5}):
        assert web.post(f"{FLAGS}/{STUDENT}", json=body).status_code == 400, body
    for who in ("bt-yonetici", "ogrenci", "26-9999"):   # staff, the shared offline account, nobody
        assert web.post(f"{FLAGS}/{who}", json={"note": "x"}).status_code == 404
    directory.down = True
    assert web.post(f"{FLAGS}/{STUDENT}", json={"note": "x"}).status_code == 503


def test_clearing_one_all_and_everyones(staff, world, directory) -> None:  # noqa: F811
    directory.people["25-7"] = dataclasses.replace(directory.people[STUDENT], account="25-7")
    web, admin = staff("ogretmen1"), staff("bt-yonetici")
    for note in ("bir", "iki", "üç"):
        web.post(f"{FLAGS}/{STUDENT}", json={"note": note})
    web.post(f"{FLAGS}/25-7", json={"note": "dört"})
    assert [s["account"] for s in web.get(FLAGS).json()["students"]] == ["25-7", STUDENT]   # the last flagged first
    ids = {e["note"]: e["id"] for e in entries(web)}
    assert web.delete(f"{FLAGS}/25-7/{ids['bir']}").json() == {"cleared": 0}   # another student's
    assert admin.delete(f"{FLAGS}/{STUDENT}/{ids['iki']}").json() == {"cleared": 1}   # a colleague's
    assert [e["note"] for e in entries(web)] == ["dört", "üç", "bir"]
    assert web.delete(f"{FLAGS}/{STUDENT}").json() == {"cleared": 2}
    assert web.delete(FLAGS).status_code == 403   # everyone's: admins only
    assert admin.delete(FLAGS).json() == {"cleared": 1} and entries(web) == []
    assert (world.changes()[0].detail, world.changes()[1].detail) == ("tümü: 1", f"{STUDENT}: 2")
    assert not any(word in str(world.changes()) for word in ("bir", "iki", "üç", "dört"))   # cleared means gone


def test_it_needs_a_lab_role_and_the_header(staff, client, directory) -> None:  # noqa: F811
    assert client.get(FLAGS).status_code == 401
    web = staff("ogretmen1")
    assert web.post(f"{FLAGS}/{STUDENT}", json={"note": "x"}, headers={"X-MLab-Dashboard": "0"}).status_code == 403
    directory.people["hesap"] = dataclasses.replace(directory.people["ogretmen1"], account="hesap", role=None, accounts=True)
    assert staff("hesap").get(FLAGS).status_code == 403


def test_a_student_has_room_for_a_hundred(staff, world, clock) -> None:  # noqa: F811
    for n in range(MAX_FLAGS):
        world.add_flag(STUDENT, clock.t, "x", str(n), None, MAX_FLAGS)
    assert staff("ogretmen1").post(f"{FLAGS}/{STUDENT}", json={"note": "x"}).status_code == 409


def test_flags_go_with_the_account(settings, world, auth, clock, directory) -> None:  # noqa: F811
    for account in (STUDENT, "24-1"):
        world.add_flag(account, clock.t, "ogretmen1", "x", None, MAX_FLAGS)
    directory.people[STUDENT] = dataclasses.replace(directory.people[STUDENT], active=False)
    with TestClient(create_app(settings, world, auth, now=clock, directory=directory)) as web:
        for _ in range(100):
            if len(world.flags()) == 1:
                break
            web.portal.call(__import__("anyio").sleep, 0.02)
    assert [f.account for f in world.flags()] == [STUDENT]   # disabled keeps them, deleted doesn't
