"""Shared test doubles: a fake directory (AD) and a fake file server."""

import dataclasses

import pytest

from mlab_registry.ad import StaffAccount
from mlab_registry.config import Config
from mlab_registry.homes import HomesError


class FakeDirectory:
    def __init__(self):
        self.users: dict[str, dict] = {}
        self.groups: dict[str, set[str]] = {}
        self.rid = 1100
        self.outside: set[str] = set()  # accounts in AD the registry didn't make
        self.foreign: list[StaffAccount] = []
        self.taken: list[str] = []
        self.known_groups = {"MLab Teachers", "MLab PC Admins", "MLab Account Admins", "MLab General PC Users"}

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

    def rename_student(self, username, new, number):
        if username != new:
            self.users[new] = self.users.pop(username)
            for members in self.groups.values():  # AD keeps links to a renamed account
                if self.user_dn(username) in members:
                    members.discard(self.user_dn(username))
                    members.add(self.user_dn(new))
        self.users[new]["number"] = number

    def delete_student(self, username):
        self.users.pop(username, None)
        for members in self.groups.values():
            members.discard(self.user_dn(username))

    # Staff (ADR 0010)
    def account_dn(self, username):
        return f"CN={username},OU={'Staff' if '.' in username else 'Students'}"

    def account_exists(self, username):
        return username in self.users or username in self.outside

    def group_dn(self, name):
        if name not in self.known_groups:
            raise ValueError(f"AD group {name!r}: not found")
        return f"CN={name},OU=Groups"

    def create_staff(self, username, given, surname, password):
        self.rid += 1
        self.users[username] = dict(name=f"{given} {surname}", password=password, enabled=True,
                                    must_change=True, staff=True)
        return f"guid-{self.rid}", f"S-1-5-21-1-2-3-{self.rid}"

    def staff_accounts(self):
        """The registry's own, and `foreign` ones, made without it."""
        own = [StaffAccount(self.account_dn(u), u, *d["name"].rsplit(" ", 1), "teacher", False, d["enabled"])
               for u, d in self.users.items() if d.get("staff")]
        return own + self.foreign

    def take_over(self, account):
        self.rid += 1
        self.taken.append(account.username)
        return f"guid-{self.rid}", f"S-1-5-21-1-2-3-{self.rid}"

    def set_member_of(self, username, wanted, managed):
        for group in managed:
            members = self.groups.setdefault(self.group_dn(group), set())
            (members.add if group in wanted else members.discard)(self.account_dn(username))


class FakeFiles:
    """The file server: which folders exist, and what was asked of it."""

    def __init__(self):
        self.done: list[tuple] = []
        self.broken = False

    def _do(self, what, names):
        if self.broken:
            raise HomesError("disk away")
        self.done += [(what, *n) if isinstance(n, tuple) else (what, n) for n in names]
        return names

    def remove(self, jobs):
        return self._do("remove", [j.username for j in jobs])

    def clear(self, jobs):
        return self._do("clear", [j.username for j in jobs])

    def move(self, username, job):
        self._do("move", [(username, job.username)])


def in_group(directory, group, username):
    return directory.account_dn(username) in directory.groups.get(f"CN={group},OU=Groups", set())


@pytest.fixture
def cfg(tmp_path):
    return dataclasses.replace(Config.from_env(), slips_dir=tmp_path / "slips", quota_default="1g",
                               quota_staff="5g", db_path=tmp_path / "r.sqlite3")
