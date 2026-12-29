"""The registry's web service (ADR 0010): `/api/accounts/...`, for the PC server only.

The PC server signs users in (ADR 0009) and passes their requests on, naming the user and what
they may do: `accounts` (account admins) and `reset` (anyone who may reset a student's password).
A shared token proves a request came from it. The service listens on the loopback address only.

Connected apps may read who there is, and nothing else, with a token of their own (`/api/directory/people`, ADR 0038).

All registry work runs on one thread: one SQLite connection, and one change at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import re
import secrets
import shutil
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from mlab_registry import homes, slips
from mlab_registry.apply import BULK_ACTIONS, FilesAPI, Outcome, Registry
from mlab_registry.classes import class_order, normalize_class
from mlab_registry.config import Config, ConfigError
from mlab_registry.db import Database, HistoryItem, Person, StaffMember
from mlab_registry.homes import HomesError
from mlab_registry.names import ascii_fold, name_key, sort_key, tr_lower
from mlab_registry.plan import Plan, make_plan
from mlab_registry.sources import read_numbers, read_students
from mlab_registry.years import current_school_year

log = logging.getLogger("mlab_registry.server")

ACCOUNTS, RESET, MASTER = "accounts", "reset", "master"
HOMES_BATCH = 50  # home folders repaired per request: the page asks again for the next ones
PREVIEW_LIFETIME = 30 * 60      # seconds an import preview can be applied
MAX_UPLOAD = 10 * 1024 * 1024   # an e-Okul export is far smaller
TEACHER_RESULTS = 20            # ADR 0010: a short search, not the student list
FULL_RESULTS = 5000
FILES_BATCH = 50                # home folders emptied per request, like HOMES_BATCH
LEAVER_DAYS_MOST = 3650
LEAVERS_EVERY = 3600.0          # seconds between looking for leavers to delete (ADR 0030)
# Students per bulk action. A reset sets each password in AD one by one, and the PC server waits
# at most 10 minutes for an answer.
BULK_LIMIT = 1000
_ACCOUNT = re.compile(r"[^@/\\$\s]{1,64}")


@dataclass(frozen=True)
class Caller:
    account: str
    can: frozenset[str]


@dataclass
class Preview:
    plan: Plan
    owner: str
    created: float
    marker: tuple[int, int]


class Worker:
    """Runs registry work on its own thread, with that thread's database connection."""

    def __init__(self, cfg: Config, open_directory: Callable[[], Any],
                 ensure_homes: Callable | None = None, db_path: Path | None = None, files: FilesAPI | None = None):
        self.cfg = cfg
        self.files = files
        self.open_directory = open_directory
        self.ensure_homes = ensure_homes
        self.db_path = db_path or cfg.db_path
        self.changes = 0  # writes here that can change students; with the event log, marks a preview stale
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="registry")
        self._db: Database | None = None

    def db(self) -> Database:
        if self._db is None:
            self._db = Database(self.db_path)
        return self._db

    def marker(self) -> tuple[int, int]:
        return self.changes, self.db().last_student_change()

    async def run(self, caller: Caller, fn: Callable[[Database], Any], *, students: bool = False) -> Any:
        """students: the work may change students (not just a password, or staff)."""
        def job() -> Any:
            db = self.db()
            db.actor = caller.account
            changed = students
            try:
                return fn(db)
            except ApiError:
                changed = False  # refused before anything was touched
                raise
            finally:
                db.actor = None
                if changed:
                    self.changes += 1
        return await asyncio.get_running_loop().run_in_executor(self._pool, job)

    def registry(self, db: Database) -> tuple[Registry, Callable[[], None]]:
        """A registry bound to AD for one operation, and what closes the connection."""
        directory = self.open_directory()
        return (Registry(self.cfg, db, directory, ensure_homes=self.ensure_homes, write_slips=False,
                         files=self.files),
                getattr(directory, "close", lambda: None))

    def close(self) -> None:
        self._pool.shutdown(wait=True)


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _fold(text: str) -> str:
    return ascii_fold(tr_lower(text or ""))


def _student_json(p: Person, full: bool) -> dict[str, Any]:
    out = {"username": p.username, "name": p.full_name, "class": p.klass}
    if full:
        out.update(number=p.number, given=p.given, surname=p.surname, status=p.status, leftOn=p.left_on,
                   createdYear=p.created_year, generalPcs=p.general_pcs, keepFiles=p.keep_files)
    return out


def _staff_json(m: StaffMember) -> dict[str, Any]:
    return {"username": m.username, "given": m.given, "surname": m.surname, "name": m.full_name,
            "role": m.role, "accounts": m.accounts, "status": m.status, "leftOn": m.left_on,
            "createdAt": m.created_at}


def _directory_json(who: Person | StaffMember, kind: str, klass: str | None) -> dict[str, Any]:
    return {"id": who.id, "username": who.username, "given_name": who.given, "surname": who.surname, "kind": kind,
            "class": klass, "active": who.status == "active"}


def _history_json(h: HistoryItem) -> dict[str, Any]:
    return {"at": h.at, "by": h.by, "action": h.action, "username": h.username, "detail": h.detail}


def create_app(cfg: Config, open_directory: Callable[[], Any], *, ensure_homes: Callable | None = None,
               db_path: Path | None = None, now: Callable[[], float] = time.monotonic,
               files: FilesAPI | None = None, leavers_every: float | None = None) -> Starlette:
    """leavers_every: seconds between looking for leavers whose waiting period is over; None: never."""
    worker = Worker(cfg, open_directory, ensure_homes, db_path, files)
    previews: dict[str, Preview] = {}
    token = f"Bearer {cfg.token}".encode()

    def check_token(request: Request) -> None:
        if not cfg.token or not hmac.compare_digest(request.headers.get("authorization", "").encode(), token):
            raise ApiError("not from the PC server", 401)

    def caller_of(request: Request) -> Caller:
        check_token(request)
        account = request.headers.get("x-mlab-user", "")
        if not _ACCOUNT.fullmatch(account):
            raise ApiError("no user named", 400)
        can = frozenset(c for c in request.headers.get("x-mlab-can", "").split(",") if c in (ACCOUNTS, RESET, MASTER))
        if not can:
            raise ApiError("izin yok", 403)
        return Caller(account, can)

    def endpoint(need: str) -> Callable[[Callable[..., Awaitable[Any]]], Callable[[Request], Awaitable[Response]]]:
        """need: ACCOUNTS, RESET (account admins may reset too) or MASTER."""
        def wrap(handler: Callable[..., Awaitable[Any]]) -> Callable[[Request], Awaitable[Response]]:
            async def run(request: Request) -> Response:
                try:
                    caller = caller_of(request)
                    if need not in caller.can and (need == MASTER or ACCOUNTS not in caller.can):
                        raise ApiError("izin yok", 403)
                    result = await handler(request, caller)
                    response = result if isinstance(result, Response) else JSONResponse(result)
                except ApiError as e:
                    response = JSONResponse({"error": str(e)}, status_code=e.status)
                except (ValueError, ConfigError) as e:
                    response = JSONResponse({"error": str(e)}, status_code=400)
                except HomesError as e:
                    log.warning("Home folders: %s", e)
                    response = JSONResponse({"error": f"dosya sunucusu reddetti: {e}"}, status_code=502)
                except Exception as e:
                    from ldap3.core.exceptions import LDAPException

                    if not isinstance(e, LDAPException):
                        raise
                    log.warning("AD: %s: %s", type(e).__name__, e)
                    response = JSONResponse({"error": f"AD reddetti: {type(e).__name__}: {e}"}, status_code=502)
                response.headers["Cache-Control"] = "no-store"  # passwords and minors' names
                return response
            return run
        return wrap

    async def body(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except ValueError:
            raise ApiError("send JSON") from None
        if not isinstance(data, dict):
            raise ApiError("send a JSON object")
        return data

    def outcome_json(out: Outcome) -> dict[str, Any]:
        result: dict[str, Any] = {
            "created": out.created, "moved": out.moved, "reactivated": out.reactivated,
            "disabled": out.disabled, "reset": out.reset, "generalPcs": out.general_pcs, "homesDone": out.homes_done, "reviews": out.reviews,
            "removed": out.removed, "kept": out.kept,
            "renumbered": [{"from": old, "to": new} for old, new in out.renumbered],
            # Shown once in the browser, never stored (ADR 0010).
            "passwords": [{"username": s.username, "name": f"{s.given} {s.surname}", "class": s.klass,
                           "password": s.password} for s in out.issued],
            "slips": slips.render(out.issued, cfg.school_name, cfg.web_url, file=False) if out.issued else None,
        }
        if out.staff:
            result["staff"] = _staff_json(out.staff)
        return result

    async def with_registry(caller: Caller, fn: Callable[[Registry, Database], Any], students: bool = True) -> Any:
        def job(db: Database) -> Any:
            registry, close = worker.registry(db)
            try:
                return fn(registry, db)
            finally:
                close()
        return await worker.run(caller, job, students=students)

    def year_of(request: Request) -> int:
        raw = request.query_params.get("year", "")
        if not raw:
            return current_school_year()
        if not re.fullmatch(r"20[0-9]{2}", raw):
            raise ApiError("year: a school year's first year, such as 2026")
        return int(raw)

    # --- Students -------------------------------------------------------------------------

    @endpoint(RESET)
    async def students(request: Request, caller: Caller) -> dict[str, Any]:
        full = ACCOUNTS in caller.can
        q = _fold(request.query_params.get("q", "").strip())
        year = year_of(request)
        if not full and len(q) < 2:
            raise ApiError("en az iki karakter yazın")
        status = request.query_params.get("status", "active") if full else "active"
        if status not in ("active", "left", "all"):
            raise ApiError("status: active, left or all")
        klass = request.query_params.get("class", "")
        klass = normalize_class(klass) if klass and full else ""
        limit = FULL_RESULTS if full else TEACHER_RESULTS

        def find(db: Database) -> list[Person]:
            people = db.people(year, status=None if status == "all" else status)
            found = [p for p in people
                     if (not klass or p.klass == klass)
                     and (not q or q in _fold(p.username) or q in p.number or q in _fold(p.full_name))]
            found.sort(key=lambda p: (class_order(p.klass), sort_key(p.surname), sort_key(p.given)))
            return found

        found = await worker.run(caller, find)
        return {"year": year, "students": [_student_json(p, full) for p in found[:limit]],
                "more": len(found) > limit}

    @endpoint(ACCOUNTS)
    async def student(request: Request, caller: Caller) -> dict[str, Any]:
        username, year = request.path_params["username"], year_of(request)

        def read(db: Database) -> dict[str, Any] | None:
            person = db.person(username=username, year=year)
            if person is None:
                return None
            return {**_student_json(person, True), "year": year,
                    "classes": [{"year": y, "class": k} for y, k in db.enrollments(person.id)],
                    "history": [_history_json(h) for h in db.history(100, person.id)]}

        result = await worker.run(caller, read)
        if result is None:
            raise ApiError("böyle bir öğrenci yok", 404)
        return result

    @endpoint(ACCOUNTS)
    async def edit_student(request: Request, caller: Caller) -> dict[str, Any]:
        username, year, data = request.path_params["username"], year_of(request), await body(request)
        klass = data.get("class")
        if klass is not None and not isinstance(klass, str):
            raise ApiError("sınıf adı girin, ör. 9-A")

        def edit(registry: Registry, db: Database) -> dict[str, Any]:
            out = Outcome()
            if "active" in data:
                out = registry.set_active(username, bool(data["active"]), year, klass)
            if "given" in data or "surname" in data:
                person = registry._student(username)
                registry.rename(username, str(data.get("given", person.given)), str(data.get("surname", person.surname)))
            if klass and "active" not in data:
                registry.move(username, klass, year)
            if isinstance(data.get("generalPcs"), bool):
                registry.set_general_pcs(username, data["generalPcs"], out)
            if isinstance(data.get("keepFiles"), bool):
                registry.set_keep_files(username, data["keepFiles"], out)
            if "number" in data:  # last: the username changes with it
                registry.renumber(username, str(data["number"]), out)
            return outcome_json(out)

        return await with_registry(caller, edit)

    @endpoint(ACCOUNTS)
    async def remove_student(request: Request, caller: Caller) -> dict[str, Any]:
        username = request.path_params["username"]
        out = await with_registry(caller, lambda registry, db: registry.remove(username))
        log.info("Deleted %s by %s", username, caller.account)
        return outcome_json(out)

    @endpoint(RESET)
    async def reset_student(request: Request, caller: Caller) -> dict[str, Any]:
        username = request.path_params["username"]
        out = await with_registry(caller, lambda registry, db: registry.reset([username]), students=False)
        log.info("Password reset: %s by %s", username, caller.account)
        return outcome_json(out)

    @endpoint(ACCOUNTS)
    async def bulk_students(request: Request, caller: Caller) -> dict[str, Any]:
        data, year = await body(request), year_of(request)
        action, usernames, klass = data.get("action"), data.get("usernames"), data.get("class")
        if action not in BULK_ACTIONS:
            raise ApiError("işlem: " + ", ".join(BULK_ACTIONS))
        if not isinstance(usernames, list) or not 0 < len(usernames) <= BULK_LIMIT \
                or not all(isinstance(u, str) and 0 < len(u) <= 64 for u in usernames):
            raise ApiError(f"1-{BULK_LIMIT} öğrenci seçin")
        if klass is not None and not isinstance(klass, str):
            raise ApiError("sınıf adı girin, ör. 9-A")
        if action == "remove" and data.get("confirm") != len(set(usernames)):
            raise ApiError(f"{len(set(usernames))} hesap silinecek: bu sayıyı yazarak onaylayın")
        out, failed = await with_registry(caller, lambda registry, db: registry.bulk(action, usernames, year, klass),
                                          students=action not in ("reset", "allow-general", "deny-general"))
        log.info("Bulk %s: %d students by %s, %d failed", action, len(usernames), caller.account, len(failed))
        return {**outcome_json(out), "failed": [{"username": u, "error": e} for u, e in failed]}

    @endpoint(ACCOUNTS)
    async def classes(request: Request, caller: Caller) -> dict[str, Any]:
        year = year_of(request)
        members = await worker.run(caller, lambda db: db.class_members(year))
        return {"year": year, "classes": [{"name": k, "students": len(members[k])}
                                          for k in sorted(members, key=class_order)]}

    # --- Import ---------------------------------------------------------------------------

    async def uploaded(request: Request) -> bytes:
        if Path(request.query_params.get("name", "")).suffix.lower() not in (".xlsx", ".xls", ".csv"):
            raise ApiError(".xlsx, .xls veya .csv dosyası gönderin")
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_UPLOAD:
                raise ApiError("dosya 10 MB'tan büyük", 413)
        if not data:
            raise ApiError("dosya boş")
        return bytes(data)

    @endpoint(ACCOUNTS)
    async def preview_import(request: Request, caller: Caller) -> dict[str, Any] | Response:
        name = request.query_params.get("name", "")
        year = year_of(request)
        partial = request.query_params.get("partial") in ("1", "true")
        default_class = request.query_params.get("class") or None
        data = await uploaded(request)

        def read(db: Database) -> dict[str, Any]:
            with as_file(name, data) as path:
                result = read_students(path, default_class=default_class)
            if result.errors or not result.rows:
                return {"errors": result.errors or ["dosyada öğrenci bulunamadı"]}
            plan = make_plan(result.rows, db.people(year), year, partial=partial)
            for pid in [k for k, p in previews.items() if now() - p.created > PREVIEW_LIFETIME]:
                previews.pop(pid, None)
            pid = secrets.token_urlsafe(16)
            previews[pid] = Preview(plan, caller.account, now(), worker.marker())
            return {"id": pid, "read": len(result.rows), "skipped": result.skipped, **_plan_json(plan)}

        result = await worker.run(caller, read)
        if "errors" in result:
            return JSONResponse({"error": "dosya okunamadı", "errors": result["errors"]},
                                status_code=422, headers={"Cache-Control": "no-store"})
        return result

    @endpoint(ACCOUNTS)
    async def apply_import(request: Request, caller: Caller) -> dict[str, Any]:
        data = await body(request)

        def apply(registry: Registry, db: Database) -> dict[str, Any]:
            preview = previews.get(request.path_params["id"])
            if preview is None or now() - preview.created > PREVIEW_LIFETIME or preview.owner != caller.account:
                raise ApiError("önizlemenin süresi doldu: dosyayı yeniden yükleyin", 404)
            if preview.marker != worker.marker():
                raise ApiError("önizlemeden sonra hesaplar değişti: dosyayı yeniden yükleyin", 409)
            if preview.plan.confirm and data.get("confirm") != preview.plan.confirm:
                raise ApiError(f"{preview.plan.confirm} hesap kapanacak veya silinecek: bu sayıyı yazarak onaylayın")
            previews.pop(request.path_params["id"], None)
            return outcome_json(registry.apply(preview.plan, remove=data.get("remove") is True))

        return await with_registry(caller, apply)

    # --- Leavers and files (ADR 0030) -----------------------------------------------------

    @endpoint(ACCOUNTS)
    async def term(request: Request, caller: Caller) -> dict[str, Any]:
        def read(db: Database) -> dict[str, Any]:
            people = db.people(current_school_year())
            return {"leaverDays": db.leaver_days(),
                    "leavers": [p.left_on for p in people if p.status == "left" and not p.keep_files],
                    "kept": [_student_json(p, True) for p in people if p.keep_files],
                    "clear": [p.username for p in people if not p.keep_files and p.ad_sid], "batch": FILES_BATCH}
        return await worker.run(caller, read)

    @endpoint(ACCOUNTS)
    async def set_leaver_days(request: Request, caller: Caller) -> dict[str, Any]:
        days = (await body(request)).get("leaverDays", 0)
        if days is not None and (type(days) is not int or not 1 <= days <= LEAVER_DAYS_MOST):
            raise ApiError(f"1-{LEAVER_DAYS_MOST} gün girin")
        await worker.run(caller, lambda db: db.set_leaver_days(days))
        return {"leaverDays": days}

    @endpoint(ACCOUNTS)
    async def read_kept(request: Request, caller: Caller) -> dict[str, Any] | Response:
        """Whose files a spreadsheet says to keep. Changes nothing."""
        data = await uploaded(request)

        def read(db: Database) -> dict[str, Any]:
            with as_file(request.query_params["name"], data) as path:
                numbers, errors = read_numbers(path)
            if errors or not numbers:
                return {"errors": errors or ["dosyada numara bulunamadı"]}
            people = {}
            for p in db.people(current_school_year()):  # an active student before a former one
                if p.number not in people or p.status == "active":
                    people[p.number] = p
            found, unknown, other = [], [], []
            for number, name in numbers.items():
                if (p := people.get(number)) is None:
                    unknown.append({"number": number, "name": name})
                elif name and name_key(name, "") != name_key(p.given, p.surname):
                    other.append({"number": number, "name": name, "account": p.full_name})
                else:
                    found.append(_student_json(p, True))
            return {"found": found, "unknown": unknown, "other": other}

        result = await worker.run(caller, read)
        if "errors" in result:
            return JSONResponse({"error": "dosya okunamadı", "errors": result["errors"]}, status_code=422)
        return result

    @endpoint(ACCOUNTS)
    async def set_kept(request: Request, caller: Caller) -> dict[str, Any]:
        """Marks the named students; with `only`, takes the mark off everyone else."""
        data = await body(request)
        usernames = named(data, FULL_RESULTS)

        def mark(registry: Registry, db: Database) -> dict[str, Any]:
            out, wanted = Outcome(), set(usernames)
            for username in usernames:
                registry.set_keep_files(username, True, out)
            if data.get("only") is True:
                for p in db.people():
                    if p.keep_files and p.username not in wanted:
                        registry.set_keep_files(p.username, False, out)
            return outcome_json(out)

        return await with_registry(caller, mark)

    @endpoint(ACCOUNTS)
    async def clear_files(request: Request, caller: Caller) -> dict[str, Any]:
        usernames = named(await body(request), FILES_BATCH)
        done = await with_registry(caller, lambda registry, db: registry.clear_files(usernames), students=False)
        log.info("Emptied %d home folders by %s", done, caller.account)
        return {"done": done}

    def named(data: dict[str, Any], most: int) -> list[str]:
        usernames = data.get("usernames")
        if not isinstance(usernames, list) or len(usernames) > most \
                or not all(isinstance(u, str) and 0 < len(u) <= 64 for u in usernames):
            raise ApiError(f"en çok {most} öğrenci")
        return usernames

    # For the PC server itself, not a user: its proxy only reaches /api/accounts/ (ADR 0030).

    async def account_changes(request: Request) -> Response:
        system = Caller("mlab-pcs", frozenset())
        try:
            check_token(request)
            if request.method == "POST":
                ids = (await body(request)).get("done")
                if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                    raise ApiError("done: a list of ids")
                await worker.run(system, lambda db: db.account_changes_done(ids))
                return JSONResponse({"ok": True})
            changes = await worker.run(system, lambda db: db.account_changes())
        except ApiError as e:
            return JSONResponse({"error": str(e)}, status_code=e.status)
        return JSONResponse({"changes": [{"id": c.id, "at": c.at, "username": c.username, "newUsername": c.new_username}
                                         for c in changes]})

    # For connected apps on this server (ADR 0038): read only, and the PC server's token doesn't open it.

    async def people(request: Request) -> Response:
        given = request.headers.get("authorization", "").encode()
        if not cfg.directory_token:
            return JSONResponse({"error": "off (MLAB_DIRECTORY_TOKEN)"}, status_code=404)
        if not hmac.compare_digest(given, f"Bearer {cfg.directory_token}".encode()):
            return JSONResponse({"error": "wrong token"}, status_code=401)
        out = await worker.run(Caller("mlab-directory", frozenset()), lambda db: [
            *(_directory_json(p, "student", p.klass) for p in db.people(current_school_year())),
            *(_directory_json(m, m.role, None) for m in db.staff())])
        return JSONResponse({"people": out}, headers={"Cache-Control": "no-store"})

    async def delete_leavers() -> None:
        while True:
            try:
                due = await worker.run(Caller("bekleme süresi", frozenset()),
                                       lambda db: bool(db.leavers_due(date.today())))
                if due:
                    done = await with_registry(Caller("bekleme süresi", frozenset()), lambda registry, db: registry.remove_due())
                    log.info("Deleted %d leavers whose waiting period is over", len(done))
            except Exception as e:  # AD or the disk away for a while: the next round tries again
                log.warning("Deleting leavers: %s: %s", type(e).__name__, e)
            await asyncio.sleep(leavers_every)

    # --- Decisions ------------------------------------------------------------------------

    @endpoint(ACCOUNTS)
    async def reviews(request: Request, caller: Caller) -> dict[str, Any]:
        def read(db: Database) -> list[dict[str, Any]]:
            out = []
            for r in db.open_reviews():
                existing = db.person(id=r.person_id) if r.person_id else None
                out.append({"id": r.id, "year": r.year, "number": r.number, "name": f"{r.given} {r.surname}",
                            "class": r.klass, "reason": r.reason, "kind": r.kind,
                            "existing": {"username": existing.username, "name": existing.full_name,
                                         "status": existing.status} if existing else None})
            return out
        return {"reviews": await worker.run(caller, read)}

    @endpoint(ACCOUNTS)
    async def decide(request: Request, caller: Caller) -> dict[str, Any]:
        review_id = int(request.path_params["id"])
        decision = (await body(request)).get("decision")
        if decision not in ("same", "new", "dismiss"):
            raise ApiError("decision: same, new or dismiss")
        return await with_registry(caller, lambda registry, db: outcome_json(registry.resolve(review_id, decision)))

    # --- Staff ----------------------------------------------------------------------------

    @endpoint(ACCOUNTS)
    async def staff(request: Request, caller: Caller) -> dict[str, Any]:
        return {"staff": [_staff_json(m) for m in await worker.run(caller, lambda db: db.staff())]}

    @endpoint(ACCOUNTS)
    async def add_staff(request: Request, caller: Caller) -> dict[str, Any]:
        data = await body(request)
        given, surname, role = (str(data.get(k, "")) for k in ("given", "surname", "role"))
        accounts = bool(data.get("accounts", False))
        out = await with_registry(caller, lambda registry, db: registry.add_staff(given, surname, role, accounts),
                                  students=False)
        return outcome_json(out)

    @endpoint(ACCOUNTS)
    async def edit_staff(request: Request, caller: Caller) -> dict[str, Any]:
        username, data = request.path_params["username"], await body(request)
        if username == caller.account and (data.get("active") is False or data.get("accounts") is False):
            raise ApiError("kendi hesabınızı veya hesap yöneticiliğinizi kaldıramazsınız")
        changes = {k: data[k] for k in ("role", "accounts", "active", "given", "surname") if k in data}

        def edit(registry: Registry, db: Database) -> dict[str, Any]:
            registry.update_staff(username, **changes)
            return {"staff": _staff_json(db.staff_member(username))}

        return await with_registry(caller, edit, students=False)

    @endpoint(ACCOUNTS)
    async def reset_staff(request: Request, caller: Caller) -> dict[str, Any]:
        username = request.path_params["username"]
        return outcome_json(await with_registry(caller, lambda registry, db: registry.reset_staff(username),
                                                students=False))

    # --- History --------------------------------------------------------------------------

    @endpoint(ACCOUNTS)
    async def history(request: Request, caller: Caller) -> dict[str, Any]:
        raw = request.query_params.get("limit", "200")
        limit = min(int(raw), 2000) if raw.isdigit() and int(raw) > 0 else 200
        return {"history": [_history_json(h) for h in await worker.run(caller, lambda db: db.history(limit))]}

    # Home folders again (`mlab-registry homes`), for those who are both kinds of admin (ADR 0026).

    @endpoint(MASTER)
    async def list_homes(request: Request, caller: Caller) -> dict[str, Any]:
        cfg.require_homes()
        accounts, no_sid = await worker.run(caller, lambda db: homes.registry_accounts(cfg, db))
        return {"students": [a.job.username for a in accounts if not a.staff],
                "staff": [a.job.username for a in accounts if a.staff], "skipped": no_sid, "batch": HOMES_BATCH}

    @endpoint(MASTER)
    async def repair_homes(request: Request, caller: Caller) -> dict[str, Any]:
        cfg.require_homes()
        usernames = (await body(request)).get("usernames")
        if not isinstance(usernames, list) or not usernames or not all(isinstance(u, str) for u in usernames):
            raise ApiError("kullanıcı adı girin")
        if len(usernames) > HOMES_BATCH:
            raise ApiError(f"bir seferde en çok {HOMES_BATCH} klasör")

        def repair(db: Database) -> dict[str, Any]:
            jobs = {a.job.username: a.job for a in homes.registry_accounts(cfg, db)[0]}
            if unknown := [u for u in usernames if u not in jobs]:
                raise ApiError(f"böyle bir hesap yok: {', '.join(unknown)}", 404)
            done = (worker.ensure_homes or (lambda j: homes.ensure(cfg, j)))([jobs[u] for u in usernames])
            db.log("homes", detail=done[0] if len(done) == 1 else str(len(done)))
            return {"done": len(done)}
        return await worker.run(caller, repair)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        task = asyncio.create_task(delete_leavers()) if leavers_every else None
        try:
            yield
        finally:
            if task:
                task.cancel()
            worker.close()

    base = "/api/accounts"
    app = Starlette(lifespan=lifespan, routes=[
        Route(f"{base}/students", students),
        Route(f"{base}/students/bulk", bulk_students, methods=["POST"]),
        Route(f"{base}/students/{{username}}", student),
        Route(f"{base}/students/{{username}}", edit_student, methods=["PATCH"]),
        Route(f"{base}/students/{{username}}", remove_student, methods=["DELETE"]),
        Route(f"{base}/term", term),
        Route(f"{base}/term", set_leaver_days, methods=["PATCH"]),
        Route(f"{base}/term/kept/read", read_kept, methods=["POST"]),
        Route(f"{base}/term/kept", set_kept, methods=["POST"]),
        Route(f"{base}/term/clear", clear_files, methods=["POST"]),
        Route("/api/system/account-changes", account_changes, methods=["GET", "POST"]),
        Route("/api/directory/people", people, methods=["GET"]),
        Route(f"{base}/students/{{username}}/reset", reset_student, methods=["POST"]),
        Route(f"{base}/classes", classes),
        Route(f"{base}/import/preview", preview_import, methods=["POST"]),
        Route(f"{base}/import/{{id}}/apply", apply_import, methods=["POST"]),
        Route(f"{base}/reviews", reviews),
        Route(f"{base}/reviews/{{id:int}}", decide, methods=["POST"]),
        Route(f"{base}/staff", staff),
        Route(f"{base}/staff", add_staff, methods=["POST"]),
        Route(f"{base}/staff/{{username}}", edit_staff, methods=["PATCH"]),
        Route(f"{base}/staff/{{username}}/reset", reset_staff, methods=["POST"]),
        Route(f"{base}/history", history),
        Route(f"{base}/homes", list_homes),
        Route(f"{base}/homes", repair_homes, methods=["POST"]),
    ])
    app.state.worker = worker
    return app


@contextlib.contextmanager
def as_file(name: str, data: bytes) -> Iterator[Path]:
    """In a private folder, deleted at once: the file holds minors' names."""
    folder = Path(tempfile.mkdtemp(prefix="mlab-import-"))
    try:
        # Its own name, cleaned, so errors name the file the user sent.
        path = folder / (re.sub(r"[^\w.-]", "_", Path(name).stem)[:80] + Path(name).suffix.lower())
        path.write_bytes(data)
        yield path
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _plan_json(plan: Plan) -> dict[str, Any]:
    return {
        "year": plan.year, "partial": plan.partial, "duplicates": plan.duplicates, "unchanged": len(plan.keep),
        "create": [{"username": r.number, "number": r.number, "name": r.full_name, "class": r.klass}
                   for r in plan.create],
        "move": [{"username": p.username, "name": p.full_name, "from": p.klass, "to": r.klass} for p, r in plan.move],
        "reactivate": [{"username": p.username, "name": p.full_name, "class": r.klass} for p, r in plan.reactivate],
        "disable": [{"username": p.username, "name": p.full_name, "class": p.klass} for p in plan.disable],
        "replace": [{"username": p.username, "name": p.full_name, "leftOn": p.left_on, "new": r.full_name}
                    for p, r in plan.replace],
        "review": [{"number": i.row.number, "name": i.row.full_name, "class": i.row.klass, "reason": i.reason}
                   for i in plan.review],
    }
