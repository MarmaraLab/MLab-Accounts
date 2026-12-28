"""Windows administrators of PCs, and staff-only teacher PCs (ADR 0034). Synthetic PCs and accounts."""

import dataclasses
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig
from mlab_pcs.app import create_app

from conftest import T0
from test_manage import WRITE, clock, directory, sign_in, world  # noqa: F401 (fixtures)
from test_remote import checkin, strengthen


@pytest.fixture
def admin(settings, world, auth, directory, clock) -> TestClient:
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    sign_in(client, "bt-yonetici")
    strengthen(world, client)
    return client


def give(client, account="ogretmen1", **where):
    return client.put(f"/api/manage/pc-admins/{account}", json={"all": False, "rooms": [], "pcs": [], **where}, headers=WRITE)


def test_each_pc_hears_of_its_own_admins_only(admin, settings, world, clock) -> None:
    def told(pc):
        return checkin(settings, world, clock(), pc)["config"].get("admins")

    before = checkin(settings, world, clock())["config"]["version"]
    assert give(admin, pcs=["lab1-pc01"]).status_code == 200
    assert told("LAB1-PC01") == ["ogretmen1"] and told("LAB2-PC01") is None
    assert checkin(settings, world, clock())["config"]["version"] != before
    assert give(admin, rooms=["lab-2"]).status_code == 200
    assert told("LAB1-PC01") is None and told("LAB2-PC01") == ["ogretmen1"]
    world.assign("LAB1-PC01", "lab-2")                       # a PC that comes into the room later
    assert told("LAB1-PC01") == ["ogretmen1"]
    assert give(admin, all=True, rooms=["lab-2"]).status_code == 200
    assert admin.get("/api/manage/pc-admins").json() == {
        "admins": [{"account": "ogretmen1", "all": True, "rooms": [], "pcs": []}]}
    assert give(admin).status_code == 200
    assert told("LAB1-PC01") is None and admin.get("/api/manage/pc-admins").json() == {"admins": []}
    assert [(c.by, c.detail) for c in world.changes() if c.action == "PC admin set"][::-1] == [
        ("bt-yonetici", "ogretmen1: LAB1-PC01"), ("bt-yonetici", "ogretmen1: lab-2"),
        ("bt-yonetici", "ogretmen1: tüm bilgisayarlar"), ("bt-yonetici", "ogretmen1: hiçbiri")]


def test_only_an_admin_who_used_a_code_may_give_it(settings, world, auth, directory, clock) -> None:
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    assert give(client, all=True).status_code == 401
    sign_in(client, "ogretmen1")
    strengthen(world, client)
    assert give(client, all=True).status_code == 403
    assert client.get("/api/manage/pc-admins").status_code == 403
    client.cookies.clear()
    sign_in(client, "bt-yonetici")
    assert client.get("/api/manage/pc-admins").status_code == 200
    r = give(client, all=True)
    assert r.status_code == 403 and r.json()["code"] == "strong"
    strengthen(world, client)
    assert client.put("/api/manage/pc-admins/ogretmen1", json={"all": True, "rooms": [], "pcs": []}).status_code == 403
    assert world.pc_admins() == {}


def test_students_and_unknown_places_are_refused(admin, world) -> None:
    assert give(admin, "1409", all=True).status_code == 409
    assert give(admin, "yok.boyle", pcs=["LAB1-PC01"]).status_code == 409
    assert give(admin, pcs=["YOK"]).status_code == 404 and give(admin, rooms=["yok"]).status_code == 404
    for bad in ({"all": "yes"}, {"rooms": "lab-1"}, {"pcs": [1]}, {"all": None}):
        assert give(admin, **bad).status_code == 400
    assert world.pc_admins() == {}
    # Somebody who left the staff can still have it taken away.
    world.set_pc_admin("eski.ogretmen", True, [], [], T0)
    assert give(admin, "eski.ogretmen").status_code == 200 and world.pc_admins() == {}


def test_it_goes_with_the_pc_the_room_and_the_account(world) -> None:
    world.set_pc_admin("ogretmen1", False, ["lab-1", "lab-2"], ["LAB1-PC01", "LAB2-PC01"], T0)
    world.forget("LAB1-PC01")
    world.remove_room("lab-1")
    assert world.pc_admins() == {"ogretmen1": {"all": False, "rooms": ["lab-2"], "pcs": ["LAB2-PC01"]}}
    world.change_account("c1", T0 + timedelta(days=1), "OGRETMEN1", "yeni.ad")
    assert world.admins_of("LAB2-PC01") == ["yeni.ad"]
    world.change_account("c2", T0 + timedelta(days=2), "yeni.ad", None)
    assert world.pc_admins() == {}


def test_what_the_pc_says_is_shown(admin, settings, world, clock) -> None:
    checkin(settings, world, clock(), admins=["ogretmen1", 5])
    pc = next(p for p in admin.get("/api/manage/pcs").json()["pcs"] if p["name"] == "LAB1-PC01")
    assert pc["admins"] == ["ogretmen1"]


def test_only_staff_sign_in_to_a_teacher_pc(settings, world) -> None:
    s = dataclasses.replace(settings, teacher_groups=("MLab Teachers",), admin_groups=("MLab PC Admins",),
                            account_admin_groups=("MLab Account Admins",))
    room = world.room("lab-1")
    assert agentconfig.build(s, room, role="teacher")["signIn"] == {
        "groups": ["MLab Account Admins", "MLab PC Admins", "MLab Teachers"]}
    # Without staff groups a list would shut everybody out.
    none = dataclasses.replace(settings, teacher_groups=(), admin_groups=(), account_admin_groups=())
    assert "signIn" not in agentconfig.build(none, room, role="teacher")
    assert "signIn" not in agentconfig.build(s, room)
