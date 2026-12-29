"""mlab-pcs: run the lab PC server and manage rooms, codes and PCs (ADR 0006)."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mlab_pcs import agentconfig, catalog, codes, remote, veyonkeys, winget, winupdates
from mlab_pcs.config import (ACTIVITY_KINDS, ROLE_NAMES, UPDATE_MODES, ConfigError, Settings, activity_kinds, activity_text,
                             load_env_file, valid_room)
from mlab_pcs.db import Database, Pc, utc_now
from mlab_pcs.wallpapers import Gallery

_PC_NAME = re.compile(r"^[A-Za-z0-9-]{1,15}$")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mlab-pcs", description="MLab lab PC management server (ADR 0006)")
    p.add_argument("--env", type=Path, default=Path(".env"), help="settings file (default: .env)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("serve", help="run the HTTPS server agents check in with")

    rooms = sub.add_parser("rooms", help="list, add, rotate or remove rooms, or replace a room's Veyon key")
    rooms.add_argument("action", nargs="?", choices=["list", "add", "rotate", "veyon-key", "remove"], default="list")
    rooms.add_argument("name", nargs="?")

    assign = sub.add_parser("assign", help="put PCs in a room (room 'none' takes them out)")
    assign.add_argument("room")
    assign.add_argument("pcs", nargs="+", metavar="pc")

    role = sub.add_parser("role", help="mark PCs as lab PCs (the default), general PCs (ADR 0029) or teacher PCs")
    role.add_argument("role", choices=["lab", "general", "teacher"])
    role.add_argument("pcs", nargs="+", metavar="pc")

    forget = sub.add_parser("forget", help="remove PCs that left the school, so the room list drops them")
    forget.add_argument("pcs", nargs="+", metavar="pc")

    factor = sub.add_parser("second-factor", help="whose password sign-ins need a second factor (ADR 0026)")
    factor.add_argument("action", nargs="?", choices=["list", "found", "off"], default="list",
                        help="found: Authelia has one for them (bootstrap.sh)")
    factor.add_argument("accounts", nargs="*", metavar="account")

    sub.add_parser("pcs", help="list PCs and what they last reported")

    sub.add_parser("veyon-rooms", help="print the room list teacher PCs get, as a `veyon-cli config import` file")

    events = sub.add_parser("events", help="show recent agent events")
    events.add_argument("--pc")
    events.add_argument("--limit", type=int, default=50)

    code = sub.add_parser("code", help="show a room's current offline code")
    code.add_argument("room")

    enroll = sub.add_parser("enroll", help="show the QR code a teacher scans to get a room's codes")
    enroll.add_argument("room")

    maintenance = sub.add_parser("maintenance", help="pause a PC's Wi-Fi watchdog for admin work")
    maintenance.add_argument("pc")
    maintenance.add_argument("--minutes", type=int, default=60)
    maintenance.add_argument("--end", action="store_true", help="end maintenance now")

    wipe = sub.add_parser("wipe", help="wipe student profiles on a PC at its next check-in")
    wipe.add_argument("pc")

    run = sub.add_parser("run", help="run a PowerShell command on a PC as SYSTEM, and wait for what it says (ADR 0032)")
    run.add_argument("pc")
    run.add_argument("script", help="the command, or - to read it from the input")
    run.add_argument("--seconds", type=int, default=60, help="stop it after this (default: 60)")

    ssh = sub.add_parser("ssh", help="open SSH to a PC for a while, for the public key given on the input, or close it (ADR 0032)")
    ssh.add_argument("action", choices=["open", "close"])
    ssh.add_argument("pc")
    ssh.add_argument("--minutes", type=int, default=60)

    config = sub.add_parser("config", help="print the config a PC gets, secrets hidden")
    config.add_argument("pc")

    apps = sub.add_parser(
        "apps", help="the apps every lab PC installs (ADR 0007)",
        description="list: the catalog and how many PCs have each app. installed PC: what a PC has, "
                    "matched to winget. search TEXT: look in winget's catalog. add ID, or add NAME --from PC: "
                    "download the installer and have every lab PC install it. remove ID: stop installing it. "
                    "refresh: fetch winget's index again.")
    apps.add_argument("action", nargs="?", choices=["list", "installed", "search", "add", "remove", "refresh"],
                      default="list")
    apps.add_argument("target", nargs="?", help="a PC (installed), search text, winget ID, or app name (with --from)")
    apps.add_argument("--from", dest="from_pc", metavar="PC", help="add: pick the app from what this PC has installed")
    apps.add_argument("--version", help="add: a version other than the latest")

    activity = sub.add_parser(
        "activity", help="the activity log (ADR 0008): sign-ins, apps opened, sites visited",
        description="Shows the activity log, newest last, in the server's local time. Each look is itself "
                    "logged, with who looked and for what: see --lookups. Recorded only for the parts "
                    "switched on (from the dashboard, or --set), and only on lab PCs.")
    activity.add_argument("--user", help="a student's username, or DOMAIN\\name")
    activity.add_argument("--pc")
    activity.add_argument("--since", help="how far back: 90m, 2h, 3d, or a date or time (2026-12-15, 2026-12-15T10:00)")
    activity.add_argument("--until", help="up to: the same forms as --since")
    activity.add_argument("--kind", action="append", choices=list(ACTIVITY_KINDS),
                          help="only this part (repeatable): sessions, apps or web")
    activity.add_argument("--limit", type=int, default=500)
    activity.add_argument("--lookups", action="store_true", help="show who looked at the log, and for what")
    activity.add_argument("--set", metavar="PARTS",
                          help="switch the log: the parts to record (sessions,apps,web), or off. Recorded as a change")

    agent = sub.add_parser("agent", help="the agent PCs update themselves to (ADR 0017): test PCs first, then all")
    step = agent.add_subparsers(dest="step")
    test = step.add_parser("test", help="the PCs that get a new agent first (none: --none)")
    test.add_argument("pcs", nargs="*", metavar="PC")
    test.add_argument("--none", action="store_true", help="no test PCs")
    step.add_parser("release", help="let every PC have the server's agent")
    step.add_parser("hold", help="stop handing it to PCs that aren't test PCs")

    updates = sub.add_parser("updates", help="Windows updates (ADR 0018): the list, the setting, release or hold one")
    step = updates.add_subparsers(dest="step")
    step.add_parser("mode", help="auto: three weeks after an update appears; approve: only when released"
                    ).add_argument("mode", choices=winupdates.MODES)
    for name, text in (("release", "let every PC have it"), ("hold", "no PC gets it"), ("undecide", "back to the setting")):
        step.add_parser(name, help=text).add_argument("kb", metavar="KB")

    changes = sub.add_parser("changes", help="what was changed, by whom, from the dashboard or the command line")
    changes.add_argument("--limit", type=int, default=100)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.env.is_file():
            load_env_file(args.env)
        settings = Settings.from_env()
        settings.require_valid()
        db = Database(settings.db_path)
        return COMMANDS[args.command](args, settings, db)
    except ConfigError as e:
        print(f"mlab-pcs: {e}", file=sys.stderr)
        return 2
    except UserError as e:
        print(f"mlab-pcs: {e}", file=sys.stderr)
        return 1


class UserError(Exception):
    pass


def cmd_serve(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    import uvicorn

    from mlab_pcs.app import create_app
    from mlab_pcs.auth import KerberosAuthenticator
    from mlab_pcs.staff import LdapDirectory

    settings.require_server()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    directory = LdapDirectory(settings) if settings.dashboard_on else None
    app = create_app(settings, db, KerberosAuthenticator(settings.keytab), directory=directory)
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config["filters"] = {"no_query": {"()": NoQuery}}
    log_config["handlers"]["access"]["filters"] = ["no_query"]
    uvicorn.run(app, host=settings.listen_host, port=settings.listen_port, ssl_certfile=settings.tls_cert,
                ssl_keyfile=settings.tls_key, server_header=False, proxy_headers=False, log_level="info",
                log_config=log_config)
    return 0


class NoQuery(logging.Filter):
    """Access log lines without their query strings: account searches carry student names (ADR 0010)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, status = record.args
            record.args = (client, method, str(path).split("?", 1)[0], version, status)
        return True


def cmd_rooms(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    if args.action == "list":
        rows = [[room.name, str(count), room.created_at[:10], (room.rotated_at or "")[:10]] for room, count in db.rooms()]
        _table(["ROOM", "PCS", "CREATED", "ROTATED"], rows) if rows else print("No rooms yet: mlab-pcs rooms add NAME")
        return 0
    name = _room_arg(args.name)
    if args.action == "add":
        if db.room(name):
            raise UserError(f"room {name} already exists")
        if not db.add_room(name, codes.new_secret(), utc_now(), veyonkeys.new_private_key()):
            raise UserError(f"room {name} already exists")
        _changed(db, "room added", name)
        print(f"Room {name} created. Put PCs in it with `mlab-pcs assign {name} PC...` and give its")
        print(f"teachers the codes with `mlab-pcs enroll {name}`.")
    elif args.action == "rotate":
        if not db.rotate_room(name, codes.new_secret(), utc_now()):
            raise UserError(f"no room {name}")
        _changed(db, "room's offline secret replaced", name)
        print(f"Room {name} has a new secret. PCs pick it up at their next check-in; teachers must scan")
        print(f"the new QR code (`mlab-pcs enroll {name}`). Until a PC checks in it keeps the old one.")
    elif args.action == "veyon-key":
        if not db.room(name):
            raise UserError(f"no room {name}")
        db.set_room_veyon_key(name, veyonkeys.new_private_key())
        _changed(db, "room's Veyon key replaced", name)
        print(f"Room {name} has a new Veyon key pair. Its PCs trust only the new one from their next check-in,")
        print("and its teacher PC gets the new private key then.")
    elif args.action == "remove":
        if not db.remove_room(name):
            raise UserError(f"no room {name}")
        _changed(db, "room removed", name)
        print(f"Room {name} removed. Its PCs are in no room now, so their offline unlock turns off.")
    return 0


def cmd_assign(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    room = None if args.room == "none" else _room_arg(args.room)
    if room and not db.room(room):
        raise UserError(f"no room {room} (create it with `mlab-pcs rooms add {room}`)")
    pcs = [_pc_arg(name) for name in args.pcs]
    for pc in pcs:
        db.assign(pc, room)
    _changed(db, "PCs moved", f"{', '.join(pcs)} → {room or 'derslik yok'}")
    print(f"{len(args.pcs)} PC(s) {'taken out of their room' if room is None else 'put in ' + room}.")
    return 0


def cmd_role(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pcs = [_pc_arg(name) for name in args.pcs]
    if args.role == agentconfig.GENERAL:
        old = [name for name in pcs if (pc := db.pc(name)) and agentconfig.too_old_for_general(pc.agent_version)]
        if old:
            print(f"Update the agent first (0.14.0 or newer): {', '.join(old)}", file=sys.stderr)
            return 1
    for pc in pcs:
        db.set_role(pc, args.role)
    _changed(db, "PC role set", f"{', '.join(pcs)}: {ROLE_NAMES.get(args.role, args.role)}")
    if args.role == agentconfig.TEACHER:
        print(f"{len(args.pcs)} PC(s) are now teacher PCs. At their next check-in they get Veyon Master's settings "
              "and the room list, and no offline account, profile wipe, shared-folder cleanup or Wi-Fi lock.")
    elif args.role == agentconfig.GENERAL:
        print(f"{len(args.pcs)} PC(s) are now general PCs. From their next check-in only staff and authorized students "
              "can sign in, and profiles are kept.")
    else:
        print(f"{len(args.pcs)} PC(s) are now lab PCs: students' profiles on them are deleted.")
    return 0


def cmd_forget(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    # One that checks in again comes back as a lab PC, which would delete its students' profiles.
    if general := [name for name in args.pcs if (pc := db.pc(_pc_arg(name))) and pc.role == agentconfig.GENERAL]:
        print(f"General PC(s): {', '.join(general)}. Make them lab PCs first (role lab); that deletes the profiles on them.",
              file=sys.stderr)
        return 1
    unknown = [name for name in args.pcs if not db.forget(_pc_arg(name))]
    if forgotten := [_pc_arg(name) for name in args.pcs if name not in unknown]:
        _changed(db, "PCs forgotten", ", ".join(forgotten))
    if unknown:
        print(f"Unknown PC(s): {', '.join(unknown)}", file=sys.stderr)
    print(f"Forgot {len(args.pcs) - len(unknown)} PC(s). One that checks in again comes back, in no room.")
    return 1 if unknown else 0


def cmd_second_factor(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    """Only this server's half: Authelia has the secret. `mlab second-factor off` does both."""
    if args.action == "list":
        print("\n".join(db.second_factors()) or "Nobody has a second factor.")
        return 0
    for account in args.accounts:
        if args.action == "found":
            if db.found_second_factor(account):
                print(f"{account}: asked for a code from now on")
        else:
            was = db.second_factor(account)
            was = bool(db.remove_passkeys(account)) or was
            db.set_second_factor(account, False)
            if was:
                _changed(db, "second factor taken off", account)
            print(f"{account}: off")
    return 0


def cmd_veyon_rooms(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    rooms = agentconfig.veyon_rooms(settings, db.pcs(), [r.name for r, _ in db.rooms()], utc_now())
    print(json.dumps({"BuiltinDirectory": {"NetworkObjects": rooms}}, indent=2, ensure_ascii=False))
    return 0


def cmd_pcs(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    now = utc_now()
    rows = [[pc.name, pc.room or "-", pc.role, _ago(pc.last_seen, now), _state(pc, settings, now), _users(pc), _wifi(pc),
             "yes" if (pc.status or {}).get("offlineMode") else "no", pc.agent_version or "-"] for pc in db.pcs()]
    if not rows:
        print("No PCs yet. They appear here at their first check-in, or when assigned to a room.")
        return 0
    _table(["PC", "ROOM", "ROLE", "LAST SEEN", "STATE", "SIGNED IN", "WI-FI", "OFFLINE", "AGENT"], rows)
    return 0


def cmd_events(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _pc_arg(args.pc) if args.pc else None
    for e in reversed(db.events(pc, args.limit)):
        details = " ".join(f"{k}={v}" for k, v in e.data.items() if v is not None)
        print(f"{e.at[:19].replace('T', ' ')}  {e.pc:<15}  {e.kind:<22} {details}")
    return 0


def cmd_code(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    room = _existing_room(db, args.room)
    o = settings.offline
    code, left = codes.current(room.secret, o.step, o.digits, o.prefix)
    print(f"{code}   (room {room.name}, valid for {left // 60} min {left % 60} s)")
    return 0


def cmd_enroll(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    import segno

    room = _existing_room(db, args.room)
    o = settings.offline
    uri = codes.provisioning_uri(room.secret, room.name, settings.issuer, o.step, o.digits, o.prefix)
    print(f"Offline codes for room {room.name}. Scan with an authenticator app that supports a")
    print(f"{o.step // 60}-minute period. Students sign in as .\\{o.account} with "
          f"{o.prefix + ' followed by ' if o.prefix else ''}the code.")
    print("Anyone with this QR code can open the room's PCs during an outage: show it only to its teachers.\n")
    segno.make(uri, error="m").terminal(compact=True)
    print(f"\n{uri}")
    return 0


def cmd_maintenance(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _known_pc(db, args.pc)
    now = utc_now()
    if args.end:
        db.add_command(pc, "end-maintenance", now)
        _changed(db, "maintenance ended", pc)
        print(f"{pc} leaves maintenance at its next check-in.")
    else:
        if not 1 <= args.minutes <= 24 * 60:
            raise UserError("--minutes must be 1-1440")
        db.add_command(pc, "maintenance", now, until=now + timedelta(minutes=args.minutes))
        _changed(db, "maintenance", f"{pc}, {args.minutes} dk")
        print(f"{pc}'s Wi-Fi watchdog pauses for {args.minutes} min from its next check-in.")
    return 0


def _ask(args: argparse.Namespace, settings: Settings, db: Database, kind: str, script: str, seconds: int,
         action: str, detail: str) -> str:
    if not settings.remote:
        raise UserError("remote commands are off: set MLAB_PCS_REMOTE=true (deploy/.env: MLAB_REMOTE=true)")
    pc, t = _known_pc(db, args.pc), utc_now()
    try:
        if kind != "ssh-close":
            remote.check(settings, db.pc(pc), t)
    except remote.Refused as e:
        raise UserError(str(e)) from None
    _changed(db, action, detail)
    return db.add_remote(pc, _who(), kind, script, seconds, t, t + remote.PICK_UP)


def cmd_run(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    try:
        script = remote.script(sys.stdin.read() if args.script == "-" else args.script)
        seconds = remote.number(args.seconds, remote.SECONDS, "--seconds")
    except remote.Refused as e:
        raise UserError(str(e)) from None
    pc = _known_pc(db, args.pc)
    command = _ask(args, settings, db, "run", script, seconds, "command sent", f"{pc}: {' '.join(script.split())[:200]}")
    print(f"Waiting for {pc}'s next check-in ...", file=sys.stderr)
    while True:
        time.sleep(1)
        c = next((c for c in db.remote(pc, 100) if c.id == command), None)
        if c is None or (state := remote.state(c, utc_now())) in ("late", "lost"):
            raise UserError(f"{pc} didn't answer")
        if state == "done":
            break
    print(c.output or "", end="" if (c.output or "").endswith("\n") else "\n")
    if c.truncated:
        print("(the rest was cut off)", file=sys.stderr)
    if c.error:
        raise UserError(f"it didn't finish: {c.error}")
    if c.exit_code:
        print(f"(exit code {c.exit_code})", file=sys.stderr)
    return 0 if c.exit_code == 0 else 1


def cmd_ssh(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _known_pc(db, args.pc)
    if args.action == "close":
        _ask(args, settings, db, "ssh-close", "", 0, "SSH closed", pc)
        print(f"{pc} closes SSH at its next check-in.")
        return 0
    if not settings.openssh:
        raise UserError("no OpenSSH to hand out: set MLAB_PCS_OPENSSH")
    try:
        key = remote.public_key(sys.stdin.read())
        minutes = remote.number(args.minutes, remote.MINUTES, "--minutes")
    except remote.Refused as e:
        raise UserError(str(e)) from None
    _ask(args, settings, db, "ssh-open", key, minutes * 60, "SSH opened", f"{pc}, {minutes} dk")
    print(f"Waiting for {pc} ...", file=sys.stderr)
    while True:
        time.sleep(1)
        state = remote.ssh_state(db.pc(pc), db.remote(pc), utc_now())
        if state is None or state["state"] == "failed":
            raise UserError(f"{pc} didn't open SSH: {state['error'] if state else 'no answer'}")
        if state["state"] == "open":
            break
    print(f"Open until {_local(state['until'][:19] + 'Z')}, from this server only:")
    print(f"  ssh -p {state['port']} {state['account']}@{state['address']}")
    print(f"Its host key:\n  [{state['address']}]:{state['port']} {state['hostKey']}")
    return 0


def cmd_wipe(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _known_pc(db, args.pc)
    db.add_command(pc, "wipe", utc_now())
    _changed(db, "profile wipe", pc)
    print(f"{pc} wipes profiles of signed-out users at its next check-in.")
    return 0


def cmd_config(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = db.pc(_pc_arg(args.pc))
    room = db.room(pc.room) if pc and pc.room else None
    role = pc.role if pc else "lab"
    rooms = None
    if role == agentconfig.TEACHER:
        rooms = agentconfig.veyon_rooms(settings, db.pcs(), [r.name for r, _ in db.rooms()], utc_now())
    config = agentconfig.build(settings, room, db.apps(), role, rooms, settings.activity_on(db.activity_parts()),
                               agentconfig.agent_offer(settings, db.agent_rollout(), pc.name) if pc else None,
                               winupdates.offer(settings, db, pc.name, utc_now()) if pc else None,
                               db.admins_of(pc.name) if pc else None, Gallery(db).of(pc.name) if pc else None)
    print(json.dumps(agentconfig.redacted(config), indent=2, ensure_ascii=False))
    return 0


_ACTIVITY_WORDS = {"sign-in": "signed in", "sign-out": "signed out", "app-open": "opened",
                   "app-close": "closed", "web": "visited"}


def cmd_activity(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    now = utc_now()
    if args.set is not None:
        return _activity_set(args.set, settings, db, now)
    if args.lookups:
        rows = [[_local(lookup.at), lookup.by, str(lookup.rows), lookup.query] for lookup in db.activity_lookups(args.limit)]
        if rows:
            _table(["TIME", "WHO", "ROWS", "LOOKED FOR"], rows)
        else:
            print("Nobody has looked at the activity log yet.")
        return 0

    since, until = _when(args.since, now), _when(args.until, now)
    kinds = {kind for part in args.kind for kind in ACTIVITY_KINDS[part]} if args.kind else None
    pc = _pc_arg(args.pc) if args.pc else None
    entries = db.activity(args.user, pc, since, until, kinds, args.limit)
    query = " ".join(f"--{name} {value}" for name, value in (
        ("user", args.user), ("pc", pc), ("since", args.since), ("until", args.until),
        ("kind", ",".join(args.kind or [])), ("limit", args.limit if args.limit != 500 else None)) if value) or "everything"
    db.log_activity_lookup(now, _who(), query, len(entries))

    if not settings.activity_on(db.activity_parts()):
        print("The activity log is off: agents record nothing, and the server deletes what it still has. "
              "Turn it on from the dashboard, or with --set.\n")
    rows = [[_local(a.at), a.pc, a.account, _ACTIVITY_WORDS.get(a.kind, a.kind), a.name, a.detail or ""]
            for a in entries]
    if rows:
        _table(["TIME", "PC", "USER", "WHAT", "NAME", "DETAIL"], rows)
    else:
        print("Nothing found.")
    return 0


def _activity_set(text: str, settings: Settings, db: Database, now: datetime) -> int:
    """Switches the activity log's parts, as the dashboard does (ADR 0009)."""
    wanted = [part.strip().lower() for part in text.split(",") if part.strip()]
    if wanted in ([], ["off"]) or wanted == ["none"]:
        wanted = []
    if unknown := [part for part in wanted if part not in ACTIVITY_KINDS]:
        raise UserError(f"unknown part(s) {', '.join(unknown)}: use {', '.join(ACTIVITY_KINDS)}, or off")
    if blocked := [part for part in wanted if part not in settings.activity_allowed]:
        raise UserError(f"MLAB_PCS_ACTIVITY_ALLOWED doesn't allow {', '.join(blocked)}")
    parts = tuple(part for part in ACTIVITY_KINDS if part in wanted)
    before = settings.activity_on(db.activity_parts())
    db.set_activity_parts(parts)
    if parts != before:
        _changed(db, "activity log switched", activity_text(parts))
    removed = db.prune_activity(now - timedelta(days=settings.activity_days), activity_kinds(parts), now)
    print(f"The activity log is {'on for ' + ', '.join(parts) if parts else 'off'}. Agents follow at their next "
          f"check-in." + (f" Deleted {removed} entries of the parts now off." if removed else ""))
    return 0


def cmd_agent(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    build = agentconfig.agent_build(settings)
    if args.step == "test":
        if bool(args.pcs) == args.none:
            raise UserError("name the test PCs, or give --none")
        pcs = sorted({_known_pc(db, pc) for pc in args.pcs})
        db.set_agent_test_pcs(pcs)
        _changed(db, "agent test PCs", ", ".join(pcs) or "yok")
    elif args.step == "release":
        if build is None:
            raise UserError("the server has no agent to hand out (MLAB_PCS_AGENT)")
        db.set_agent_released(build["sha256"])
        _changed(db, "agent released", build["version"])
    elif args.step == "hold":
        db.set_agent_released(None)
        _changed(db, "agent held back", build["version"] if build else "")
    rollout = db.agent_rollout()
    print(f"On the server:  {build['version'] if build else '(none: MLAB_PCS_AGENT)'}")
    print(f"Goes to:        {'every PC' if build and build['sha256'] == rollout.released else 'the test PCs only'}")
    print(f"Test PCs:       {', '.join(rollout.test_pcs) or '(none)'}")
    versions = Counter(pc.agent_version or "?" for pc in db.pcs())
    print(f"PCs have:       {', '.join(f'{v} ({n})' for v, n in sorted(versions.items())) or '(no PCs)'}")
    return 0


def cmd_updates(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    now = utc_now()
    if args.step == "mode":
        db.set_update_mode(args.mode)
        _changed(db, "update mode", UPDATE_MODES[args.mode])
    elif args.step:
        found = [u for u, _ in db.win_updates() if args.kb.lower() in ((u.kb or "").lower(), u.id)]
        if not found:
            raise UserError(f"no update {args.kb} has been reported")
        state = {"release": winupdates.RELEASED, "hold": winupdates.HELD}.get(args.step)
        for u in found:
            db.decide_update(u.id, state, now)
        _changed(db, f"update {state or 'undecided'}", found[0].kb or found[0].title)
    data = winupdates.overview(settings, db, db.pcs(), now)
    print(f"Windows updates: {'managed' if data['on'] else 'left to Windows (MLAB_PCS_UPDATES)'}, mode {data['mode']}")
    rows = [[u["kb"] or "-", u["state"] or ("everyone" if u["everyone"] else "test PCs"), str(u["days"]), str(len(u["missing"])),
             u["title"]] for u in data["updates"]]
    if rows:
        _table(["KB", "GOES TO", "DAYS", "MISSING ON", "TITLE"], rows)
    return 0


def _changed(db: Database, action: str, detail: str) -> None:
    """Records a change made from the command line, as the dashboard records its own."""
    db.log_change(utc_now(), f"{_who()} (komut satırı)", action, detail)


def cmd_changes(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    rows = [[_local(c.at), c.by, c.action, c.detail] for c in reversed(db.changes(args.limit))]
    if rows:
        _table(["TIME", "WHO", "WHAT", "DETAIL"], rows)
    else:
        print("No changes recorded yet.")
    return 0


def _when(text: str | None, now: datetime) -> datetime | None:
    """90m, 2h or 3d ago, or a date or time in the server's local time."""
    if not text:
        return None
    if m := re.fullmatch(r"(\d+)([mhd])", text.strip()):
        unit = {"m": "minutes", "h": "hours", "d": "days"}[m[2]]
        return now - timedelta(**{unit: int(m[1])})
    try:
        t = datetime.fromisoformat(text.strip())
    except ValueError:
        raise UserError(f"not a time: {text} (use 90m, 2h, 3d, 2026-12-15 or 2026-12-15T10:00)") from None
    return (t if t.tzinfo else t.astimezone()).astimezone(timezone.utc)


def _local(at: str) -> str:
    try:
        return datetime.fromisoformat(at).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return at


def _who() -> str:
    import getpass

    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "unknown"


def cmd_apps(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    try:
        return _APP_ACTIONS[args.action](args, settings, db)
    except (winget.WingetError, catalog.CatalogError) as e:
        raise UserError(str(e)) from e


def _apps_list(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    entries = catalog.entries(db, settings, utc_now())
    if not entries:
        print("No apps yet. Add one with: mlab-pcs apps add <winget ID>, or apps add <name> --from <PC>")
        return 0
    rows = [[e.app.id, e.app.name, e.app.version, e.app.type,
             ("?" if e.on_pcs is None else f"{e.on_pcs}/{e.of_pcs}")
             + (f", {len(e.installing)} installing" if e.installing else "")
             + (f", {len(e.failed)} failed" if e.failed else "")]
            for e in entries]
    _table(["ID", "NAME", "VERSION", "TYPE", "ON PCS"], rows)
    for e in entries:
        for pc, error in e.failed:
            print(f"{e.app.id} failed on {pc}: {error}")
    return 0


def _apps_installed(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _known_pc(db, _need(args.target, "which PC?"))
    found = catalog.matches(db, settings, pc)
    if not found:
        print(f"{pc} hasn't reported its installed programs yet (agent 0.5.0 or later does).")
        return 0
    rows = []
    for m in found:
        ids = ", ".join(p.id + (" *" if p.id in m.in_catalog else "") for p in m.packages)
        latest = m.packages[0].latest_version if len(m.packages) == 1 else ""
        rows.append([m.entry.name, m.entry.version or "", ids or "-", latest])
    _table(["NAME", "VERSION", "WINGET ID", "LATEST"], rows)
    print("\n* already in the catalog. Add one with: mlab-pcs apps add <name or ID> --from " + pc)
    return 0


def _apps_search(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    text = _need(args.target, "search for what?")
    found = catalog.search(settings, text)
    if not found:
        print(f"Nothing in winget's catalog matches {text!r}.")
        return 0
    _table(["ID", "NAME", "LATEST"], [[p.id, p.name, p.latest_version] for p in found])
    return 0


def _apps_add(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    target = _need(args.target, "add which app?")
    from_pc = _known_pc(db, args.from_pc) if args.from_pc else None
    app = catalog.add(db, settings, catalog.pick(db, settings, target, from_pc, args.version), print)
    _changed(db, "app added", f"{app.id} {app.version}")
    print(f"Added. Each lab PC installs it silently at its next check-in (within {settings.checkin_seconds} s).")
    return 0


def _apps_remove(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    app = catalog.remove(db, settings, _need(args.target, "remove which app?"))
    if app is None:
        raise UserError(f"{args.target} isn't in the catalog")
    _changed(db, "app removed", app.id)
    print(f"Removed {app.id} from the catalog. PCs that have it keep it: uninstalling isn't supported yet.")
    return 0


def _apps_refresh(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    path = winget.refresh_index(settings.apps_dir)
    print(f"winget's index is up to date: {path}")
    return 0


_APP_ACTIONS = {"list": _apps_list, "installed": _apps_installed, "search": _apps_search, "add": _apps_add,
                "remove": _apps_remove, "refresh": _apps_refresh}


def _need(value: str | None, question: str) -> str:
    if not value:
        raise UserError(question)
    return value


COMMANDS = {
    "serve": cmd_serve, "rooms": cmd_rooms, "assign": cmd_assign, "pcs": cmd_pcs, "events": cmd_events,
    "code": cmd_code, "enroll": cmd_enroll, "maintenance": cmd_maintenance, "wipe": cmd_wipe, "config": cmd_config,
    "apps": cmd_apps, "role": cmd_role, "forget": cmd_forget, "veyon-rooms": cmd_veyon_rooms,
    "activity": cmd_activity, "changes": cmd_changes, "agent": cmd_agent, "updates": cmd_updates,
    "second-factor": cmd_second_factor, "run": cmd_run, "ssh": cmd_ssh,
}


# --- helpers ---------------------------------------------------------------------------------

def _room_arg(name: str | None) -> str:
    if not name or not valid_room(name) or name == "none":
        raise UserError("room names are 1-32 lower-case letters, digits or '-' (and not 'none')")
    return name


def _existing_room(db: Database, name: str):
    room = db.room(_room_arg(name))
    if room is None:
        raise UserError(f"no room {name}")
    return room


def _pc_arg(name: str) -> str:
    if not _PC_NAME.match(name):
        raise UserError(f"not a computer name: {name}")
    return name.upper()


def _known_pc(db: Database, name: str) -> str:
    pc = _pc_arg(name)
    if db.pc(pc) is None:
        raise UserError(f"unknown PC {pc}: it hasn't checked in or been assigned yet")
    return pc


def _ago(t: str | None, now: datetime) -> str:
    if not t:
        return "never"
    seconds = int((now - datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if seconds >= size:
            return f"{seconds // size} {unit} ago"
    return f"{max(seconds, 0)} s ago"


def _state(pc: Pc, settings: Settings, now: datetime) -> str:
    if not pc.last_seen:
        return "-"
    seen = datetime.strptime(pc.last_seen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return "online" if (now - seen).total_seconds() <= 3 * settings.checkin_seconds + 15 else "offline"


def _users(pc: Pc) -> str:
    users = [s.get("user", "?") for s in (pc.status or {}).get("sessions", [])]
    return ", ".join(users) or "-"


def _wifi(pc: Pc) -> str:
    status = pc.status or {}
    parts = []
    for w in status.get("wifi", []):
        if w.get("hardwareRadioOn") is False:
            parts.append("radio off (switch)")
        elif w.get("radioOn") is False:
            parts.append("radio off")
        else:
            parts.append(w.get("ssid") or "disconnected" if w.get("connected") else "disconnected")
    text = ", ".join(parts) or "-"
    return text + (" (locked)" if status.get("wifiLocked") else "")


def _table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [max(len(str(c)) for c in col) for col in zip(headers, *rows)]
    for row in [headers, *rows]:
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip())
