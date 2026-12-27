"""Carry out plans, password resets, review decisions, single-account edits and staff accounts
(ADR 0010) against AD, home folders and the DB.

Order matters for recovery: each person is written to AD, then to the DB, one at a time. Slips
are written (or, for the web service, handed back) in a `finally`, so passwords already set in AD
are never lost to a later error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from mlab_registry import homes, passwords, slips
from mlab_registry.classes import group_name, normalize_class
from mlab_registry.config import Config
from mlab_registry.db import Database, Person, StaffMember
from mlab_registry.names import staff_username_candidates, tidy_name
from mlab_registry.plan import Plan
from mlab_registry.sources import Row
from mlab_registry.years import current_school_year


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
    def account_exists(self, username: str) -> bool: ...
    def group_dn(self, name: str) -> str: ...
    def create_staff(self, username: str, given: str, surname: str, password: str) -> tuple[str, str]: ...
    def set_member_of(self, username: str, wanted: list[str], managed: list[str]) -> None: ...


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
    issued: list[slips.Slip] = field(default_factory=list)  # handed back instead of a file
    staff: StaffMember | None = None
    general_pcs: list[str] = field(default_factory=list)  # allowed on general PCs, or no longer

ROLE_LABELS = {"teacher": "Öğretmenler", "admin": "Yöneticiler"}  # slip page titles for staff
BULK_ACTIONS = ("reset", "move", "disable", "enable", "allow-general", "deny-general")


class Registry:
    def __init__(self, cfg: Config, db: Database, directory: DirectoryAPI,
                 ensure_homes: Callable[[list[homes.HomeJob]], list[str]] | None = None,
                 write_slips: bool = True):
        """write_slips=False (the web service): new passwords come back in Outcome.issued, and
        no slip file is written."""
        self.cfg = cfg
        self.db = db
        self.dir = directory
        self.ensure_homes = ensure_homes or (lambda jobs: homes.ensure(cfg, jobs))
        self.write_slips = write_slips

    # Building blocks --------------------------------------------------------------------

    def _home_job(self, username: str, sid: str) -> homes.HomeJob:
        return homes.student_job(self.cfg, username, sid)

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
        out.issued = list(issued)
        if issued and self.write_slips:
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
                raise ValueError(f"{username}: aktif öğrenci değil")
            people.append(person)
        try:
            for person in people:
                self._reset_one(person, issued, out)
        finally:
            self._write_slips(issued, "reset", out)
        return out

    def _reset_one(self, person: Person, issued: list[slips.Slip], out: Outcome) -> None:
        password = passwords.generate(person.username, person.full_name)
        self.dir.reset_password(person.username, password)
        # This school year's class, or the latest one if they aren't enrolled this year.
        current = self.db.person(id=person.id, year=current_school_year())
        if not current.klass:
            current = self.db.person(id=person.id, year=self.latest_year(person.id))
        issued.append(slips.Slip(person.username, password, person.given, person.surname, current.klass or ""))
        self.db.log("reset", person.id)
        out.reset.append(person.username)

    def bulk(self, action: str, usernames: list[str], year: int,
             klass: str | None = None) -> tuple[Outcome, list[tuple[str, str]]]:
        """One action for many students (ADR 0010): "reset", "move" (to `klass`), "disable",
        "enable" (in `klass`, or their class this year), "allow-general" or "deny-general" (ADR 0029). Each student succeeds or fails alone, so
        a refusal halfway never loses the passwords already set; the failures come back with
        their reasons. Class groups and home folders are synced once, at the end."""
        from ldap3.core.exceptions import LDAPException

        if action not in BULK_ACTIONS:
            raise ValueError(f"bilinmeyen işlem: {action!r}")
        if action == "move" and not klass:
            raise ValueError("sınıf adı girin, ör. 9-A")
        klass = normalize_class(klass) if klass else None
        out, issued, jobs, failed = Outcome(), [], [], []
        try:
            for username in dict.fromkeys(usernames):
                try:
                    person = self._student(username, year)
                    if action == "reset":
                        if person.status != "active":
                            raise ValueError(f"{username}: aktif öğrenci değil")
                        self._reset_one(person, issued, out)
                    elif action == "move":
                        if person.klass != klass:
                            self.move(username, klass, year, sync=False)
                            out.moved.append(username)
                    elif action == "disable":
                        if person.status == "active":
                            self._disable(person, out)
                    elif action in ("allow-general", "deny-general"):
                        self.set_general_pcs(username, action == "allow-general", out)
                    elif person.status != "active":
                        jobs.append(self._enable(person, klass, year, out))
                except (ValueError, LDAPException) as e:
                    failed.append((username, str(e)))
        finally:
            try:
                if out.moved or out.disabled or out.reactivated:
                    self.sync_groups(year)
                if jobs:
                    out.homes_done = len(self.ensure_homes(jobs))
            finally:
                self._write_slips(issued, "reset", out)
        return out, failed

    def resolve(self, review_id: int, decision: str) -> Outcome:
        """decision: "same" (the existing student, renamed), "new" (a reused number), "dismiss"."""
        review = self.db.review(review_id)
        if review is None:
            raise ValueError(f"açık karar yok: #{review_id}")
        out, issued, jobs = Outcome(), [], []
        try:
            if decision == "same":
                if review.person_id is None:
                    raise ValueError(f"#{review_id} için mevcut öğrenci yok: yeni öğrenci veya yok say seçin")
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
                raise ValueError(f"bilinmeyen karar: {decision!r}")
            self.db.resolve_review(review_id, decision)
            if decision != "dismiss":
                self._finish(review.year, jobs, out)
        finally:
            self._write_slips(issued, f"review-{review_id}", out)
        return out

    # Single students (ADR 0010) ---------------------------------------------------------

    def _student(self, username: str, year: int | None = None) -> Person:
        person = self.db.person(username=username, year=year)
        if person is None:
            raise ValueError(f"{username}: böyle bir öğrenci yok")
        return person

    def rename(self, username: str, given: str, surname: str) -> None:
        person = self._student(username)
        given, surname = tidy_name(given), tidy_name(surname)
        if not given or not surname:
            raise ValueError("ad ve soyad girin")
        self.dir.set_name(person.username, given, surname)
        self.db.set_name(person.id, given, surname)

    def set_general_pcs(self, username: str, allowed: bool, out: Outcome | None = None) -> None:
        """Whether the student may sign in to general PCs (ADR 0029), from the PC's next sign-in on."""
        person = self._student(username)
        if allowed and person.status != "active":
            raise ValueError(f"{username}: aktif öğrenci değil")
        if person.general_pcs == allowed:
            return
        group = self.cfg.general_pcs_group
        self.dir.set_member_of(person.username, [group] if allowed else [], [group])
        self.db.set_general_pcs(person.id, allowed)
        if out is not None:
            out.general_pcs.append(person.username)

    def move(self, username: str, klass: str, year: int, *, sync: bool = True) -> None:
        person = self._student(username, year)
        if person.status != "active":
            raise ValueError(f"{username} devre dışı: önce sınıfıyla yeniden etkinleştirin")
        klass = normalize_class(klass)
        self.dir.set_class(person.username, klass)
        self.db.enroll(person.id, year, klass)
        self.db.log("class", person.id, f"{year} {klass}")
        if sync:
            self.sync_groups(year)

    def set_active(self, username: str, active: bool, year: int, klass: str | None = None) -> Outcome:
        """Disable, or enable again in `klass` (or the class they're already in this year)."""
        person = self._student(username, year)
        out = Outcome()
        if not active:
            if person.status == "active":
                self._disable(person, out)
                self.sync_groups(year)
            return out
        self._finish(year, [self._enable(person, klass, year, out)], out)
        return out

    def _enable(self, person: Person, klass: str | None, year: int, out: Outcome) -> homes.HomeJob:
        """Enables the account in `klass` (or its class this year); the home folder job is the caller's."""
        klass = normalize_class(klass) if klass else person.klass
        if not klass:
            raise ValueError(f"{person.username} için {year} sınıfı yok: etkinleştirmek için sınıf girin")
        self.dir.set_enabled(person.username, True)
        self.dir.set_class(person.username, klass)
        if person.status != "active":
            self.db.set_status(person.id, "active")
        self.db.enroll(person.id, year, klass)
        out.reactivated.append(person.username)
        return self._home_job(person.username, person.ad_sid)

    # Staff (ADR 0010) -------------------------------------------------------------------

    @property
    def _managed_groups(self) -> list[str]:
        return [self.cfg.teachers_group, self.cfg.admins_group, self.cfg.account_admins_group]

    def _staff_groups(self, role: str, accounts: bool) -> list[str]:
        if role not in ROLE_LABELS:
            raise ValueError(f"bilinmeyen görev: {role!r}")
        return [self.cfg.teachers_group if role == "teacher" else self.cfg.admins_group,
                *([self.cfg.account_admins_group] if accounts else [])]

    def _staff_member(self, username: str) -> StaffMember:
        member = self.db.staff_member(username)
        if member is None:
            raise ValueError(f"{username}: böyle bir personel yok")
        return member

    def add_staff(self, given: str, surname: str, role: str, accounts: bool = False) -> Outcome:
        given, surname = tidy_name(given), tidy_name(surname)
        if not given or not surname:
            raise ValueError("ad ve soyad girin")
        groups = self._staff_groups(role, accounts)
        for group in self._managed_groups:
            self.dir.group_dn(group)  # a missing group stops us before anything is made
        username = next(name for name in staff_username_candidates(given, surname)
                        if not self.db.staff_username_taken(name) and not self.dir.account_exists(name))
        out, issued = Outcome(), []
        try:
            self.dir.ensure_structure()
            password = passwords.generate(username, f"{given} {surname}")
            guid, sid = self.dir.create_staff(username, given, surname, password)
            issued.append(slips.Slip(username, password, given, surname, ROLE_LABELS[role]))
            out.staff = self.db.add_staff(username=username, given=given, surname=surname, role=role,
                                          accounts=accounts, ad_guid=guid, ad_sid=sid)
            self.dir.set_member_of(username, groups, self._managed_groups)
            out.created.append(username)
            out.homes_done = len(self.ensure_homes([homes.staff_job(self.cfg, username, sid)]))
        finally:
            self._write_slips(issued, "staff", out)
        return out

    def update_staff(self, username: str, *, role: str | None = None, accounts: bool | None = None,
                     active: bool | None = None, given: str | None = None, surname: str | None = None) -> None:
        member = self._staff_member(username)
        if role is not None or accounts is not None:
            role = role or member.role
            accounts = member.accounts if accounts is None else accounts
            self.dir.set_member_of(member.username, self._staff_groups(role, accounts), self._managed_groups)
            self.db.update_staff(member.id, role=role, accounts=accounts)
        if active is not None and active != (member.status == "active"):
            # Groups stay as they are: a disabled account can't sign in, and enabling it restores the role.
            self.dir.set_enabled(member.username, active)
            self.db.update_staff(member.id, status="active" if active else "left")
        if given is not None or surname is not None:
            given, surname = tidy_name(given or member.given), tidy_name(surname or member.surname)
            self.dir.set_name(member.username, given, surname)
            self.db.update_staff(member.id, given=given, surname=surname)

    def reset_staff(self, username: str) -> Outcome:
        member = self._staff_member(username)
        if member.status != "active":
            raise ValueError(f"{username} devre dışı")
        out, issued = Outcome(), []
        try:
            password = passwords.generate(member.username, member.full_name)
            self.dir.reset_password(member.username, password)
            issued.append(slips.Slip(member.username, password, member.given, member.surname,
                                     ROLE_LABELS[member.role]))
            self.db.log("staff reset", member.id)
            out.reset.append(member.username)
        finally:
            self._write_slips(issued, "staff-reset", out)
        return out

    def latest_year(self, person_id: str) -> int | None:
        row = self.db.conn.execute("SELECT max(year) FROM enrollment WHERE person_id = ?",
                                   (person_id,)).fetchone()
        return row[0]
