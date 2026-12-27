"""Deleting accounts, clearing files and changing numbers (ADR 0030). Synthetic names and numbers."""

import dataclasses
from datetime import date, timedelta

import pytest

from mlab_registry import cli, homes
from mlab_registry.apply import Outcome, Registry
from mlab_registry.db import Database
from mlab_registry.homes import HomesError
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row, read_numbers

from conftest import FakeDirectory, FakeFiles
from test_server import ADMIN, TEACHER, TOKEN, preview, setup  # noqa: F401 (fixture)


def rows(*items):
    return [Row(n, g, s, k, "test") for n, g, s, k in items]


FIRST = rows(("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("663", "Işıl", "Çelik", "9-A"), ("100", "Can", "Er", "12-B"))


@pytest.fixture
def reg(cfg):
    db = Database(cfg.db_path)
    registry = Registry(cfg, db, FakeDirectory(), ensure_homes=lambda jobs: [j.username for j in jobs],
                        write_slips=False, files=FakeFiles())
    registry.apply(make_plan(FIRST, db.people(2026), 2026))
    return registry


def plan(reg, *items, year=2027, partial=False):
    return make_plan(rows(*items), reg.db.people(year), year, partial=partial)


def test_a_former_students_number_goes_to_a_new_one_once_the_old_account_is_deleted(reg):
    reg.set_active("100", False, 2026)
    old = reg.db.person(username="100")
    p = plan(reg, ("1409", "Ayşe Nur", "Yılmaz", "10-A"), ("663", "Işıl", "Çelik", "10-A"), ("100", "Deniz", "Ak", "9-A"))
    assert [(o.full_name, r.full_name) for o, r in p.replace] == [("Can Er", "Deniz Ak")] and p.confirm == 1
    out = reg.apply(p)
    assert (out.removed, out.created) == (["100"], ["100"]) and reg.files.done == [("remove", "100")]
    new = reg.db.person(username="100")
    assert new.full_name == "Deniz Ak" and new.id != old.id and new.ad_sid != old.ad_sid
    assert [(c.username, c.new_username) for c in reg.db.account_changes()] == [("100", None)]


def test_nothing_about_a_deleted_student_stays_but_the_number(reg):
    reg.rename("663", "Işıl", "Kara")
    reg.remove("663")
    dump = "\n".join(reg.db.conn.iterdump())
    assert "Işıl" not in dump and "Kara" not in dump
    last = reg.db.history()[0]
    assert (last.action, last.detail) == ("remove", "663")
    assert "663" not in reg.dir.users


def test_a_leaver_whose_files_are_kept_is_never_deleted(reg):
    reg.set_keep_files("100", True, Outcome())
    with pytest.raises(ValueError, match="saklanıyor"):
        reg.remove("100")
    # Missing from a full list, with deleting chosen: only disabled.
    out = reg.apply(plan(reg, ("1409", "Ayşe Nur", "Yılmaz", "10-A")), remove=True)
    assert (out.disabled, out.removed) == (["100"], ["663"])
    assert reg.remove_due(date.today() + timedelta(days=900)) == []
    # Its number for someone new: a decision, and "new" doesn't get past the mark either.
    p = plan(reg, ("100", "Deniz", "Ak", "9-A"), partial=True)
    assert p.create == [] and [i.person.username for i in p.review] == ["100"]
    reg.apply(p)
    review = reg.db.open_reviews()[0]
    with pytest.raises(ValueError, match="saklanıyor"):
        reg.resolve(review.id, "new")
    assert "100" in reg.dir.users and reg.db.open_reviews() == [review]


def test_leavers_go_when_their_time_is_up(reg):
    reg.set_active("100", False, 2026)
    today = date.today()
    assert reg.remove_due(today + timedelta(days=29)) == []
    reg.db.set_leaver_days(None)
    assert reg.remove_due(today + timedelta(days=9000)) == []
    reg.db.set_leaver_days(5)
    assert reg.remove_due(today + timedelta(days=4)) == []
    reg.files.broken = True  # the disk is away: the account stays in the database, so the next round finishes it
    assert reg.remove_due(today + timedelta(days=5)) == [] and reg.db.person(username="100")
    reg.files.broken = False
    assert reg.remove_due(today + timedelta(days=5)) == ["100"]
    assert reg.db.person(username="100") is None and set(reg.dir.users) == {"1409", "663"}


def test_the_same_student_under_a_new_number(reg):
    sid = reg.db.person(username="1409").ad_sid
    out = Outcome()
    assert reg.renumber("1409", " 01500", out) == "1500" and out.renumbered == [("1409", "1500")]
    p = reg.db.person(username="1500", year=2026)
    assert (p.number, p.klass, p.ad_sid) == ("1500", "9-A", sid)
    assert reg.files.done == [("move", "1409", "1500")] and reg.dir.users["1500"]["number"] == "1500"
    assert [(c.username, c.new_username) for c in reg.db.account_changes()] == [("1409", "1500")]
    for taken, why in (("663", "Işıl Çelik hesabında"), ("x1", "rakam"), ("", "rakam")):
        with pytest.raises(ValueError, match=why):
            reg.renumber("1500", taken, out)
    # The folder can't be moved: AD goes back too, and nothing is recorded.
    reg.files.broken = True
    with pytest.raises(HomesError):
        reg.renumber("1500", "7", out)
    assert "1500" in reg.dir.users and "7" not in reg.dir.users and reg.db.person(username="1500")


def test_an_import_asks_about_a_known_name_under_a_new_number(reg):
    p = plan(reg, ("1500", "AYŞE NUR", "YILMAZ", "10-A"), ("663", "Işıl", "Çelik", "10-A"), ("100", "Can", "Er", "12-B"))
    assert [(i.kind, i.person.username, i.missing) for i in p.review] == [("number", "1409", True)]
    assert p.create == [] and p.disable == []  # 1409 isn't treated as gone while that's open
    reg.apply(p)
    out = reg.resolve(reg.db.open_reviews()[0].id, "same")
    assert out.renumbered == [("1409", "1500")] and reg.db.person(username="1500", year=2027).klass == "10-A"

    # Another student with the same name: a new account, and the one missing from the list is disabled.
    p = plan(reg, ("9", "Işıl", "Çelik", "9-A"), ("1500", "Ayşe Nur", "Yılmaz", "10-A"), ("100", "Can", "Er", "12-B"))
    reg.apply(p)
    out = reg.resolve(reg.db.open_reviews()[0].id, "new")
    assert (out.created, out.disabled) == (["9"], ["663"])
    # Two students of the same name, both in the list, need no decision.
    p = plan(reg, ("9", "Işıl", "Çelik", "9-A"), ("10", "Işıl", "Çelik", "9-B"), ("663", "Işıl", "Çelik", "9-C"),
             ("1500", "Ayşe Nur", "Yılmaz", "10-A"), ("100", "Can", "Er", "12-B"))
    assert [r.number for r in p.create] == ["10"] and p.review == []


def test_a_number_that_moved_to_someone_else_never_deletes_its_first_owner(reg):
    """Ayşe goes from 1409 to 1500 and a new student gets 1409, in one list."""
    reg.apply(plan(reg, ("1409", "Deniz", "Ak", "9-A"), ("1500", "Ayşe Nur", "Yılmaz", "10-A"),
                   ("663", "Işıl", "Çelik", "10-A"), ("100", "Can", "Er", "12-B")))
    new, moved = sorted(reg.db.open_reviews(), key=lambda r: r.number)
    with pytest.raises(ValueError, match=f"önce #{moved.id}"):
        reg.resolve(new.id, "new")
    reg.resolve(moved.id, "same")
    with pytest.raises(ValueError, match="artık 1409 numaralı değil"):
        reg.resolve(new.id, "same")
    out = reg.resolve(new.id, "new")
    assert (out.created, out.removed) == (["1409"], [])
    assert reg.db.person(username="1500").full_name == "Ayşe Nur Yılmaz"
    assert reg.db.person(username="1409").full_name == "Deniz Ak"


def test_a_returning_student_with_a_new_name_keeps_the_account(reg):
    reg.set_active("100", False, 2026)
    reg.set_keep_files("100", True, Outcome())
    reg.apply(plan(reg, ("100", "Can", "Er Kaya", "12-B"), partial=True))
    reg.resolve(reg.db.open_reviews()[0].id, "same")
    p = reg.db.person(username="100", year=2027)
    assert (p.full_name, p.status, p.klass) == ("Can Er Kaya", "active", "12-B") and reg.dir.users["100"]["enabled"]


def test_clearing_refuses_kept_files(reg):
    reg.set_keep_files("663", True, Outcome())
    with pytest.raises(ValueError, match="663"):
        reg.clear_files(["1409", "663"])
    assert reg.files.done == []
    assert reg.clear_files(["1409", "100", "100"]) == 2 and reg.files.done == [("clear", "1409"), ("clear", "100")]


def test_the_scripts_on_a_real_folder(cfg, tmp_path):
    users = tmp_path / "users"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("x")
    for name in ("1409", "14"):
        for sub in ("Desktop", "Documents/ödev bir", "Eski $(touch x)"):
            (users / name / sub).mkdir(parents=True)
        (users / name / "Documents/ödev bir/-rf.txt").write_text("x")
        (users / name / "Desktop/link").symlink_to(outside)
    files = homes.Files(dataclasses.replace(cfg, homes_path=str(users), homes_exec=(), home_share=r"\\dc1\users"))
    sid = "S-1-5-21-1-2-3-1101"
    job = homes.HomeJob("1409", sid, "")

    assert files.clear([job, homes.HomeJob("77", sid, "")]) == ["1409", "77"]  # 77 has no folder: fine
    assert sorted(p.name for p in (users / "1409").rglob("*")) == ["Desktop", "Documents"]
    assert (outside / "precious.txt").exists() and (users / "14/Documents/ödev bir/-rf.txt").exists()

    files.move("1409", homes.HomeJob("1500", sid, ""))
    files.move("1409", homes.HomeJob("1500", sid, ""))  # again: nothing left to do
    assert not (users / "1409").exists() and (users / "1500/Desktop").is_dir()
    with pytest.raises(HomesError, match="already exists"):
        files.move("1500", homes.HomeJob("14", sid, ""))

    assert files.remove([homes.HomeJob("14", sid, "")]) == ["14"]
    assert not (users / "14").exists() and (outside / "precious.txt").exists()
    for bad in ("", ".", "..", "../outside", "14/../..", "1409\n", "*"):
        with pytest.raises(HomesError, match="unexpected username"):
            files.remove([homes.HomeJob(bad, sid, "")])


def test_a_spreadsheet_of_numbers(tmp_path):
    f = tmp_path / "kalsin.csv"
    f.write_text("Okul No;Adı;Soyadı\n01409;Ayşe Nur;Yılmaz\n;Can;Er\nToplam: 1;;\n", encoding="utf-8")
    found, errors = read_numbers(f)
    assert found == {"1409": "Ayşe Nur Yılmaz"} and len(errors) == 1 and "satır 3" in errors[0]
    f.write_text("No\n1409\n663\n", encoding="utf-8")
    assert read_numbers(f) == ({"1409": "", "663": ""}, [])


def test_old_usernames_become_numbers(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MLAB_DB", str(tmp_path / "r.sqlite3"))
    db, directory, files = Database(tmp_path / "r.sqlite3"), FakeDirectory(), FakeFiles()
    for name, number, status in (("25-5", "5", "left"), ("26-5", "5", "active"), ("26-7", "7", "active"), ("8", "8", "active")):
        guid, sid = directory.create_student(name, number, "A", "B", "9-A", "x")
        p = db.add_person(username=name, number=number, given="A", surname="B", year=2026, ad_guid=guid, ad_sid=sid)
        db.set_status(p.id, status)
    db.close()
    monkeypatch.setattr(cli, "_registry", lambda cfg, db: Registry(cfg, db, directory, files=files))
    monkeypatch.setattr(cli.Config, "require_directory", lambda self: None)
    directory.close = lambda: None
    run = lambda *a: cli.main(["--env-file", str(tmp_path / "no.env"), "plain-usernames", *a])  # noqa: E731
    assert run() == 0 and "Dry run" in capsys.readouterr().out and "26-5" in directory.users
    assert run("--apply") == 0
    out = capsys.readouterr().out
    assert "25-5       stays" in out and "renamed: 2 of 2" in out
    assert set(directory.users) == {"25-5", "5", "7", "8"}


# Through the web service ----------------------------------------------------------------------------------

STUDENTS = "/api/accounts/students"
TERM = "/api/accounts/term"


@pytest.fixture
def client(setup):  # noqa: F811
    client = setup[0]
    client.post(f"/api/accounts/import/{preview(client).json()['id']}/apply", json={}, headers=ADMIN)
    return client


def test_only_account_admins_delete_and_only_when_they_confirm(client, setup):  # noqa: F811
    for method, path in (("DELETE", f"{STUDENTS}/1409"), ("GET", TERM), ("PATCH", TERM), ("POST", f"{TERM}/kept"),
                         ("POST", f"{TERM}/clear"), ("POST", f"{TERM}/kept/read")):
        assert client.request(method, path, headers=TEACHER).status_code == 403, path
    bulk = {"action": "remove", "usernames": ["663", "100"]}
    assert client.post(f"{STUDENTS}/bulk", json=bulk, headers=ADMIN).status_code == 400
    assert client.post(f"{STUDENTS}/bulk", json={**bulk, "confirm": 2}, headers=ADMIN).json()["removed"] == ["663", "100"]
    assert client.delete(f"{STUDENTS}/1409", headers=ADMIN).json()["removed"] == ["1409"]
    assert client.delete(f"{STUDENTS}/1409", headers=ADMIN).status_code == 400
    assert setup[1].users == {}


def test_the_pc_server_fetches_what_happened_to_accounts(client):
    url, token = "/api/system/account-changes", {"Authorization": f"Bearer {TOKEN}"}
    assert client.get(url).status_code == 401
    client.delete(f"{STUDENTS}/663", headers=ADMIN)
    out = client.patch(f"{STUDENTS}/1409", json={"number": "1500", "surname": "Kaya"}, headers=ADMIN).json()
    assert out["renumbered"] == [{"from": "1409", "to": "1500"}]
    changes = client.get(url, headers=token).json()["changes"]
    assert [(c["username"], c["newUsername"]) for c in changes] == [("663", None), ("1409", "1500")]
    client.post(url, json={"done": [changes[0]["id"]]}, headers=token)
    assert [c["username"] for c in client.get(url, headers=token).json()["changes"]] == ["1409"]


def test_the_yearly_clearing(client):
    def read(text):
        return client.post(f"{TERM}/kept/read", params={"name": "kalsin.csv"}, content=text.encode(), headers=ADMIN)

    r = read("No,Ad Soyad\n1409,Ayşe Nur Yılmaz\n663,Başka Biri\n5,Yok Öyle\n").json()
    assert [s["username"] for s in r["found"]] == ["1409"]
    assert r["other"] == [{"number": "663", "name": "Başka Biri", "account": "Işıl Çelik"}]
    assert r["unknown"] == [{"number": "5", "name": "Yok Öyle"}]
    assert read("Ad\nAyşe\n").status_code == 422

    assert client.post(f"{TERM}/kept", json={"usernames": ["1409", "663"]}, headers=ADMIN).json()["kept"] == ["1409", "663"]
    client.post(f"{TERM}/kept", json={"usernames": ["1409"], "only": True}, headers=ADMIN)
    t = client.get(TERM, headers=ADMIN).json()
    assert [s["username"] for s in t["kept"]] == ["1409"] and sorted(t["clear"]) == ["100", "663"]
    assert client.post(f"{TERM}/clear", json={"usernames": ["1409"]}, headers=ADMIN).status_code == 400
    assert client.post(f"{TERM}/clear", json={"usernames": t["clear"]}, headers=ADMIN).json() == {"done": 2}
    assert client.post(f"{TERM}/clear", json={"usernames": ["100"] * 51}, headers=ADMIN).status_code == 400


def test_the_waiting_period_is_set_from_the_dashboard(client):
    assert client.get(TERM, headers=ADMIN).json()["leaverDays"] == 30
    for bad in (0, -1, 3651, "5", True, 1.5):
        assert client.patch(TERM, json={"leaverDays": bad}, headers=ADMIN).status_code == 400, bad
    assert client.patch(TERM, json={}, headers=ADMIN).status_code == 400
    for days in (7, None):
        assert client.patch(TERM, json={"leaverDays": days}, headers=ADMIN).status_code == 200
        assert client.get(TERM, headers=ADMIN).json()["leaverDays"] == days


def test_an_import_can_delete_those_missing_from_it(client):
    one = "Öğrenci No,Adı,Soyadı,Sınıfı\n1409,Ayşe Nur,Yılmaz,9-A\n".encode()
    apply = f"/api/accounts/import/{preview(client, one).json()['id']}/apply"
    out = client.post(apply, json={"confirm": 2, "remove": True}, headers=ADMIN).json()
    assert sorted(out["removed"]) == ["100", "663"] and out["disabled"] == []


def test_the_service_deletes_leavers_by_itself(cfg):
    import time

    from starlette.testclient import TestClient

    from mlab_registry.server import create_app

    cfg = dataclasses.replace(cfg, token=TOKEN, home_share=r"\\dc1\users")
    db, directory, files = Database(cfg.db_path), FakeDirectory(), FakeFiles()
    registry = Registry(cfg, db, directory, ensure_homes=lambda jobs: [], write_slips=False, files=files)
    registry.apply(make_plan(FIRST, db.people(2026), 2026))
    registry.set_active("100", False, 2026)
    db.conn.execute("UPDATE person SET left_on = '2026-01-01' WHERE username = '100'")
    db.conn.commit()
    app = create_app(cfg, lambda: directory, ensure_homes=lambda jobs: [], files=files, leavers_every=0.02)
    with TestClient(app):
        for _ in range(100):
            if "100" not in directory.users:
                break
            time.sleep(0.02)
    assert set(directory.users) == {"1409", "663"}
    assert [(h.by, h.detail) for h in db.history() if h.action == "remove"] == [("bekleme süresi", "100")]
