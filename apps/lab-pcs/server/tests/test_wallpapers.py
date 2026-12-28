"""Wallpapers for PCs, rooms, kinds of PC and all PCs (ADR 0035). Synthetic PCs and pictures."""

import dataclasses
import hashlib

import pytest
from starlette.testclient import TestClient

from mlab_pcs import wallpapers
from mlab_pcs.app import create_app

from conftest import REALM
from test_account import jpeg, segment
from test_manage import WRITE, clock, directory, sign_in, world  # noqa: F401 (fixtures)
from test_remote import checkin

A, B, C = (jpeg().replace(b"picture", b"picture " + x) for x in (b"a", b"b", b"c"))
ID = {x: hashlib.sha256(x).hexdigest() for x in (A, B, C)}


@pytest.fixture
def admin(settings, world, auth, directory, clock) -> TestClient:
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    sign_in(client, "bt-yonetici")
    return client


def add(client, data=A, name="Manzara.jpg"):
    return client.post("/api/manage/wallpapers", params={"name": name}, content=data, headers=WRITE)


def use(client, scope, target="", picture=None):
    return client.put("/api/manage/wallpapers/use", json={"scope": scope, "target": target, "picture": picture}, headers=WRITE)


def test_the_closest_one_counts(admin, settings, world, clock) -> None:
    def told(pc="LAB1-PC01"):
        return checkin(settings, world, clock(), pc)["config"].get("wallpaper")

    assert told() is None
    for data, name in ((A, "Bir"), (B, "İki"), (C, "Üç")):
        assert add(admin, data, name).status_code == 201
    assert use(admin, "all", picture=ID[A]).status_code == 200
    assert told() == {"sha256": ID[A], "enforce": True} == told("LAB2-PC01")
    use(admin, "role", "lab", ID[B])
    assert told()["sha256"] == ID[B]
    use(admin, "room", "lab-1", ID[C])
    assert (told()["sha256"], told("LAB2-PC01")["sha256"]) == (ID[C], ID[B])
    use(admin, "pc", "LAB1-PC01", ID[A])
    assert told()["sha256"] == ID[A]
    # And back, one by one.
    use(admin, "pc", "LAB1-PC01")
    assert told()["sha256"] == ID[C]
    world.assign("LAB1-PC01", None)
    assert told()["sha256"] == ID[B]
    world.set_role("LAB1-PC01", "teacher")
    assert told()["sha256"] == ID[A]
    use(admin, "all")
    assert told() is None and told("LAB2-PC01")["sha256"] == ID[B]
    assert [c.detail for c in world.changes() if c.action == "wallpaper set"][::-1] == [
        "tüm bilgisayarlar: Bir", "her lab bilgisayarı: İki", "lab-1: Üç", "LAB1-PC01: Bir", "LAB1-PC01: yok",
        "tüm bilgisayarlar: yok"]


def test_the_agent_gets_its_own_picture(settings, world, auth, directory, clock, tmp_path) -> None:
    school = tmp_path / "okul.jpg"
    school.write_bytes(C)
    settings = dataclasses.replace(settings, wallpaper=str(school))
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    sign_in(client, "bt-yonetici")
    add(client, A)
    use(client, "pc", "LAB1-PC01", ID[A])

    def fetched(pc):
        r = client.get("/api/agent/wallpaper", headers={"Authorization": f"Negotiate {pc}$@{REALM}"})
        return r.content, r.headers["content-type"], checkin(settings, world, clock(), pc)["config"]["wallpaper"]

    assert fetched("LAB1-PC01") == (A, "image/jpeg", {"sha256": ID[A], "enforce": True})
    # The server's own (MLAB_PCS_WALLPAPER) shows only where Group Policy says so, as before.
    assert fetched("LAB2-PC01") == (C, "image/jpeg", {"sha256": ID[C]})
    assert client.get("/api/agent/wallpaper").status_code == 401
    # A picture whose file is gone counts for nobody.
    wallpapers.Gallery(world).path(ID[A]).unlink()
    assert fetched("LAB1-PC01") == (C, "image/jpeg", {"sha256": ID[C]})


def test_pictures_are_checked_and_cleaned(admin, world, monkeypatch) -> None:
    with_place = A.replace(b"\xff\xdb", segment(0xE1, b"Exif\0\0GPS 41.0 29.0") + b"\xff\xdb", 1)
    assert with_place != A and add(admin, with_place, "C:\\Resimler\\Göl.jpeg").status_code == 201
    [picture] = admin.get("/api/manage/wallpapers").json()["pictures"]
    assert (picture["id"], picture["name"], picture["size"], picture["by"]) == (ID[A], "Göl", len(A), "bt-yonetici")
    r = admin.get(f"/api/manage/wallpapers/{ID[A]}")
    assert (r.content, r.headers["content-type"]) == (A, "image/jpeg")
    assert "immutable" in r.headers["cache-control"] and r.headers["x-content-type-options"] == "nosniff"
    again = add(admin, A, "Başka ad")
    assert again.status_code == 200 and again.json()["name"] == "Göl"
    assert [c.detail for c in world.changes() if c.action == "wallpaper added"] == ["Göl"]

    for bad in (b"", b"<svg/>", b"\x89PNG\r\n\x1a\n" + bytes(50), jpeg(side=wallpapers.MAX_SIDE + 1)):
        assert add(admin, bad).status_code == 400
    assert add(admin, name="").status_code == 400
    monkeypatch.setattr(wallpapers, "MAX_BYTES", 10)
    assert add(admin, B).status_code == 413
    monkeypatch.undo()
    monkeypatch.setattr(wallpapers, "MAX_PICTURES", 1)
    assert add(admin, B).status_code == 409 and add(admin, A).status_code == 200
    assert admin.get("/api/manage/wallpapers/../../pcs.sqlite3").status_code == 404
    assert admin.get("/api/manage/wallpapers/yok").status_code == 404


def test_it_goes_with_the_picture_the_room_and_the_pc(admin, world) -> None:
    add(admin, A)
    add(admin, B)
    for scope, target, picture in (("room", "lab-1", A), ("pc", "LAB1-PC01", A), ("pc", "LAB2-PC01", A), ("role", "general", B)):
        assert use(admin, scope, target, ID[picture]).status_code == 200
    world.remove_room("lab-1")
    world.forget("LAB1-PC01")
    assert [u[:2] for u in world.wallpaper_uses()] == [("pc", "LAB2-PC01"), ("role", "general")]
    file = wallpapers.Gallery(world).path(ID[A])
    assert file.is_file()
    assert admin.delete(f"/api/manage/wallpapers/{ID[A]}", headers=WRITE).status_code == 200
    assert not file.exists() and [u[:2] for u in world.wallpaper_uses()] == [("role", "general")]
    assert admin.delete(f"/api/manage/wallpapers/{ID[A]}", headers=WRITE).status_code == 404


def test_admins_only_and_known_places_only(admin, world, settings, auth, directory, clock) -> None:
    add(admin, A)
    for scope, target in (("room", "yok"), ("pc", "YOK"), ("role", "yok"), ("all", "x")):
        assert use(admin, scope, target, ID[A]).status_code == 404
    assert use(admin, "all", picture=ID[B]).status_code == 404
    assert use(admin, "başka").status_code == 400
    assert admin.put("/api/manage/wallpapers/use", json={"scope": "all", "target": "", "picture": ID[A]}).status_code == 403
    assert world.wallpaper_uses() == []

    teacher = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    assert teacher.get("/api/manage/wallpapers").status_code == 401
    sign_in(teacher, "ogretmen1")
    assert teacher.get("/api/manage/wallpapers").status_code == 403
    assert teacher.get(f"/api/manage/wallpapers/{ID[A]}").status_code == 403
    assert add(teacher).status_code == 403 and use(teacher, "all", picture=ID[A]).status_code == 403
