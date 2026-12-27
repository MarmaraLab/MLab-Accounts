"""Staff accounts and single-student edits (ADR 0010), against the fake directory. Synthetic names."""

import sqlite3
from datetime import date

import pytest

from mlab_registry.apply import Registry
from mlab_registry.db import SCHEMA_VERSION, Database
from mlab_registry.names import staff_username_base, staff_username_candidates
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row

from conftest import FakeDirectory, in_group


def registry(cfg, write_slips=False):
    db, directory, jobs = Database(cfg.db_path), FakeDirectory(), []
    reg = Registry(cfg, db, directory, ensure_homes=lambda j: jobs.extend(j) or [x.username for x in j],
                   write_slips=write_slips)
    return reg, db, directory, jobs


def test_staff_usernames_spell_turkish_in_ascii():
    assert staff_username_base("Ayşe Nur", "Kaya-Öztürk") == "ayse.kayaozturk"
    assert staff_username_base("İSMAİL", "IŞIK") == "ismail.isik"
    assert staff_username_base("Şükrü", "O'Neil") == "sukru.oneil"
    names = staff_username_candidates("Muhammed", "Abdurrahmanoğlu")
    assert [next(names) for _ in range(3)] == ["muhammed.abdurrahman", "muhammed.abdurrahma2", "muhammed.abdurrahma3"]
    with pytest.raises(ValueError):
        staff_username_base("Ali", "---")


def test_a_version_1_database_is_migrated(tmp_path):
    path = tmp_path / "r.sqlite3"
    Database(path).close()
    conn = sqlite3.connect(path)  # back to version 1, as the trial's file was
    conn.executescript("DROP TABLE staff; ALTER TABLE event DROP COLUMN by; "
                       "ALTER TABLE person DROP COLUMN general_pcs; ALTER TABLE person DROP COLUMN keep_files; "
                       "ALTER TABLE review DROP COLUMN kind; ALTER TABLE review DROP COLUMN missing; "
                       "DROP TABLE setting; DROP TABLE account_change; PRAGMA user_version = 1;")
    conn.execute("INSERT INTO person (id, username, school_number, given_name, surname, status, created_year, left_on, "
                 "created_at) VALUES ('i', '25-5', '5', 'A', 'B', 'left', 2025, '2025-01-01', 'x')")
    conn.execute("INSERT INTO event (at, action) VALUES ('2026-12-11T00:00:00+00:00', 'create')")
    conn.commit()
    conn.close()
    db = Database(path)
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert [(h.action, h.by) for h in db.history()] == [("create", None)]
    assert db.staff() == []
    # The waiting period (ADR 0030) starts at the update for those who left before.
    assert db.leaver_days() == 30 and db.person(username="25-5").left_on == date.today().isoformat()
    assert db.leavers_due(date.today()) == []


def test_staff_from_creation_to_leaving(cfg):
    reg, db, directory, jobs = registry(cfg)
    db.actor = "bt-yonetici"
    directory.outside.add("ayse.kaya")  # someone made by hand already has it
    out = reg.add_staff("AYŞE", "KAYA", "teacher")
    assert out.created == ["ayse.kaya2"] and out.staff.role == "teacher"
    assert [(s.username, s.klass) for s in out.issued] == [("ayse.kaya2", "Öğretmenler")]
    assert out.slips is None  # the web service hands passwords back, never to a file
    assert directory.users["ayse.kaya2"]["password"] == out.issued[0].password
    assert in_group(directory, "MLab Teachers", "ayse.kaya2")
    assert [(j.username, j.quota) for j in jobs] == [("ayse.kaya2", "5g")]

    reg.update_staff("ayse.kaya2", role="admin", accounts=True)
    assert not in_group(directory, "MLab Teachers", "ayse.kaya2")
    assert in_group(directory, "MLab PC Admins", "ayse.kaya2") and in_group(directory, "MLab Account Admins", "ayse.kaya2")

    reg.update_staff("ayse.kaya2", active=False)
    assert directory.users["ayse.kaya2"]["enabled"] is False
    with pytest.raises(ValueError, match="devre dışı"):
        reg.reset_staff("ayse.kaya2")
    reg.update_staff("ayse.kaya2", active=True)
    out = reg.reset_staff("ayse.kaya2")
    assert directory.users["ayse.kaya2"]["password"] == out.issued[0].password

    # A second Ayşe Kaya never gets a username that was ever used.
    assert reg.add_staff("Ayşe", "Kaya", "teacher").created == ["ayse.kaya3"]
    assert [h.action for h in db.history()][:3] == ["staff create", "staff reset", "staff reactivate"]
    assert {h.by for h in db.history()} == {"bt-yonetici"}


def test_a_missing_group_stops_before_anything_is_made(cfg):
    reg, db, directory, _ = registry(cfg)
    directory.known_groups.discard("MLab Account Admins")
    with pytest.raises(ValueError, match="MLab Account Admins"):
        reg.add_staff("Can", "Er", "teacher")
    assert directory.users == {} and db.staff() == []


def test_one_student_renamed_moved_disabled_and_back(cfg):
    reg, db, directory, jobs = registry(cfg)
    reg.apply(make_plan([Row("1409", "Ayşe", "Yılmaz", "9-A", "t"), Row("663", "Işıl", "Çelik", "9-A", "t")],
                        db.people(2026), 2026))
    db.actor = "bt-yonetici"
    reg.rename("1409", "ayşe nur", "yılmaz")
    assert db.person(username="1409").full_name == "Ayşe Nur Yılmaz"
    reg.move("1409", "9/b", 2026)
    assert db.person(username="1409", year=2026).klass == "9-B"
    assert directory.groups["CN=class-9-B,OU=Classes"] == {"CN=1409,OU=Students"}

    reg.set_active("663", False, 2026)
    assert directory.users["663"]["enabled"] is False
    assert directory.groups["CN=class-9-A,OU=Classes"] == set()
    with pytest.raises(ValueError, match="devre dışı"):
        reg.move("663", "10-A", 2026)
    jobs.clear()
    out = reg.set_active("663", True, 2026, "10-a")
    assert out.reactivated == ["663"] and [j.username for j in jobs] == ["663"]
    assert db.person(username="663", year=2026).klass == "10-A"
    assert [h.action for h in db.history(3)] == ["reactivate", "disable", "class"]


def test_a_reset_slip_shows_this_years_class(cfg, monkeypatch):
    from mlab_registry import apply

    reg, db, _, _ = registry(cfg)
    reg.apply(make_plan([Row("1409", "Ayşe", "Yılmaz", "9-A", "t")], db.people(2026), 2026))
    reg.apply(make_plan([Row("1409", "Ayşe", "Yılmaz", "10-A", "t")], db.people(2027), 2027))  # next year's list, early
    monkeypatch.setattr(apply, "current_school_year", lambda: 2026)
    assert [s.klass for s in reg.reset(["1409"]).issued] == ["9-A"]
    monkeypatch.setattr(apply, "current_school_year", lambda: 2028)  # not enrolled: the latest class
    assert [s.klass for s in reg.reset(["1409"]).issued] == ["10-A"]
