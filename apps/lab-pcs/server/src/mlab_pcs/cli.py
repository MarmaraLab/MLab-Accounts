"""mlab-pcs: run the lab PC server and manage rooms, codes and PCs (ADR 0006)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mlab_pcs import agentconfig, codes
from mlab_pcs.config import ConfigError, Settings, load_env_file, valid_room
from mlab_pcs.db import Database, Pc, utc_now

_PC_NAME = re.compile(r"^[A-Za-z0-9-]{1,15}$")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mlab-pcs", description="MLab lab PC management server (ADR 0006)")
    p.add_argument("--env", type=Path, default=Path(".env"), help="settings file (default: .env)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("serve", help="run the HTTPS server agents check in with")

    rooms = sub.add_parser("rooms", help="list, add, rotate or remove rooms")
    rooms.add_argument("action", nargs="?", choices=["list", "add", "rotate", "remove"], default="list")
    rooms.add_argument("name", nargs="?")

    assign = sub.add_parser("assign", help="put PCs in a room (room 'none' takes them out)")
    assign.add_argument("room")
    assign.add_argument("pcs", nargs="+", metavar="pc")

    sub.add_parser("pcs", help="list PCs and what they last reported")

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

    config = sub.add_parser("config", help="print the config a PC gets, secrets hidden")
    config.add_argument("pc")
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
    import logging

    import uvicorn

    from mlab_pcs.app import create_app
    from mlab_pcs.auth import KerberosAuthenticator

    settings.require_server()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = create_app(settings, db, KerberosAuthenticator(settings.keytab))
    uvicorn.run(app, host=settings.listen_host, port=settings.listen_port, ssl_certfile=settings.tls_cert,
                ssl_keyfile=settings.tls_key, server_header=False, proxy_headers=False, log_level="info")
    return 0


def cmd_rooms(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    if args.action == "list":
        rows = [[room.name, str(count), room.created_at[:10], (room.rotated_at or "")[:10]] for room, count in db.rooms()]
        _table(["ROOM", "PCS", "CREATED", "ROTATED"], rows) if rows else print("No rooms yet: mlab-pcs rooms add NAME")
        return 0
    name = _room_arg(args.name)
    if args.action == "add":
        if db.room(name):
            raise UserError(f"room {name} already exists")
        db.add_room(name, codes.new_secret(), utc_now())
        print(f"Room {name} created. Put PCs in it with `mlab-pcs assign {name} PC...` and give its")
        print(f"teachers the codes with `mlab-pcs enroll {name}`.")
    elif args.action == "rotate":
        if not db.rotate_room(name, codes.new_secret(), utc_now()):
            raise UserError(f"no room {name}")
        print(f"Room {name} has a new secret. PCs pick it up at their next check-in; teachers must scan")
        print(f"the new QR code (`mlab-pcs enroll {name}`). Until a PC checks in it keeps the old one.")
    elif args.action == "remove":
        if not db.remove_room(name):
            raise UserError(f"no room {name}")
        print(f"Room {name} removed. Its PCs are in no room now, so their offline unlock turns off.")
    return 0


def cmd_assign(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    room = None if args.room == "none" else _room_arg(args.room)
    if room and not db.room(room):
        raise UserError(f"no room {room} (create it with `mlab-pcs rooms add {room}`)")
    for name in args.pcs:
        db.assign(_pc_arg(name), room)
    print(f"{len(args.pcs)} PC(s) {'taken out of their room' if room is None else 'put in ' + room}.")
    return 0


def cmd_pcs(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    now = utc_now()
    rows = [[pc.name, pc.room or "-", _ago(pc.last_seen, now), _state(pc, settings, now), _users(pc), _wifi(pc),
             "yes" if (pc.status or {}).get("offlineMode") else "no", pc.agent_version or "-"] for pc in db.pcs()]
    if not rows:
        print("No PCs yet. They appear here at their first check-in, or when assigned to a room.")
        return 0
    _table(["PC", "ROOM", "LAST SEEN", "STATE", "SIGNED IN", "WI-FI", "OFFLINE", "AGENT"], rows)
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
        print(f"{pc} leaves maintenance at its next check-in.")
    else:
        if not 1 <= args.minutes <= 24 * 60:
            raise UserError("--minutes must be 1-1440")
        db.add_command(pc, "maintenance", now, until=now + timedelta(minutes=args.minutes))
        print(f"{pc}'s Wi-Fi watchdog pauses for {args.minutes} min from its next check-in.")
    return 0


def cmd_wipe(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = _known_pc(db, args.pc)
    db.add_command(pc, "wipe", utc_now())
    print(f"{pc} wipes profiles of signed-out users at its next check-in.")
    return 0


def cmd_config(args: argparse.Namespace, settings: Settings, db: Database) -> int:
    pc = db.pc(_pc_arg(args.pc))
    room = db.room(pc.room) if pc and pc.room else None
    print(json.dumps(agentconfig.redacted(agentconfig.build(settings, room)), indent=2, ensure_ascii=False))
    return 0


COMMANDS = {
    "serve": cmd_serve, "rooms": cmd_rooms, "assign": cmd_assign, "pcs": cmd_pcs, "events": cmd_events,
    "code": cmd_code, "enroll": cmd_enroll, "maintenance": cmd_maintenance, "wipe": cmd_wipe, "config": cmd_config,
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
