"""Carry out plans, password resets and review decisions against AD, home folders and the DB.

Order matters for recovery: each person is written to AD, then to the DB, one at a time. Slips
are written in a `finally`, so passwords already set in AD are never lost to a later error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from mlab_registry import homes, passwords, slips
from mlab_registry.classes import group_name
from mlab_registry.config import Config
from mlab_registry.db import Database, Person
from mlab_registry.plan import Plan
from mlab_registry.sources import Row


class DirectoryAPI(Protocol):
    def user_dn(self, username: str) -> str: ...
    def ensure_structure(self) -> None: ...
    def ensure_group(self, klass: str) -> str: ...
    def class_groups(self) -> dict[str, str]: ...
    def set_group_members(self, group_dn: str, member_dns: list[str]) -> None: ...
    def create_student(self, username: str, number: str, given: str, surname: str, klass: str,
                       password: str) -> tuple[str, str]: ...
    def set_class(self, username: str, klass: str) -> None: ...
    def set_name(self, username: str, given: str, surname: str) -> None: ...
    def set_enabled(self, username: str, enabled: bool) -> None: ...
    def reset_password(self, username: str, password: str) -> None: ...


@dataclass
class Outcome:
    created: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    reactivated: list[str] = field(default_factory=list)
    disabled: list[str] = field(default_factory=list)
    reset: list[str] = field(default_factory=list)
    homes_done: int = 0
    reviews: int = 0
    slips: Path | None = None


class Registry:
    def __init__(self, cfg: Config, db: Database, directory: DirectoryAPI,
                 ensure_homes: Callable[[list[homes.HomeJob]], list[str]] | None = None):
        self.cfg = cfg
        self.db = db
        self.dir = directory
        self.ensure_homes = ensure_homes or (lambda jobs: homes.ensure(cfg, jobs))

    # Building blocks --------------------------------------------------------------------

    def _home_job(self, username: str, sid: str) -> homes.HomeJob:
        return homes.HomeJob(username, sid, self.cfg.quota_default)

    def _create(self, row: Row, year: int, out: Outcome, issued: list[slips.Slip],
                jobs: list[homes.HomeJob]) -> Person:
        username = self.db.next_username(year, row.number)
        password = passwords.generate(username, row.full_name)
        guid, sid = self.dir.create_student(username, row.number, row.given, row.surname,
                                            row.klass, password)
        issued.append(slips.Slip(username, password, row.given, row.surname, row.klass))
        person = self.db.add_person(username=username, number=row.number, given=row.given,
                                    surname=row.surname, year=year, ad_guid=guid, ad_sid=sid)
        self.db.enroll(person.id, year, row.klass)
        jobs.append(self._home_job(username, sid))
        out.created.append(username)
        return person

    def _disable(self, person: Person, out: Outcome) -> None:
        self.dir.set_enabled(person.username, False)
        self.db.set_status(person.id, "left")
        out.disabled.append(person.username)

    def _write_slips(self, issued: list[slips.Slip], label: str, out: Outcome) -> None:
        if issued:
            out.slips = slips.write(issued, self.cfg.slips_dir, label, self.cfg.school_name,
                                    self.cfg.web_url)

    def _finish(self, year: int, jobs: list[homes.HomeJob], out: Outcome) -> None:
        self.sync_groups(year)
        if jobs:
            out.homes_done = len(self.ensure_homes(jobs))

    def sync_groups(self, year: int) -> None:
        """Make each class group's members exactly the active students enrolled in it this year."""
        members = self.db.class_members(year)
        existing = self.dir.class_groups()
        for klass, people in members.items():
            dn = existing.get(group_name(klass)) or self.dir.ensure_group(klass)
            self.dir.set_group_members(dn, [self.dir.user_dn(p.username) for p in people])
        wanted = {group_name(k) for k in members}
        for name, dn in existing.items():
            if name not in wanted:
                self.dir.set_group_members(dn, [])

    # Operations -------------------------------------------------------------------------

    def apply(self, plan: Plan) -> Outcome:
        out, issued, jobs = Outcome(), [], []
        try:
            self.dir.ensure_structure()
            for row in plan.create:
                self._create(row, plan.year, out, issued, jobs)
            for person, row in plan.reactivate:
                self.dir.set_enabled(person.username, True)
                self.dir.set_class(person.username, row.klass)
                self.db.set_status(person.id, "active")
                self.db.enroll(person.id, plan.year, row.klass)
                jobs.append(self._home_job(person.username, person.ad_sid))
                out.reactivated.append(person.username)
            for person, row in plan.move:
                self.dir.set_class(person.username, row.klass)
                self.db.enroll(person.id, plan.year, row.klass)
                self.db.log("class", person.id, f"{plan.year} {row.klass}")
                out.moved.append(person.username)
            for person, row in plan.keep:
                self.db.enroll(person.id, plan.year, row.klass)
            for person in plan.disable:
                self._disable(person, out)
            self.db.record_reviews(plan.year, [
                (i.row.number, i.row.given, i.row.surname, i.row.klass, i.reason,
                 i.person.id if i.person else None) for i in plan.review], replace=not plan.partial)
            out.reviews = len(plan.review)
            self._finish(plan.year, jobs, out)
        finally:
            self._write_slips(issued, f"import-{plan.year}", out)
        return out

    def reset(self, usernames: list[str]) -> Outcome:
        out, issued = Outcome(), []
        people = []
        for username in usernames:
            person = self.db.person(username=username)
            if person is None or person.status != "active":
                raise ValueError(f"{username}: not an active student in the registry")
            people.append(person)
        try:
            for person in people:
                password = passwords.generate(person.username, person.full_name)
                self.dir.reset_password(person.username, password)
                current = self.db.person(id=person.id, year=self.latest_year(person.id))
                issued.append(slips.Slip(person.username, password, person.given, person.surname,
                                         current.klass or ""))
                self.db.log("reset", person.id)
                out.reset.append(person.username)
        finally:
            self._write_slips(issued, "reset", out)
        return out

    def resolve(self, review_id: int, decision: str) -> Outcome:
        """decision: "same" (the existing student, renamed), "new" (a reused number), "dismiss"."""
        review = self.db.review(review_id)
        if review is None:
            raise ValueError(f"no open review #{review_id}")
        out, issued, jobs = Outcome(), [], []
        try:
            if decision == "same":
                if review.person_id is None:
                    raise ValueError(f"review #{review_id} has no existing student; use --new or --dismiss")
                person = self.db.person(id=review.person_id)
                self.dir.set_name(person.username, review.given, review.surname)
                self.dir.set_class(person.username, review.klass)
                self.db.set_name(person.id, review.given, review.surname)
                self.db.enroll(person.id, review.year, review.klass)
                out.moved.append(person.username)
            elif decision == "new":
                if review.person_id:
                    old = self.db.person(id=review.person_id)
                    if old.status == "active":
                        self._disable(old, out)
                row = Row(review.number, review.given, review.surname, review.klass, f"review #{review_id}")
                self._create(row, review.year, out, issued, jobs)
            elif decision != "dismiss":
                raise ValueError(f"unknown decision {decision!r}")
            self.db.resolve_review(review_id, decision)
            if decision != "dismiss":
                self._finish(review.year, jobs, out)
        finally:
            self._write_slips(issued, f"review-{review_id}", out)
        return out

    def latest_year(self, person_id: str) -> int | None:
        row = self.db.conn.execute("SELECT max(year) FROM enrollment WHERE person_id = ?",
                                   (person_id,)).fetchone()
        return row[0]
