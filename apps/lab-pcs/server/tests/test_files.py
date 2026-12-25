"""Shared files (ADR 0025): uploads in pieces, who may download what, and what's cleared. Synthetic data."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import files
from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.db import Database
from mlab_pcs.files import Full, Shelf, WrongPlace, clean_name

from conftest import T0
from test_manage import WRITE, Clock, clock, directory, sign_in, world  # noqa: F401 (fixtures)

FILES, PANEL, INSIDE = "https://files.example.org", "https://panel.example.org", "https://pcs.example.test:8443"


@pytest.fixture
def sharing(settings: Settings, tmp_path: Path) -> Settings:
    return dataclasses.replace(settings, files_dir=str(tmp_path / "files"), files_url=FILES, public_url=PANEL,
                               public_issuer="https://auth.example.org", dashboard_url=INSIDE)


@pytest.fixture
def app(sharing: Settings, world: Database, auth, directory, clock: Clock):  # noqa: F811
    return create_app(sharing, world, auth, now=clock, directory=directory, public_oidc=object())


@pytest.fixture
def admin(app) -> TestClient:
    client = TestClient(app, base_url=INSIDE)
    sign_in(client, "bt-yonetici")
    return client


@pytest.fixture
def teacher(app) -> TestClient:
    client = TestClient(app, base_url=INSIDE)
    sign_in(client, "ogretmen1")
    return client


def share(admin: TestClient, content: bytes = b"icerik", name: str = "kurulum.zip", access: str = "public", days=7) -> dict:
    f = admin.post("/api/manage/files", json={"name": name, "size": len(content), "access": access, "days": days}, headers=WRITE)
    assert f.status_code == 201, f.text
    done = admin.put(f"/api/manage/files/{f.json()['id']}/data?offset=0", content=content, headers=WRITE)
    assert done.status_code == 200 and done.json()["complete"], done.text
    return done.json()


def test_a_public_file_needs_only_its_link(app, admin: TestClient) -> None:
    f = share(admin, name="Öğretmen kılavuzu.html", content=b"<script>alert(1)</script>")
    assert f["link"].startswith(f"{FILES}/f/{f['id']}/") and f["schoolLink"].startswith(f"{INSIDE}/f/{f['id']}/")
    for base in (FILES, INSIDE):
        got = TestClient(app, base_url=base).get(f["link"].removeprefix(FILES))
        assert got.status_code == 200 and got.content == b"<script>alert(1)</script>"
        # Saved, never shown, and never kept on the way.
        assert got.headers["content-type"] == "application/octet-stream"
        assert got.headers["content-disposition"].startswith("attachment;")
        assert got.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert got.headers["x-content-type-options"] == "nosniff"
        assert "no-store" in got.headers["cache-control"]
        assert "set-cookie" not in got.headers
    assert admin.get("/api/manage/files").json()["files"][0]["downloads"] == 2


def test_the_files_address_has_nothing_else(app, admin: TestClient) -> None:
    share(admin)
    outside = TestClient(app, base_url=FILES, cookies=dict(admin.cookies))
    for path in ("/", "/files/", "/api/manage/me", "/api/manage/files", "/api/manage/login", "/api/signin/info",
                 "/api/agent/wallpaper", "/healthz", "/f", "/f/", "/f/" + "x" * 32 + "/a", "/f/../api/manage/me"):
        assert outside.get(path).status_code == 404, path
    assert outside.post("/f/" + "x" * 32 + "/a").status_code == 405


@pytest.mark.parametrize("access", ["staff", "admins"])
def test_other_files_need_a_sign_in(app, admin: TestClient, teacher: TestClient, access: str) -> None:
    f = share(admin, access=access)
    assert f["link"] == f"{PANEL}/files/?f={f['id']}" and f["schoolLink"] == f"{INSIDE}/files/?f={f['id']}"
    for base in (FILES, PANEL, INSIDE):
        assert TestClient(app, base_url=base).get(f"/f/{f['id']}/kurulum.zip").status_code == 404
    assert TestClient(app, base_url=INSIDE).get(f"/api/manage/files/{f['id']}/download").status_code == 401
    assert admin.get(f"/api/manage/files/{f['id']}/download").content == b"icerik"
    allowed = access == "staff"
    assert teacher.get(f"/api/manage/files/{f['id']}/download").status_code == (200 if allowed else 404)
    assert len(teacher.get("/api/manage/files").json()["files"]) == allowed


def test_only_admins_share(teacher: TestClient, admin: TestClient) -> None:
    f = share(admin)
    new = {"name": "a.zip", "size": 1, "access": "public", "days": 7}
    assert teacher.post("/api/manage/files", json=new, headers=WRITE).status_code == 403
    assert teacher.patch(f"/api/manage/files/{f['id']}", json=new, headers=WRITE).status_code == 403
    assert teacher.delete(f"/api/manage/files/{f['id']}", headers=WRITE).status_code == 403
    assert teacher.put(f"/api/manage/files/{f['id']}/data?offset=0", content=b"x", headers=WRITE).status_code == 403
    assert admin.post("/api/manage/files", json=new).status_code == 403  # no write header: another site's form
    for wrong in ({"name": ""}, {"name": "/"}, {"size": 0}, {"size": -1}, {"size": "5"}, {"size": True}, {"access": "herkes"},
                  {"days": 3}, {"days": True}):
        assert admin.post("/api/manage/files", json=new | wrong, headers=WRITE).status_code == 400, wrong
    assert admin.post("/api/manage/files", json={k: v for k, v in new.items() if k != "days"}, headers=WRITE).status_code == 400


def test_an_upload_in_pieces_goes_on_where_it_stopped(app, admin: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(files, "PIECE", 4)
    f = admin.post("/api/manage/files", json={"name": "a.iso", "size": 10, "access": "public", "days": None}, headers=WRITE).json()
    data = f"/api/manage/files/{f['id']}/data"
    assert admin.put(f"{data}?offset=0", content=b"0123", headers=WRITE).json()["received"] == 4
    again = admin.put(f"{data}?offset=0", content=b"0123", headers=WRITE)   # the answer was lost on the way
    assert again.status_code == 409 and again.json()["received"] == 4
    assert admin.put(f"{data}?offset=4", content=b"45678", headers=WRITE).status_code == 413
    assert admin.put(f"{data}?offset=4", content=b"4567", headers=WRITE).json()["complete"] is False
    assert TestClient(app, base_url=FILES).get(f"/f/{f['id']}/a.iso").status_code == 404   # not whole yet
    assert admin.put(f"{data}?offset=8", content=b"89x", headers=WRITE).status_code == 409  # longer than it said
    for offset in ("", "-1", "x", "²"):
        assert admin.put(data, params={"offset": offset}, content=b"8", headers=WRITE).status_code == 400
    assert admin.put(f"{data}?offset=8", content=b"89", headers=WRITE).json()["complete"] is True
    public = TestClient(app, base_url=FILES)
    assert public.get(f"/f/{f['id']}/a.iso").content == b"0123456789"
    part = public.get(f"/f/{f['id']}/a.iso", headers={"Range": "bytes=5-"})
    assert part.status_code == 206 and part.content == b"56789"
    assert admin.get("/api/manage/files").json()["files"][0]["downloads"] == 1   # the rest of one isn't another
    assert admin.put(f"{data}?offset=10", content=b"x", headers=WRITE).status_code == 409


def test_time_changes_and_deleting(app, admin: TestClient, clock: Clock, sharing: Settings, world: Database) -> None:  # noqa: F811
    public = TestClient(app, base_url=FILES)
    f = share(admin, days=1)
    path = f"/f/{f['id']}/kurulum.zip"
    clock.t = T0 + timedelta(minutes=30)
    changed = admin.patch(f"/api/manage/files/{f['id']}", json={"access": "staff", "days": None}, headers=WRITE)
    assert changed.json()["access"] == "staff" and changed.json()["expiresAt"] is None
    assert public.get(path).status_code == 404
    admin.patch(f"/api/manage/files/{f['id']}", json={"access": "public", "days": 1}, headers=WRITE)
    clock.t = T0 + timedelta(days=1, minutes=29)
    assert public.get(path).status_code == 200
    clock.t = T0 + timedelta(days=1, minutes=30)
    assert public.get(path).status_code == 404
    clock.t = T0
    assert admin.delete(f"/api/manage/files/{f['id']}", headers=WRITE).status_code == 200
    assert admin.delete(f"/api/manage/files/{f['id']}", headers=WRITE).status_code == 404
    assert public.get(path).status_code == 404 and list(Path(sharing.files_dir).iterdir()) == []
    assert {"file added", "file changed", "file removed"} <= {c.action for c in world.changes()}


def test_limits(db: Database, tmp_path: Path, monkeypatch) -> None:
    shelf = Shelf(tmp_path / "f", 100, db)
    f = shelf.begin("a", 60, "staff", "x", T0, None)
    with pytest.raises(Full):   # an unfinished upload keeps its place
        shelf.begin("b", 41, "staff", "x", T0, None)
    shelf.add(f.id, 0, b"1" * 60)
    shelf.begin("b", 40, "staff", "x", T0, None)
    with pytest.raises(WrongPlace):
        shelf.add(f.id, 60, b"1")
    monkeypatch.setattr(files, "KEEP_FREE", 10**18)
    with pytest.raises(Full):
        Shelf(tmp_path / "f", 10**6, db).begin("c", 1, "staff", "x", T0, None)


def test_clearing(db: Database, tmp_path: Path) -> None:
    folder = tmp_path / "f"
    shelf = Shelf(folder, 1000, db)
    keep = shelf.begin("kalan", 1, "staff", "x", T0, None)
    old = shelf.begin("eski", 1, "staff", "x", T0, T0 + timedelta(days=1))
    lost = shelf.begin("kayip", 1, "staff", "x", T0, None)
    for f in (keep, old, lost):
        shelf.add(f.id, 0, b"1")
    stopped = shelf.begin("yarim", 2, "staff", "x", T0, None)
    (folder / lost.id).unlink()                 # after a restore: the backup leaves the files out
    (folder / ("z" * 32)).write_bytes(b"1")     # a file whose entry is gone
    (folder / "benim.txt").write_text("başka")  # not ours: left alone
    assert shelf.find(lost.id, T0) is None
    assert shelf.clear(T0 + timedelta(hours=23)) == 1
    assert shelf.clear(T0 + timedelta(days=1)) == 2
    assert [f.id for f in db.shared_files()] == [keep.id]
    assert {p.name for p in folder.iterdir()} == {keep.id, "benim.txt"}
    assert shelf.add(stopped.id, 0, b"1") is None and shelf.remove(stopped.id) is None


def test_names() -> None:
    assert clean_name("Kurulum 1.zip") == "Kurulum 1.zip"
    assert clean_name(r"C:\Users\x\Şifre.pdf") == "Şifre.pdf" and clean_name("../../etc/passwd") == "passwd"
    assert clean_name("fatura\u202efdp.exe") == "faturafdp.exe"   # shown as faturaexe.pdf otherwise
    assert clean_name("a\r\nSet-Cookie: x\0") == "aSet-Cookie_ x"
    assert clean_name("..") is None and clean_name("a/") is None and clean_name(5) is None and clean_name("a" * 1001) is None
    long = clean_name("ş" * 400 + ".zip")
    assert len(long) == 150 and long.endswith(".zip")


def test_settings(sharing: Settings, settings: Settings) -> None:
    def problems(**change) -> list[str]:
        return [p for p in dataclasses.replace(sharing, **change).dashboard_problems() if "FILES" in p]
    assert problems() == [] and not settings.is_files(None) and not settings.is_files("")
    for change in ({"files_url": "http://files.example.org"}, {"files_url": "https://files.example.org/x"}, {"files_url": PANEL},
                   {"files_dir": ""}, {"files_max_gb": 0}):
        assert problems(**change), change


def test_off_without_a_folder(settings: Settings, world: Database, auth, directory, clock: Clock) -> None:  # noqa: F811
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    assert sign_in(client, "bt-yonetici").json()["files"] is False
    assert client.get("/api/manage/files").status_code == 404 and client.get("/f/" + "x" * 32 + "/a").status_code == 404
    assert client.post("/api/manage/files", json={}, headers=WRITE).status_code == 404
