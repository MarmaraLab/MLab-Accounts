"""Home folders on the file server: folder, NT ACL and XFS project quota (ADR 0003 / 0004).

All jobs of a run go to the server as one shell script: locally, or behind MLAB_HOMES_EXEC
(e.g. `docker compose exec -T dc1` in the trial).
"""

from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mlab_registry.config import Config

if TYPE_CHECKING:
    from mlab_registry.db import Database

# Owner Administrators; SYSTEM, Administrators and the student get full control, inherited by
# everything inside. Protected, so nothing inherits from the share root (where Domain Users only
# have traverse rights).
SDDL = "O:BAG:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{sid})"


class HomesError(Exception):
    pass


@dataclass(frozen=True)
class HomeJob:
    username: str
    sid: str
    quota: str  # e.g. "1g"; empty: no quota

    @property
    def rid(self) -> int:
        return int(self.sid.rsplit("-", 1)[1])


def student_job(cfg: Config, username: str, sid: str) -> HomeJob:
    """A student's folder: MLAB_QUOTA_DEFAULT."""
    return HomeJob(username, sid, cfg.quota_default)


def staff_job(cfg: Config, username: str, sid: str) -> HomeJob:
    """A staff member's folder (ADR 0010): MLAB_QUOTA_STAFF."""
    return HomeJob(username, sid, cfg.quota_staff)


@dataclass(frozen=True)
class Account:
    """An account the registry made, and the folder account creation gives it."""
    job: HomeJob
    staff: bool
    active: bool


def registry_accounts(cfg: Config, db: Database) -> tuple[list[Account], list[str]]:
    """Every student and staff account in the registry's database, disabled ones too (leavers
    keep their folders). Also returns the usernames with no SID recorded, which can't get one."""
    accounts, no_sid = [], []
    for staff, rows, make in ((False, db.people(), student_job), (True, db.staff(), staff_job)):
        for row in rows:
            if row.ad_sid:
                accounts.append(Account(make(cfg, row.username, row.ad_sid), staff, row.status == "active"))
            else:
                no_sid.append(row.username)
    return accounts, no_sid


def _checked(job: HomeJob) -> HomeJob:
    # Defence in depth: these values end up in a shell script run as root.
    # Students: 1409, or 26-1409[b] from before ADR 0030. Staff: ayse.kaya[2] (ADR 0010).
    if not re.fullmatch(r"[0-9]{1,9}|[0-9]{2}-[0-9]+[a-z]?|[a-z]+\.[a-z]+[0-9]*", job.username):
        raise HomesError(f"unexpected username {job.username!r}")
    if not re.fullmatch(r"S-1-5-21(-[0-9]+){4}", job.sid):
        raise HomesError(f"unexpected SID {job.sid!r}")
    if job.quota and not re.fullmatch(r"[0-9]+[kmgt]?", job.quota):
        raise HomesError(f"unexpected quota {job.quota!r}")
    return job


def script(cfg: Config, jobs: list[HomeJob]) -> str:
    q = shlex.quote
    lines = ["set -eu"]
    for job in map(_checked, jobs):
        folder = f"{cfg.homes_path}/{job.username}"
        lines.append(f"mkdir -p {q(folder)}")
        lines.append(f"samba-tool ntacl set {q(SDDL.format(sid=job.sid))} {q(folder)}"
                     f" --service={q(cfg.share_name)}")
        if job.quota:
            # One xfs_quota run per folder: within a run, "project -p" paths accumulate.
            lines.append(f"xfs_quota -x -c {q(f'project -s -p {folder} {job.rid}')}"
                         f" -c {q(f'limit -p bhard={job.quota} {job.rid}')} {q(cfg.homes_path)} >/dev/null")
            # xfs_quota exits 0 even when it couldn't reach the filesystem's quotas: check.
            lines.append(f"[ \"$(xfs_io -c lsproj {q(folder)})\" = {q(f'projid = {job.rid}')} ]"
                         f" || {{ echo {q(f'no quota project on {folder}')} >&2; exit 1; }}")
        lines.append(f"echo {q('done ' + job.username)}")
    return "\n".join(lines) + "\n"


def _run(cfg: Config, text: str, jobs: list[HomeJob]) -> list[str]:
    if not jobs:
        return []
    proc = subprocess.run([*cfg.homes_exec, "sh", "-s"], input=text, capture_output=True, text=True)
    done = [line[5:] for line in proc.stdout.splitlines() if line.startswith("done ")]
    if proc.returncode != 0:
        raise HomesError(f"ev klasörleri {len(jobs)} klasörün {len(done)} tanesinden sonra durdu: "
                         f"{proc.stderr.strip()[-600:]}")
    return done


def ensure(cfg: Config, jobs: list[HomeJob]) -> list[str]:
    """Create or repair the folders. Idempotent. Returns the usernames done."""
    return _run(cfg, script(cfg, jobs), jobs)


# Folders the PCs' policy points at (deploy/gpo/folders.ini): kept, so a signed-in Windows still finds them.
REDIRECTED = ("Desktop", "Documents")


class Files:
    """What deletes or moves students' files (ADR 0030). None of it follows links or leaves the volume."""

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def _folder(self, job: HomeJob) -> str:
        return f"{self.cfg.homes_path}/{_checked(job).username}"

    def remove(self, jobs: list[HomeJob]) -> list[str]:
        """The whole folder and its quota."""
        q, lines = shlex.quote, ["set -eu"]
        for job in jobs:
            folder = self._folder(job)
            lines.append(f"rm -rf --one-file-system -- {q(folder)}")
            if job.quota:
                lines.append(f"xfs_quota -x -c {q(f'limit -p bhard=0 {job.rid}')} {q(self.cfg.homes_path)} >/dev/null")
            lines.append(f"echo {q('done ' + job.username)}")
        return _run(self.cfg, "\n".join(lines) + "\n", jobs)

    def clear(self, jobs: list[HomeJob]) -> list[str]:
        """What's in the folder. The folder, its rights and its quota stay."""
        q, lines = shlex.quote, ["set -eu"]
        for job in jobs:
            folder = self._folder(job)
            keep = " ".join(f"! -path {q(f'{folder}/{name}')}" for name in REDIRECTED)
            lines.append(f"[ ! -d {q(folder)} ] || find {q(folder)} -xdev -mindepth 1 {keep} -delete")
            lines.append(f"echo {q('done ' + job.username)}")
        return _run(self.cfg, "\n".join(lines) + "\n", jobs)

    def move(self, username: str, job: HomeJob) -> None:
        """`username`'s folder becomes `job.username`'s. Already moved is fine; two folders are not."""
        q = shlex.quote
        old, new = self._folder(HomeJob(username, job.sid, "")), self._folder(job)
        _run(self.cfg, f"set -eu\nif [ -e {q(old)} ]; then\n"
                       f"  [ ! -e {q(new)} ] || {{ echo {q(f'{new} already exists')} >&2; exit 1; }}\n"
                       f"  mv -T -- {q(old)} {q(new)}\nfi\necho {q('done ' + job.username)}\n", [job])
