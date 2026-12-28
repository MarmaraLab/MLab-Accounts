"""Builds the config each agent gets (the JSON form of MLab.Agent.Core's AgentConfig).

A teacher PC (role "teacher") gets a different config from a lab PC: no offline account, no
profile wipe or shared-folder cleanup, no Wi-Fi lock, Windows' recovery menu left on, Veyon Master's settings on top of the lab
PCs' Veyon config, and the room list Veyon Master shows. Only staff may sign in to it (ADR 0034).

A general PC (role "general", ADR 0029) is a lab PC that only authorized students and staff may sign in
to, and that keeps their profiles: only the offline account's is wiped.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from mlab_pcs import veyonkeys
from mlab_pcs.config import AGENT, TEACHER_APP as TEACHER_APP_NAME, VEYON_INSTALLER, Settings
from mlab_pcs.db import AgentRollout, App, Pc, Room

TEACHER, GENERAL = "teacher", "general"
GENERAL_AGENT = (0, 14, 0)   # older agents can't limit who signs in
# Sites never logged (ADR 0008): Windows' own connectivity checks and updates. The AD realm is
# added to them.
ACTIVITY_IGNORE_SITES = ("msftconnecttest.com", "msftncsi.com", "windowsupdate.com", "delivery.mp.microsoft.com")
UNASSIGNED = "Atanmamış bilgisayarlar"
# A PC's check-in address is used while it's fresh. Wi-Fi addresses change, and a stale one may
# belong to another PC by now, so after this the PC's DNS name is used instead.
ADDRESS_FRESH = timedelta(hours=1)
# Veyon remembers which rooms and PCs a teacher ticked by these IDs, so they must never change.
_VEYON_NAMESPACE = uuid.UUID("4f6a2b1e-8d3c-4e57-9a0b-6c2d1e3f4a5b")
_LOCATION, _HOST = 2, 3  # Veyon's NetworkObject::Type

_KEY_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def build(s: Settings, room: Room | None, apps: list[App] | None = None, role: str = "lab",
          rooms: list[dict[str, Any]] | None = None, activity_parts: tuple[str, ...] = (),
          agent: dict[str, str] | None = None, updates: dict[str, Any] | None = None,
          admins: list[str] | None = None, wallpaper: str | None = None) -> dict[str, Any]:
    """The config for a PC in `room`. Lab PCs in no room get everything except the offline unlock.
    `rooms` is the Veyon room list (see veyon_rooms), sent to teacher PCs only. `activity_parts` are
    the activity log's parts that are on (Settings.activity_on), never sent to teacher PCs. `agent` is the
    agent version this PC is offered (agent_offer), `updates` its Windows updates (winupdates.offer).
    `admins` are the accounts that are Windows administrators of this PC (Database.admins_of), `wallpaper` the hash
    of the picture an admin gave it (wallpapers.Gallery.of)."""
    teacher = role == TEACHER
    cfg: dict[str, Any] = {"checkInSeconds": s.checkin_seconds}
    if room is not None and not teacher:
        o = s.offline
        cfg["offline"] = {
            "account": o.account, "prefix": o.prefix, "secret": room.secret, "stepSeconds": o.step,
            "digits": o.digits, "enterAfterSeconds": o.enter_after, "leaveAfterSeconds": o.leave_after,
            "room": room.name,
        }
    if (w := s.wifi) is not None:
        wifi: dict[str, Any] = {"ssid": w.ssid, "security": w.security, "hidden": w.hidden,
                                "allowed": list(w.allowed), "lock": w.lock and not teacher}
        if w.key:
            wifi["key"] = w.key
        cfg["wifi"] = wifi
    cfg["wipe"] = {"enabled": s.wipe_enabled and not teacher, "keep": list(s.wipe_keep),
                   "shared": s.wipe_shared and not teacher, "keepPaths": list(s.wipe_keep_paths)}
    staff = {*s.teacher_groups, *s.admin_groups, *s.account_admin_groups}
    if role == GENERAL:
        # "enabled" stays off, so an agent too old to know the rest deletes nobody's profile.
        cfg["wipe"] |= {"enabled": False, "offlineOnly": s.wipe_enabled}
        cfg["signIn"] = {"groups": sorted({s.general_group, *staff})}
    elif teacher and staff:
        cfg["signIn"] = {"groups": sorted(staff)}
    if admins:
        cfg["admins"] = admins
    if s.recovery_off and not teacher:
        cfg["recoveryOff"] = True
    if s.remote:
        cfg["remote"] = True
    if s.keep_awake:
        cfg["keepAwake"] = True
    if s.veyon_config:
        cfg["veyon"] = _veyon(s, room, teacher)
    if activity_parts and not teacher:
        activity: dict[str, Any] = {part: part in activity_parts for part in ("sessions", "apps", "web")}
        if activity["web"]:
            activity["ignoreSites"] = sorted({*ACTIVITY_IGNORE_SITES, *([s.realm.lower()] if s.realm else [])})
        cfg["activity"] = activity
    if teacher and rooms is not None:
        # Apart from "veyon": a new room list mustn't restart Veyon's service.
        cfg["veyonRooms"] = {"version": _fingerprint(rooms)[:16], "objects": rooms}
    # Only the hash: the image itself is fetched from /api/agent/wallpaper when it changes.
    if wallpaper:
        # "enforce" (agent 0.17.0): on every kind of PC and for everyone on it, not only where Group Policy says so.
        cfg["wallpaper"] = {"sha256": wallpaper, "enforce": True}
    elif s.wallpaper:
        cfg["wallpaper"] = {"sha256": file_sha256(s.wallpaper)}
    if s.language:
        cfg["language"] = s.language
    if agent:
        cfg["agent"] = agent
    if updates:
        cfg["updates"] = updates
    # Installers are fetched from /api/agent/apps/<sha256>; the agent checks the hash. It installs
    # them in this order, one at a time: Veyon and the teacher program first.
    listed = system_apps(s, teacher) + [
        {k: v for k, v in {"id": a.id, "name": a.name, "version": a.version, "sha256": a.sha256,
                           "type": a.type, "args": a.args, "detect": a.detect}.items() if v is not None}
        for a in sorted(apps or [], key=lambda a: a.id.lower())]
    if listed:
        cfg["apps"] = listed
    cfg["version"] = _fingerprint(cfg)[:16]
    return cfg


def too_old_for_general(agent_version: str | None) -> bool:
    """A PC that has never checked in yet may still be given the role."""
    if not agent_version:
        return False
    parts = agent_version.split(".")
    return not all(p.isdigit() for p in parts) or tuple(map(int, parts)) < GENERAL_AGENT


def redacted(cfg: dict[str, Any]) -> dict[str, Any]:
    """A copy safe to print: no room secret, no Wi-Fi key, no Veyon blob or room list."""
    out = copy.deepcopy(cfg)
    if "offline" in out:
        out["offline"]["secret"] = "***"
    if "key" in out.get("wifi", {}):
        out["wifi"]["key"] = "***"
    if "veyon" in out:
        out["veyon"]["config"] = f"<{len(cfg['veyon']['config'])} characters>"
        if "privateKeys" in out["veyon"]:
            out["veyon"]["privateKeys"] = {name: "***" for name in out["veyon"]["privateKeys"]}
    if "veyonRooms" in out:
        out["veyonRooms"]["objects"] = f"<{len(cfg['veyonRooms']['objects'])} rooms and PCs>"
    return out


def veyon_rooms(s: Settings, pcs: list[Pc], room_names: list[str], now: datetime) -> list[dict[str, Any]]:
    """Every room and its PCs, as Veyon's built-in directory lists them (`BuiltinDirectory/
    NetworkObjects`). PCs in no room go in one more location, so a new PC shows up at once."""
    by_room: dict[str | None, list[Pc]] = {}
    for pc in pcs:
        by_room.setdefault(pc.room, []).append(pc)
    objects: list[dict[str, Any]] = []
    for name in sorted(room_names) + ([None] if by_room.get(None) else []):
        location = _veyon_uid("room", name or "")
        objects.append({"Type": _LOCATION, "Uid": location, "Name": name or UNASSIGNED})
        for pc in sorted(by_room.get(name, []), key=lambda p: p.name):
            objects.append({"Type": _HOST, "Uid": _veyon_uid("pc", pc.name), "Name": pc.name,
                            "HostAddress": veyon_address(s, pc, now), "ParentUid": location})
    return objects


def veyon_address(s: Settings, pc: Pc, now: datetime) -> str:
    """Where Veyon reaches a PC: its check-in address while fresh, else its DNS name."""
    if pc.address and pc.last_seen:
        seen = datetime.strptime(pc.last_seen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now - seen <= ADDRESS_FRESH:
            return pc.address
    return f"{pc.name.lower()}.{s.realm.lower()}" if s.realm else pc.name.lower()


def _veyon_uid(kind: str, name: str) -> str:
    return "{" + str(uuid.uuid5(_VEYON_NAMESPACE, f"{kind}:{name}")) + "}"


def _veyon(s: Settings, room: Room | None = None, teacher: bool = False) -> dict[str, Any]:
    keys: dict[str, str] = {}
    if s.veyon_keys_dir:
        for path in sorted(Path(s.veyon_keys_dir).glob("*.pem")):
            if not _KEY_NAME.match(path.stem) or path.stem.startswith(veyonkeys.PREFIX):
                raise ValueError(f"Veyon key file name must be letters, digits, - or _, not starting with "
                                 f"{veyonkeys.PREFIX}: {path.name}")
            keys[path.stem] = path.read_text(encoding="utf-8")
    # The room's own key pair: its lab PCs trust the public half, its teacher PC gets the private
    # half, readable on that PC by one group only (and the teacher PC doesn't trust its own key).
    private: dict[str, str] = {}
    if room is not None and room.veyon_key:
        if not teacher:
            keys[veyonkeys.key_name(room.name)] = veyonkeys.public_key(room.veyon_key)
        elif s.veyon_key_group:
            private[veyonkeys.key_name(room.name)] = room.veyon_key
    config = Path(s.veyon_config).read_text(encoding="utf-8")
    if teacher and s.veyon_master_config:
        # Section by section: Master's settings win where both set the same key.
        merged = json.loads(config)
        for section, values in json.loads(Path(s.veyon_master_config).read_text(encoding="utf-8")).items():
            if isinstance(values, dict) and isinstance(merged.get(section), dict):
                merged[section] = {**merged[section], **values}
            else:
                merged[section] = values
        config = json.dumps(merged, ensure_ascii=False, indent=4)
    veyon: dict[str, Any] = {"config": config, "publicKeys": keys}
    if private:
        veyon["privateKeys"] = private
        veyon["keyGroup"] = s.veyon_key_group
    veyon["version"] = _fingerprint(veyon)[:16]
    return veyon


VEYON_APP, VEYON_MASTER_APP, TEACHER_APP = "MLab.Veyon", "MLab.VeyonMaster", "MLab.Teacher"


def system_apps(s: Settings, teacher: bool) -> list[dict[str, Any]]:
    """What the server installs by itself (ADR 0014): the pinned Veyon on every PC, and the
    teacher program on teacher PCs.

    - Lab PCs get Veyon without Master. A Veyon already there at this version or newer, put there
      by hand, is kept as it is ("detect").
    - Teacher PCs get it with Master, installed once over whatever is there (no "detect": the same
      uninstall key would hide that Master is missing).
    - A new installer file means a new hash, and the agent installs it over the old one.
    """
    out: list[dict[str, Any]] = []
    if s.veyon_installer and (m := VEYON_INSTALLER.match(Path(s.veyon_installer).name)):
        common = {"version": m.group(1), "sha256": file_sha256(s.veyon_installer), "type": "exe"}
        if teacher:
            out.append({"id": VEYON_MASTER_APP, "name": "Veyon Master", **common, "args": "/S"})
        else:
            out.append({"id": VEYON_APP, "name": "Veyon", **common, "args": "/S /NoMaster", "detect": "Veyon"})
    if teacher and s.teacher_app and (m := TEACHER_APP_NAME.match(Path(s.teacher_app).name)):
        out.append({"id": TEACHER_APP, "name": "MLab", "version": m.group(1), "sha256": file_sha256(s.teacher_app),
                    "type": "exe", "args": "install", "detect": "MLabTeacher"})
    return out


def agent_build(s: Settings) -> dict[str, str] | None:
    """The agent the server has to hand out (ADR 0017): its version and hash. None: there's none."""
    if s.agent and Path(s.agent).is_file() and (m := AGENT.match(Path(s.agent).name)):
        return {"version": m.group(1), "sha256": file_sha256(s.agent)}
    return None


def agent_offer(s: Settings, rollout: AgentRollout, pc: str) -> dict[str, str] | None:
    """What this PC is offered: test PCs get the server's agent at once, the others once that very
    file is released. The agent itself takes only a newer version than its own."""
    found = agent_build(s)
    return found if found and (pc in rollout.test_pcs or found["sha256"] == rollout.released) else None


def system_installer(s: Settings, sha256: str) -> str | None:
    """The file of one of system_apps' installers, by its hash."""
    for path in (s.veyon_installer, s.teacher_app, s.agent, s.openssh if s.remote else ""):
        if path and Path(path).is_file() and file_sha256(path) == sha256:
            return path
    return None


def file_sha256(path: str) -> str:
    st = os.stat(path)
    return _sha256(path, st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=8)
def _sha256(path: str, mtime_ns: int, size: int) -> str:
    """Cached by modification time and size, since every check-in builds the config."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
