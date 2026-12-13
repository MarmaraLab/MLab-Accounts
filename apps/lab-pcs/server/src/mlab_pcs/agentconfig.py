"""Builds the config each agent gets (the JSON form of MLab.Agent.Core's AgentConfig)."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from mlab_pcs.config import Settings
from mlab_pcs.db import Room

_KEY_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def build(s: Settings, room: Room | None) -> dict[str, Any]:
    """The config for a PC in `room`. PCs in no room get everything except the offline unlock."""
    cfg: dict[str, Any] = {"checkInSeconds": s.checkin_seconds}
    if room is not None:
        o = s.offline
        cfg["offline"] = {
            "account": o.account, "prefix": o.prefix, "secret": room.secret, "stepSeconds": o.step,
            "digits": o.digits, "enterAfterSeconds": o.enter_after, "leaveAfterSeconds": o.leave_after,
            "room": room.name,
        }
    if (w := s.wifi) is not None:
        wifi: dict[str, Any] = {"ssid": w.ssid, "security": w.security, "hidden": w.hidden,
                                "allowed": list(w.allowed), "lock": w.lock}
        if w.key:
            wifi["key"] = w.key
        cfg["wifi"] = wifi
    cfg["wipe"] = {"enabled": s.wipe_enabled, "keep": list(s.wipe_keep), "shared": s.wipe_shared,
                   "keepPaths": list(s.wipe_keep_paths)}
    if s.veyon_config:
        cfg["veyon"] = _veyon(s)
    cfg["version"] = _fingerprint(cfg)[:16]
    return cfg


def redacted(cfg: dict[str, Any]) -> dict[str, Any]:
    """A copy safe to print: no room secret, no Wi-Fi key, no Veyon blob."""
    out = copy.deepcopy(cfg)
    if "offline" in out:
        out["offline"]["secret"] = "***"
    if "key" in out.get("wifi", {}):
        out["wifi"]["key"] = "***"
    if "veyon" in out:
        out["veyon"]["config"] = f"<{len(cfg['veyon']['config'])} characters>"
    return out


def _veyon(s: Settings) -> dict[str, Any]:
    keys: dict[str, str] = {}
    if s.veyon_keys_dir:
        for path in sorted(Path(s.veyon_keys_dir).glob("*.pem")):
            if not _KEY_NAME.match(path.stem):
                raise ValueError(f"Veyon key file name must be letters, digits, - or _: {path.name}")
            keys[path.stem] = path.read_text(encoding="utf-8")
    veyon = {"config": Path(s.veyon_config).read_text(encoding="utf-8"), "publicKeys": keys}
    veyon["version"] = _fingerprint(veyon)[:16]
    return veyon


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
