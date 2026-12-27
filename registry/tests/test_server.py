"""The registry's web service (ADR 0010), with the fake directory. Synthetic names and numbers."""

import dataclasses

import pytest
from starlette.testclient import TestClient

from mlab_registry.db import Database
from mlab_registry.server import create_app

from conftest import FakeDirectory, in_group

TOKEN = "t" * 40
CSV = ("Öğrenci No,Adı,Soyadı,Sınıfı\n"
       "1409,Ayşe Nur,Yılmaz,9-A\n663,Işıl,Çelik,9-A\n100,Can,Er,10-B\n").encode()


def as_user(account: str, *can: str, token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-MLab-User": account, "X-MLab-Can": ",".join(can)}


ADMIN = as_user("bt-yonetici", "accounts", "reset")
TEACHER = as_user("ogretmen1", "reset")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def setup(cfg):
    cfg = dataclasses.replace(cfg, token=TOKEN, home_share=r"\\dc1\users")
    directory, jobs, clock = FakeDirectory(), [], Clock()
    app = create_app(cfg, lambda: directory, ensure_homes=lambda j: jobs.extend(j) or [x.username for x in j],
                     now=clock)
    with TestClient(app) as client:
        yield client, directory, cfg, clock


def preview(client, data=CSV, **params):
    return client.post("/api/accounts/import/preview", params={"name": "liste.csv", "year": "2026", **params},
                       content=data, headers=ADMIN)


def test_only_the_pc_server_with_a_user_gets_in(setup):
    client = setup[0]
    assert client.get("/api/accounts/staff").status_code == 401
    assert client.get("/api/accounts/staff", headers=as_user("x", "accounts", token="wrong" * 8)).status_code == 401
    assert client.get("/api/accounts/staff", headers=as_user("x")).status_code == 403
    assert client.get("/api/accounts/staff", headers=as_user("a b", "accounts")).status_code == 400
    assert client.get("/api/accounts/staff", headers=TEACHER).status_code == 403
    assert client.get("/api/accounts/staff", headers=ADMIN).json() == {"staff": []}


def test_an_import_is_previewed_then_applied_with_slips(setup):
    client, directory, cfg, clock = setup
    r = preview(client)
    assert r.status_code == 200
    plan = r.json()
    assert [(c["username"], c["class"]) for c in plan["create"]] == [
        ("26-1409", "9-A"), ("26-663", "9-A"), ("26-100", "10-B")]
    assert plan["disable"] == [] and plan["read"] == 3
    assert r.headers["cache-control"] == "no-store"

    other = as_user("someone", "accounts")
    assert client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=other).status_code == 404
    out = client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).json()
    assert out["created"] == ["26-1409", "26-663", "26-100"]
    assert {p["username"]: p["password"] for p in out["passwords"]} == {
        u: directory.users[u]["password"] for u in out["created"]}
    assert directory.users["26-663"]["password"] in out["slips"]
    assert "sekmeyi kapatın" in out["slips"] and "dosyayı" not in out["slips"]
    assert not cfg.slips_dir.exists()  # nothing written to disk
    assert client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).status_code == 404

    # A full import without 100 disables them, but only once that's confirmed.
    plan = preview(client, CSV.replace(b"100,Can,Er,10-B\n", b"")).json()
    assert [d["username"] for d in plan["disable"]] == ["26-100"]
    apply = f"/api/accounts/import/{plan['id']}/apply"
    assert client.post(apply, json={}, headers=ADMIN).status_code == 400
    assert client.post(apply, json={"confirm": 1}, headers=ADMIN).json()["disabled"] == ["26-100"]


def test_a_preview_is_refused_once_accounts_changed_or_it_expired(setup):
    client, _, _, clock = setup
    plan = preview(client).json()
    clock.t += 31 * 60
    assert client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).status_code == 404

    # A password reset or a staff change doesn't change a plan.
    plan = preview(client).json()
    client.post("/api/accounts/staff", json={"given": "Deneme", "surname": "Kişi", "role": "teacher"}, headers=ADMIN)
    assert client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).status_code == 200
    client.post("/api/accounts/students/26-1409/reset", headers=TEACHER)
    again = preview(client, partial="1").json()
    client.post("/api/accounts/students/26-663/reset", headers=TEACHER)
    assert client.post(f"/api/accounts/import/{again['id']}/apply", json={}, headers=ADMIN).status_code == 200

    first, second = preview(client).json(), preview(client).json()
    client.patch("/api/accounts/students/26-100", params={"year": "2026"}, json={"class": "10-A"}, headers=ADMIN)
    assert client.post(f"/api/accounts/import/{first['id']}/apply", json={}, headers=ADMIN).status_code == 409
    first, second = preview(client).json(), preview(client).json()
    assert client.post(f"/api/accounts/import/{first['id']}/apply", json={}, headers=ADMIN).status_code == 200
    r = client.post(f"/api/accounts/import/{second['id']}/apply", json={}, headers=ADMIN)
    assert r.status_code == 409


def test_a_bad_file_says_why_and_keeps_nothing(setup):
    client = setup[0]
    r = preview(client, "Öğrenci No,Adı,Soyadı\n1409,Ayşe,Yılmaz\n".encode())
    assert r.status_code == 422 and r.json()["errors"]
    assert preview(client, name="liste.pdf").status_code == 400


def test_teachers_find_and_reset_students_but_see_no_more(setup):
    client, directory, cfg, _ = setup
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)
    client.patch("/api/accounts/students/26-100", params={"year": "2026"}, json={"active": False}, headers=ADMIN)

    assert client.get("/api/accounts/students", params={"q": "a"}, headers=TEACHER).status_code == 400
    found = client.get("/api/accounts/students", params={"q": "yilmaz", "year": "2026"}, headers=TEACHER).json()
    assert found["students"] == [{"username": "26-1409", "name": "Ayşe Nur Yılmaz", "class": "9-A"}]
    # Disabled students aren't found, the full list and a student's page aren't shown.
    assert client.get("/api/accounts/students", params={"q": "can er"}, headers=TEACHER).json()["students"] == []
    assert client.get("/api/accounts/students/26-1409", headers=TEACHER).status_code == 403
    assert client.post("/api/accounts/staff", json={}, headers=TEACHER).status_code == 403

    out = client.post("/api/accounts/students/26-1409/reset", headers=TEACHER).json()
    assert out["passwords"][0]["password"] == directory.users["26-1409"]["password"]
    assert client.post("/api/accounts/students/26-100/reset", headers=TEACHER).status_code == 400

    page = client.get("/api/accounts/students/26-1409", params={"year": "2026"}, headers=ADMIN).json()
    assert page["classes"] == [{"year": 2026, "class": "9-A"}]
    assert (page["history"][0]["action"], page["history"][0]["by"]) == ("reset", "ogretmen1")


def test_account_admins_edit_students_and_staff(setup):
    client, directory, cfg, _ = setup
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)

    r = client.patch("/api/accounts/students/26-663", params={"year": "2026"}, json={"class": "10-B"}, headers=ADMIN)
    assert r.status_code == 200
    classes = client.get("/api/accounts/classes", params={"year": "2026"}, headers=ADMIN).json()["classes"]
    assert classes == [{"name": "9-A", "students": 1}, {"name": "10-B", "students": 2}]

    out = client.post("/api/accounts/staff", json={"given": "Deneme", "surname": "Öğretmen", "role": "teacher"},
                      headers=ADMIN).json()
    assert out["staff"]["username"] == "deneme.ogretmen" and out["passwords"][0]["class"] == "Öğretmenler"
    assert client.post("/api/accounts/staff", json={"given": "X", "surname": "Y", "role": "boss"},
                       headers=ADMIN).status_code == 400
    r = client.patch("/api/accounts/staff/deneme.ogretmen", json={"accounts": True}, headers=ADMIN)
    assert r.json()["staff"]["accounts"] is True
    me = as_user("deneme.ogretmen", "accounts", "reset")
    assert client.patch("/api/accounts/staff/deneme.ogretmen", json={"active": False}, headers=me).status_code == 400

    history = client.get("/api/accounts/history", headers=ADMIN).json()["history"]
    assert [(h["action"], h["username"], h["by"]) for h in history[:3]] == [
        ("staff role", "deneme.ogretmen", "bt-yonetici"), ("staff create", "deneme.ogretmen", "bt-yonetici"),
        ("class", "26-663", "bt-yonetici")]
    assert Database(cfg.db_path).staff()[0].accounts is True


def test_a_number_with_a_different_name_waits_for_a_decision(setup):
    client, directory, _, _ = setup
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)
    plan = preview(client, CSV.replace("Işıl,Çelik".encode(), "Mehmet,Demir".encode()), partial="1").json()
    assert [r["number"] for r in plan["review"]] == ["663"]
    out = client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN).json()
    assert out["reviews"] == 1

    reviews = client.get("/api/accounts/reviews", headers=ADMIN).json()["reviews"]
    assert [(r["name"], r["existing"]["username"]) for r in reviews] == [("Mehmet Demir", "26-663")]
    assert client.post(f"/api/accounts/reviews/{reviews[0]['id']}", json={"decision": "maybe"},
                       headers=ADMIN).status_code == 400
    out = client.post(f"/api/accounts/reviews/{reviews[0]['id']}", json={"decision": "new"}, headers=ADMIN).json()
    assert out["disabled"] == ["26-663"] and out["created"] == ["26-663b"]
    assert out["passwords"][0]["name"] == "Mehmet Demir"
    assert client.get("/api/accounts/reviews", headers=ADMIN).json()["reviews"] == []


def test_bulk_actions_go_student_by_student_and_sync_groups_once(setup):
    from ldap3.core.exceptions import LDAPException

    client, directory, cfg, _ = setup
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)
    bulk = "/api/accounts/students/bulk"
    assert client.post(bulk, json={"action": "reset", "usernames": ["26-1409"]}, headers=TEACHER).status_code == 403
    for bad in ({"action": "delete", "usernames": ["26-1409"]}, {"action": "reset", "usernames": []},
                {"action": "move", "usernames": ["26-1409"]}, {"action": "reset", "usernames": "26-1409"}):
        assert client.post(bulk, json=bad, headers=ADMIN).status_code == 400, bad

    # AD refusing one student doesn't lose the passwords already set for the others.
    real = directory.reset_password

    def refuse_663(username, password):
        if username == "26-663":
            raise LDAPException("refused")
        real(username, password)

    directory.reset_password = refuse_663
    out = client.post(bulk, json={"action": "reset", "usernames": ["26-1409", "26-663", "26-100", "nope"]},
                      headers=ADMIN).json()
    assert out["reset"] == ["26-1409", "26-100"]
    assert {p["username"]: p["password"] for p in out["passwords"]} == {
        u: directory.users[u]["password"] for u in ("26-1409", "26-100")}
    assert [f["username"] for f in out["failed"]] == ["26-663", "nope"]
    assert directory.users["26-100"]["password"] in out["slips"]
    directory.reset_password = real

    syncs = []
    set_members = directory.set_group_members
    directory.set_group_members = lambda dn, members: syncs.append(dn) or set_members(dn, members)
    out = client.post(bulk, json={"action": "move", "usernames": ["26-1409", "26-663", "26-100"], "class": "10b"},
                      headers=ADMIN).json()
    assert out["moved"] == ["26-1409", "26-663"] and out["failed"] == []  # 26-100 was in 10-B already
    assert len(syncs) == 2  # each class group written once, not once per student
    assert directory.groups["CN=class-10-B,OU=Classes"] == {f"CN={u},OU=Students" for u in ("26-1409", "26-663", "26-100")}

    out = client.post(bulk, json={"action": "disable", "usernames": ["26-1409", "26-663"]}, headers=ADMIN).json()
    assert out["disabled"] == ["26-1409", "26-663"] and not directory.users["26-663"]["enabled"]
    out = client.post(bulk, json={"action": "reset", "usernames": ["26-663"]}, headers=ADMIN).json()
    assert out["reset"] == [] and "aktif öğrenci değil" in out["failed"][0]["error"]
    out = client.post(bulk, json={"action": "enable", "usernames": ["26-1409", "26-663", "26-100"]}, headers=ADMIN).json()
    assert out["reactivated"] == ["26-1409", "26-663"] and out["homesDone"] == 2  # in 10-B, their class this year
    assert directory.users["26-663"]["enabled"] and directory.users["26-663"]["klass"] == "10-B"


def test_home_folders_are_repaired_for_those_who_are_both_kinds_of_admin(setup):
    client = setup[0]
    master = as_user("bt-yonetici", "accounts", "reset", "master")
    for who in (ADMIN, TEACHER):
        assert client.get("/api/accounts/homes", headers=who).status_code == 403
        assert client.post("/api/accounts/homes", json={"usernames": ["26-1409"]}, headers=who).status_code == 403
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)
    listed = client.get("/api/accounts/homes", headers=master).json()
    assert "26-1409" in listed["students"] and listed["staff"] == [] and listed["skipped"] == []

    def repair(usernames):
        return client.post("/api/accounts/homes", json={"usernames": usernames}, headers=master)
    assert repair(listed["students"]).json() == {"done": len(listed["students"])}
    assert repair(["26-1409"]).json() == {"done": 1}
    last = client.get("/api/accounts/history", headers=ADMIN).json()["history"][0]
    assert (last["by"], last["action"], last["detail"]) == ("bt-yonetici", "homes", "26-1409")
    assert repair(["26-1409", "26-9999"]).status_code == 404
    for bad in ([], "26-1409", [5], ["26-1409"] * 51):
        assert repair(bad).status_code == 400


def test_students_are_allowed_on_general_pcs(setup):
    client, directory, cfg, _ = setup
    plan = preview(client).json()
    client.post(f"/api/accounts/import/{plan['id']}/apply", json={}, headers=ADMIN)
    waiting = preview(client, CSV + b"7,Deniz,Ak,9-A\n").json()
    member = lambda name: in_group(directory, "MLab General PC Users", name)  # noqa: E731
    bulk = "/api/accounts/students/bulk"
    body = {"action": "allow-general", "usernames": ["26-1409", "26-663", "nope"]}
    assert client.post(bulk, json=body, headers=TEACHER).status_code == 403
    out = client.post(bulk, json=body, headers=ADMIN).json()
    assert out["generalPcs"] == ["26-1409", "26-663"] and [f["username"] for f in out["failed"]] == ["nope"]
    assert out["passwords"] == [] and member("26-1409") and member("26-663") and not member("26-100")
    assert client.post(bulk, json=body, headers=ADMIN).json()["generalPcs"] == []   # already allowed
    # A permission isn't part of a list: an import someone is looking at still applies.
    assert client.post(f"/api/accounts/import/{waiting['id']}/apply", json={}, headers=ADMIN).status_code == 200

    one = "/api/accounts/students/26-1409"
    page = client.get(one, headers=ADMIN).json()
    assert page["generalPcs"] is True and page["history"][0]["action"] == "general pcs on"
    assert client.patch(one, json={"generalPcs": False}, headers=ADMIN).status_code == 200
    assert client.get(one, headers=ADMIN).json()["generalPcs"] is False and not member("26-1409")

    client.patch("/api/accounts/students/26-100", json={"active": False}, headers=ADMIN)
    r = client.post(bulk, json={"action": "allow-general", "usernames": ["26-100"]}, headers=ADMIN).json()
    assert r["generalPcs"] == [] and len(r["failed"]) == 1
