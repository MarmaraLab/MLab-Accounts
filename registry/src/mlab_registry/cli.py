"""mlab-registry command line (see registry/README.md)."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from mlab_registry import homes, passwords
from mlab_registry.classes import class_order
from mlab_registry.config import Config, ConfigError, load_env_file
from mlab_registry.db import Database
from mlab_registry.names import sort_key
from mlab_registry.plan import Plan, make_plan
from mlab_registry.sources import read_students
from mlab_registry.years import current_school_year


def _print_plan(plan: Plan, db: Database, verbose: bool) -> None:
    kind = "partial import: nobody is disabled" if plan.partial else "full import"
    print(f"School year {plan.year}-{(plan.year + 1) % 100:02d} ({kind})")
    sections = [
        ("create", [f"{db.next_username(plan.year, r.number):<10} {r.full_name}  {r.klass}"
                    for r in plan.create]),
        ("class change", [f"{p.username:<10} {p.full_name}  {p.klass or '-'} -> {r.klass}"
                          for p, r in plan.move]),
        ("unchanged", [f"{p.username:<10} {p.full_name}  {r.klass}" for p, r in plan.keep]),
        ("reactivate", [f"{p.username:<10} {p.full_name}  {r.klass}" for p, r in plan.reactivate]),
        ("disable", [f"{p.username:<10} {p.full_name}  {p.klass or ''}" for p in plan.disable]),
        ("review", [f"{i.row.number:<10} {i.row.full_name}  {i.row.klass}: {i.reason}" for i in plan.review]),
    ]
    for title, lines in sections:
        print(f"  {title:<13} {len(lines)}")
    for title, lines in sections:
        if not lines or (title == "unchanged" and not verbose):
            continue
        print(f"\n{title}:")
        shown = lines if verbose else lines[:15]
        for line in shown:
            print(f"  {line}")
        if len(shown) < len(lines):
            print(f"  ... and {len(lines) - len(shown)} more (-v shows all)")
    if plan.duplicates:
        print(f"\n{plan.duplicates} identical duplicate rows were ignored.")


def _print_outcome(out) -> None:
    for label, items in (("created", out.created), ("class changed", out.moved),
                         ("reactivated", out.reactivated), ("disabled", out.disabled),
                         ("password reset", out.reset)):
        if items:
            print(f"{label}: {len(items)}")
    if out.homes_done:
        print(f"home folders ready: {out.homes_done}")
    if out.reviews:
        print(f"open review items: {out.reviews} (mlab-registry review)")
    if out.slips:
        print(f"\nSlips: {out.slips}\nPrint them, hand them out, then delete the file.")


def _registry(cfg: Config, db: Database):
    from mlab_registry.ad import Directory
    from mlab_registry.apply import Registry

    return Registry(cfg, db, Directory(cfg))


def cmd_import(args, cfg: Config, db: Database) -> int:
    result = read_students(args.file, default_class=args.klass)
    for error in result.errors:
        print(f"error: {error}", file=sys.stderr)
    if result.errors:
        print("Nothing was changed. Fix the file (or pass --class) and run again.", file=sys.stderr)
        return 1
    if not result.rows:
        print("error: no students found in the file", file=sys.stderr)
        return 1
    print(f"Read {len(result.rows)} students from {Path(args.file).name}"
          + (f" ({result.skipped} other lines skipped)" if result.skipped else ""))
    plan = make_plan(result.rows, db.people(args.year), args.year, partial=args.partial)
    _print_plan(plan, db, args.verbose)
    if not args.apply:
        print("\nDry run: nothing was changed. Add --apply to make these changes.")
        return 0
    if plan.changes == 0 and not plan.review:
        print("\nNothing to change.")
    if plan.disable and not args.yes:
        n = len(plan.disable)
        if not sys.stdin.isatty():
            print(f"error: {n} accounts would be disabled; confirm with --yes", file=sys.stderr)
            return 1
        answer = input(f"\n{n} active students are not in the file and will be disabled. "
                       f"Type {n} to continue: ")
        if answer.strip() != str(n):
            print("Cancelled: nothing was changed.")
            return 1
    cfg.require_directory()
    registry = _registry(cfg, db)
    print()
    try:
        _print_outcome(registry.apply(plan))
    finally:
        registry.dir.close()
    return 0


def cmd_reset(args, cfg: Config, db: Database) -> int:
    cfg.require_directory()
    registry = _registry(cfg, db)
    try:
        _print_outcome(registry.reset(args.usernames))
    finally:
        registry.dir.close()
    return 0


def cmd_review(args, cfg: Config, db: Database) -> int:
    if args.id is None:
        items = db.open_reviews()
        if not items:
            print("No open review items.")
        for r in items:
            print(f"#{r.id}  {r.year}  {r.number}  {r.given} {r.surname}  {r.klass}\n      {r.reason}")
        if items:
            print("\nResolve with: mlab-registry review ID --same | --new | --dismiss")
        return 0
    if not args.decision:
        print("error: choose --same, --new or --dismiss", file=sys.stderr)
        return 2
    cfg.require_directory()
    registry = _registry(cfg, db)
    try:
        _print_outcome(registry.resolve(args.id, args.decision))
        print(f"Review #{args.id} resolved: {args.decision}")
    finally:
        registry.dir.close()
    return 0


def cmd_list(args, cfg: Config, db: Database) -> int:
    people = db.people(args.year, status=None if args.all else "active")
    if args.klass:
        from mlab_registry.classes import normalize_class

        people = [p for p in people if p.klass == normalize_class(args.klass)]
    people.sort(key=lambda p: (class_order(p.klass), sort_key(p.surname), sort_key(p.given)))
    for p in people:
        status = "" if p.status == "active" else f"  (left {p.left_on})"
        print(f"{p.username:<10} {p.number:>6}  {p.klass or '-':<6} {p.full_name}{status}")
    print(f"{len(people)} students")
    return 0


HOMES_BATCH = 100  # folders per script run in `homes`, so a long run shows its progress


def cmd_homes(args, cfg: Config, db: Database) -> int:
    """Folders, NT ACLs and quota projects for the registry's accounts, as account creation makes
    them: after a restore (restic doesn't keep XFS project IDs, ADR 0011) or when quotas drift."""
    cfg.require_homes()
    accounts, no_sid = homes.registry_accounts(cfg, db)
    if args.usernames:
        wanted = set(args.usernames)
        unknown = wanted - {a.job.username for a in accounts} - set(no_sid)
        if unknown:
            raise ValueError("not accounts the registry made: " + ", ".join(sorted(unknown)))
        accounts = [a for a in accounts if a.job.username in wanted]
        no_sid = [u for u in no_sid if u in wanted]
    jobs = [a.job for a in accounts]
    homes.script(cfg, jobs)  # checks every value before anything runs
    print(f"Home folders in {cfg.homes_path}, with their NT ACL and quota project:")
    for label, staff, quota, setting in (("students", False, cfg.quota_default, "MLAB_QUOTA_DEFAULT"),
                                         ("staff", True, cfg.quota_staff, "MLAB_QUOTA_STAFF")):
        group = [a for a in accounts if a.staff == staff]
        active = sum(a.active for a in group)
        limit = f"quota {quota} each" if quota else f"no quota ({setting}=none)"
        print(f"  {label:<9} {len(group):>5}  ({active} active, {len(group) - active} disabled), {limit}")
    if no_sid:
        print(f"  skipped   {len(no_sid):>5}  no AD SID in the registry: {', '.join(no_sid)}")
    if args.verbose:
        print()
        for a in accounts:
            print(f"  {a.job.username:<21} {'staff' if a.staff else 'student':<8}"
                  f" {'active' if a.active else 'disabled':<9} {a.job.quota or 'no quota'}")
    if not args.apply:
        print("\nDry run: nothing was changed. Add --apply to set them.")
        return 0
    if not jobs:
        print("\nNothing to do.")
        return 0
    print()
    done = 0
    try:
        for start in range(0, len(jobs), HOMES_BATCH):
            done += len(homes.ensure(cfg, jobs[start:start + HOMES_BATCH]))
            if len(jobs) > HOMES_BATCH:
                print(f"  {done}/{len(jobs)}", flush=True)
    finally:
        print(f"home folders ready: {done} of {len(jobs)}")
    return 0


def cmd_serve(args, cfg: Config, db: Database) -> int:
    """The web service the PC server passes the dashboard's Accounts section to (ADR 0010)."""
    import uvicorn

    from mlab_registry.ad import Directory
    from mlab_registry.server import create_app

    cfg.require_server()
    db.close()  # the service opens its own connection, on its worker thread
    print(f"Registry service on {cfg.listen}, for the PC server only (ADR 0010)")
    # No access log: request lines can carry student names (searches).
    uvicorn.run(create_app(cfg, lambda: Directory(cfg)), host=cfg.listen_host, port=cfg.listen_port,
                access_log=False, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mlab-registry", description="MLab school registry (ADR 0004)")
    p.add_argument("--env-file", default=".env", help="settings file (default: .env if present)")
    sub = p.add_subparsers(dest="command", required=True)

    imp = sub.add_parser("import", help="import a student list (dry run unless --apply)")
    imp.add_argument("file", help=".csv, .xlsx or .xls")
    imp.add_argument("--year", type=int, default=current_school_year(),
                     help="school year by its first calendar year (default: current)")
    imp.add_argument("--class", dest="klass", help="class for files without a class column or title")
    imp.add_argument("--partial", action="store_true",
                     help="the file is not the full list: don't disable anyone")
    imp.add_argument("--apply", action="store_true", help="make the changes")
    imp.add_argument("--yes", action="store_true", help="don't ask before disabling accounts")
    imp.add_argument("-v", "--verbose", action="store_true", help="list every row of the plan")
    imp.set_defaults(func=cmd_import)

    reset = sub.add_parser("reset", help="issue new initial passwords (with slips)")
    reset.add_argument("usernames", nargs="+")
    reset.set_defaults(func=cmd_reset)

    review = sub.add_parser("review", help="list or resolve review items")
    review.add_argument("id", type=int, nargs="?")
    decision = review.add_mutually_exclusive_group()
    for flag, help_text in (("same", "the existing student, under a new name"),
                            ("new", "a different student reusing the number"),
                            ("dismiss", "drop the item without changes")):
        decision.add_argument(f"--{flag}", dest="decision", action="store_const", const=flag,
                              help=help_text)
    review.set_defaults(func=cmd_review)

    lst = sub.add_parser("list", help="list students")
    lst.add_argument("--class", dest="klass")
    lst.add_argument("--year", type=int, default=current_school_year())
    lst.add_argument("--all", action="store_true", help="include former students")
    lst.set_defaults(func=cmd_list)

    hm = sub.add_parser("homes", help="set every account's home folder, NT ACL and quota again, "
                                      "e.g. after a restore (dry run unless --apply)")
    hm.add_argument("usernames", nargs="*", help="only these accounts (default: all, disabled ones too)")
    hm.add_argument("--apply", action="store_true", help="make the changes")
    hm.add_argument("-v", "--verbose", action="store_true", help="list every account")
    hm.set_defaults(func=cmd_homes)

    sub.add_parser("serve", help="run the web service for the dashboard's Accounts section").set_defaults(
        func=cmd_serve)

    sub.add_parser("words", help="show the password word list size and strength").set_defaults(
        func=lambda a, c, d: print(f"{len(passwords.words())} words, "
                                   f"{passwords.entropy_bits():.1f} bits per password") or 0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env_file = Path(args.env_file)
    try:
        if env_file.is_file():
            load_env_file(env_file)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    cfg = Config.from_env()
    db = Database(cfg.db_path)
    db.actor = f"{getpass.getuser()} (komut satırı)"
    try:
        return args.func(args, cfg, db)
    except (ConfigError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # LDAP, home-folder and other runtime failures
        from ldap3.core.exceptions import LDAPException

        from mlab_registry.homes import HomesError

        if isinstance(e, (LDAPException, HomesError)):
            print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
            print("Anything done before the error is recorded; re-running continues safely.",
                  file=sys.stderr)
            return 1
        raise
    finally:
        db.close()
