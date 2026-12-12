"""Two school years end to end against a fake directory and fake file server."""

import dataclasses

from mlab_registry.apply import Registry
from mlab_registry.config import Config
from mlab_registry.db import Database
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row


class FakeDirectory:
    def __init__(self):
        self.users: dict[str, dict] = {}
        self.groups: dict[str, set[str]] = {}
        self.rid = 1100

    def user_dn(self, username):
        return f"CN={username},OU=Students"

    def ensure_structure(self):
        pass

    def ensure_group(self, klass):
        dn = f"CN=class-{klass},OU=Classes"
        self.groups.setdefault(dn, set())
        return dn

    def class_groups(self):
        return {dn[3:].split(",")[0]: dn for dn in self.groups}

    def set_group_members(self, group_dn, member_dns):
        self.groups[group_dn] = set(member_dns)

    def create_student(self, username, number, given, surname, klass, password):
        self.rid += 1
        self.users[username] = dict(number=number, name=f"{given} {surname}", klass=klass,
                                    password=password, enabled=True, must_change=True)
        return f"guid-{self.rid}", f"S-1-5-21-1-2-3-{self.rid}"

    def set_class(self, username, klass):
        self.users[username]["klass"] = klass

    def set_name(self, username, given, surname):
        self.users[username]["name"] = f"{given} {surname}"

    def set_enabled(self, username, enabled):
        self.users[username]["enabled"] = enabled

    def reset_password(self, username, password):
        self.users[username].update(password=password, must_change=True)


def members(directory, klass):
    return {dn.split(",")[0][3:] for dn in directory.groups.get(f"CN=class-{klass},OU=Classes", ())}


def rows(*items):
    return [Row(n, g, s, k, "test") for n, g, s, k in items]


def test_two_school_years(tmp_path):
    cfg = dataclasses.replace(Config.from_env(), slips_dir=tmp_path / "slips", quota_default="1g")
    db = Database(tmp_path / "r.sqlite3")
    directory, home_jobs = FakeDirectory(), []
    reg = Registry(cfg, db, directory, ensure_homes=lambda jobs: home_jobs.extend(jobs) or
                   [j.username for j in jobs])

    # 2026-27: three new students.
    year1 = rows(("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("663", "Işıl", "Çelik", "9-A"),
                 ("100", "Can", "Er", "12-B"))
    out = reg.apply(make_plan(year1, db.people(2026), 2026))
    assert out.created == ["26-1409", "26-663", "26-100"]
    assert members(directory, "9-A") == {"26-1409", "26-663"}
    assert [(j.username, j.rid, j.quota) for j in home_jobs] == [
        ("26-1409", 1101, "1g"), ("26-663", 1102, "1g"), ("26-100", 1103, "1g")]
    html = out.slips.read_text(encoding="utf-8")
    assert all(directory.users[u]["password"] in html for u in out.created)

    # 2027-28: 100 graduated and the school reused the number; 663 changed class; 1409 continues.
    year2 = rows(("1409", "Ayşe Nur", "Yılmaz", "10-A"), ("663", "Işıl", "Çelik", "10-B"),
                 ("100", "Deniz", "Ak", "9-A"), ("2001", "Ece", "Su", "9-A"))
    plan = make_plan(year2, db.people(2027), 2027)
    assert len(plan.review) == 1  # 100 belongs to active 26-100 with another name
    out = reg.apply(plan)
    assert out.created == ["27-2001"]
    assert sorted(out.moved) == ["26-1409", "26-663"]
    assert out.disabled == []  # 100 is in the file, so it isn't "missing"
    assert members(directory, "9-A") == {"27-2001"}
    assert members(directory, "12-B") == set()

    # The admin decides 100 is a different student: old account disabled, new one created.
    review = db.open_reviews()[0]
    out = reg.resolve(review.id, "new")
    assert out.disabled == ["26-100"] and out.created == ["27-100"]
    assert directory.users["26-100"]["enabled"] is False
    assert members(directory, "9-A") == {"27-2001", "27-100"}
    assert db.open_reviews() == []

    # Re-running the same import changes nothing.
    plan = make_plan(year2, db.people(2027), 2027)
    assert plan.changes == 0 and plan.review == []

    # A forgotten password.
    out = reg.reset(["26-663"])
    assert directory.users["26-663"]["password"] in out.slips.read_text(encoding="utf-8")

    # 2028-29: only 1409 remains in the list: the others are disabled, nothing is deleted.
    plan = make_plan(rows(("1409", "Ayşe Nur", "Yılmaz", "11-A")), db.people(2028), 2028)
    out = reg.apply(plan)
    assert sorted(out.disabled) == ["26-663", "27-100", "27-2001"]
    assert len(directory.users) == 5
    assert db.next_username(2028, "100") == "28-100"
