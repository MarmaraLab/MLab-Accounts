"""The list of people for connected apps (ADR 0038), and staff the registry didn't make. Synthetic names and numbers."""

import dataclasses

import pytest
from starlette.testclient import TestClient

from mlab_registry import cli
from mlab_registry.ad import StaffAccount
from mlab_registry.apply import Registry
from mlab_registry.config import ConfigError
from mlab_registry.db import Database
from mlab_registry.server import create_app
from mlab_registry.years import current_school_year

from conftest import FakeDirectory, FakeFiles
from test_server import ADMIN, TOKEN, as_user

PEOPLE = "/api/directory/people"
APPS_TOKEN = "d" * 40
CSV = "Öğrenci No,Adı,Soyadı,Sınıfı\n1409,Ayşe Nur,Yılmaz,9-A\n663,Işıl,Çelik,10-B\n".encode()
BEARER = {"Authorization": f"Bearer {APPS_TOKEN}"}


def client_for(cfg, **changes):
    cfg = dataclasses.replace(cfg, token=TOKEN, home_share=r"\\dc1\users", **changes)
    directory = FakeDirectory()
    return TestClient(create_app(cfg, lambda: directory, ensure_homes=lambda j: [x.username for x in j], files=FakeFiles()))


@pytest.fixture
def client(cfg):
    with client_for(cfg, directory_token=APPS_TOKEN) as c:
        plan = c.post("/api/accounts/import/preview", params={"name": "liste.csv", "year": str(current_school_year())},
                      content=CSV, headers=ADMIN).json()
        assert len(c.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).json()["created"]) == 2
        for given, role in (("Deneme", "teacher"), ("Örnek", "admin")):
            c.post("/api/accounts/staff", json={"given": given, "surname": "Öğretmen", "role": role}, headers=ADMIN)
        yield c


def people(client) -> dict[str, dict]:
    answer = client.get(PEOPLE, headers=BEARER)
    assert answer.status_code == 200 and answer.headers["cache-control"] == "no-store"
    return {p["username"]: p for p in answer.json()["people"]}


def test_it_lists_students_and_staff(client):
    found = people(client)
    ids = {p.pop("id") for p in found.values()}
    assert len(ids) == 4 and all(len(i) == 36 for i in ids)
    assert found == {
        "1409": {"username": "1409", "given_name": "Ayşe Nur", "surname": "Yılmaz", "kind": "student", "class": "9-A", "active": True},
        "663": {"username": "663", "given_name": "Işıl", "surname": "Çelik", "kind": "student", "class": "10-B", "active": True},
        "deneme.ogretmen": {"username": "deneme.ogretmen", "given_name": "Deneme", "surname": "Öğretmen", "kind": "teacher",
                            "class": None, "active": True},
        "ornek.ogretmen": {"username": "ornek.ogretmen", "given_name": "Örnek", "surname": "Öğretmen", "kind": "admin",
                           "class": None, "active": True}}


def test_the_id_stays_and_deleted_accounts_go(client):
    before = people(client)
    assert client.patch("/api/accounts/students/1409", json={"number": "1500"}, headers=ADMIN).status_code == 200
    assert client.patch("/api/accounts/students/663", json={"active": False}, headers=ADMIN).status_code == 200
    now = people(client)
    assert "1409" not in now and now["1500"]["id"] == before["1409"]["id"]
    assert now["663"]["active"] is False and now["663"]["id"] == before["663"]["id"]
    assert client.request("DELETE", "/api/accounts/students/663", headers=ADMIN).status_code == 200
    assert "663" not in people(client)


def test_each_token_opens_its_own_part_only(client):
    for headers in ({}, {"Authorization": f"Bearer {TOKEN}"}, {"Authorization": "Bearer "}, {"Authorization": APPS_TOKEN}, ADMIN):
        assert client.get(PEOPLE, headers=headers).status_code == 401
    theirs = as_user("bt-yonetici", "accounts", "reset", "master", token=APPS_TOKEN)
    for method, path in (("GET", "/api/accounts/students"), ("GET", "/api/accounts/staff"), ("GET", "/api/system/account-changes"),
                         ("POST", "/api/accounts/students/1409/reset"), ("DELETE", "/api/accounts/students/1409")):
        assert client.request(method, path, headers=theirs).status_code == 401, path
    assert client.post(PEOPLE, headers=BEARER).status_code == 405


def test_without_a_token_its_off(cfg):
    with client_for(cfg, directory_token="") as c:
        for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": f"Bearer {TOKEN}"}):
            assert c.get(PEOPLE, headers=headers).status_code == 404


def test_the_token_must_be_long_and_its_own(cfg):
    base = dataclasses.replace(cfg, token=TOKEN, realm="ad.example.test", ldap_url="ldaps://dc1.ad.example.test", bind_user="u",
                               bind_password="p", home_share=r"\\dc1\users", listen="127.0.0.1:8450")
    base.require_server()
    dataclasses.replace(base, directory_token=APPS_TOKEN).require_server()
    for bad in ("short", TOKEN):
        with pytest.raises(ConfigError, match="MLAB_DIRECTORY_TOKEN"):
            dataclasses.replace(base, directory_token=bad).require_server()


def made_elsewhere(username="ilk.yonetici", role="admin", accounts=True, active=True) -> StaffAccount:
    return StaffAccount("CN=İlk Yönetici,OU=Staff", username, "İlk", "Yönetici", role, accounts, active)


def test_staff_made_without_the_registry_are_taken_in(cfg, monkeypatch, capsys):
    db, directory = Database(cfg.db_path), FakeDirectory()
    directory.close = lambda: None
    monkeypatch.setattr(cli, "_registry", lambda cfg, db: Registry(cfg, db, directory, ensure_homes=lambda j: []))
    cfg = dataclasses.replace(cfg, realm="ad.example.test", ldap_url="ldaps://dc1", bind_user="u", bind_password="p", home_share="x")
    directory.foreign = [made_elsewhere(), made_elsewhere("eski.ogretmen", "teacher", False, active=False),
                         made_elsewhere("rolsuz.hesap", None), made_elsewhere("noktasiz")]
    run = lambda *flags: cli.cmd_adopt_staff(cli.build_parser().parse_args(["adopt-staff", *flags]), cfg, db)  # noqa: E731
    assert run() == 0 and db.staff() == [] and directory.taken == []
    assert "Dry run" in capsys.readouterr().out
    assert run("--apply") == 0
    assert [(m.username, m.full_name, m.role, m.accounts, m.status) for m in db.staff()] == [
        ("eski.ogretmen", "İlk Yönetici", "teacher", False, "left"), ("ilk.yonetici", "İlk Yönetici", "admin", True, "active")]
    assert "staff adopt" in {h.action for h in db.history()}
    assert run("--apply") == 0 and len(db.staff()) == 2    # once
    assert "Every staff account" in capsys.readouterr().out
