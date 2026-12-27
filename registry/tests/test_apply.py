"""Two school years end to end against a fake directory and fake file server."""

import dataclasses

from mlab_registry.apply import Registry
from mlab_registry.config import Config
from mlab_registry.db import Database
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row

from conftest import FakeDirectory, FakeFiles


def members(directory, klass):
    return {dn.split(",")[0][3:] for dn in directory.groups.get(f"CN=class-{klass},OU=Classes", ())}


def rows(*items):
    return [Row(n, g, s, k, "test") for n, g, s, k in items]


def test_two_school_years(tmp_path):
    cfg = dataclasses.replace(Config.from_env(), slips_dir=tmp_path / "slips", quota_default="1g")
    db = Database(tmp_path / "r.sqlite3")
    directory, home_jobs, files = FakeDirectory(), [], FakeFiles()
    reg = Registry(cfg, db, directory, ensure_homes=lambda jobs: home_jobs.extend(jobs) or
                   [j.username for j in jobs], files=files)

    # 2026-27: three new students.
    year1 = rows(("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("663", "Işıl", "Çelik", "9-A"),
                 ("100", "Can", "Er", "12-B"))
    out = reg.apply(make_plan(year1, db.people(2026), 2026))
    assert out.created == ["1409", "663", "100"]
    assert members(directory, "9-A") == {"1409", "663"}
    assert [(j.username, j.rid, j.quota) for j in home_jobs] == [
        ("1409", 1101, "1g"), ("663", 1102, "1g"), ("100", 1103, "1g")]
    html = out.slips.read_text(encoding="utf-8")
    assert all(directory.users[u]["password"] in html for u in out.created)

    # 2027-28: 100 graduated and the school reused the number; 663 changed class; 1409 continues.
    year2 = rows(("1409", "Ayşe Nur", "Yılmaz", "10-A"), ("663", "Işıl", "Çelik", "10-B"),
                 ("100", "Deniz", "Ak", "9-A"), ("2001", "Ece", "Su", "9-A"))
    plan = make_plan(year2, db.people(2027), 2027)
    assert len(plan.review) == 1  # 100 belongs to active 100 with another name
    out = reg.apply(plan)
    assert out.created == ["2001"]
    assert sorted(out.moved) == ["1409", "663"]
    assert out.disabled == []  # 100 is in the file, so it isn't "missing"
    assert members(directory, "9-A") == {"2001"}
    assert members(directory, "12-B") == set()

    # The admin decides 100 is a different student: the old account and its files go, a new one is created (ADR 0030).
    review = db.open_reviews()[0]
    out = reg.resolve(review.id, "new")
    assert out.removed == ["100"] and out.created == ["100"] and files.done == [("remove", "100")]
    assert directory.users["100"]["name"] == "Deniz Ak" and directory.users["100"]["enabled"]
    assert members(directory, "9-A") == {"2001", "100"}
    assert db.open_reviews() == []

    # Re-running the same import changes nothing.
    plan = make_plan(year2, db.people(2027), 2027)
    assert plan.changes == 0 and plan.review == []

    # A forgotten password.
    out = reg.reset(["663"])
    assert directory.users["663"]["password"] in out.slips.read_text(encoding="utf-8")

    # 2028-29: only 1409 remains in the list: the others are disabled, nothing is deleted.
    plan = make_plan(rows(("1409", "Ayşe Nur", "Yılmaz", "11-A")), db.people(2028), 2028)
    out = reg.apply(plan)
    assert sorted(out.disabled) == ["100", "2001", "663"]
    assert len(directory.users) == 4 and len(files.done) == 1
