"""The server's disk arrays (Linux software RAID), for the dashboard's warning when a disk fails (ADR 0021).

Read from the kernel's /sys/block, which containers see too, without any rights. A server without an array
has nothing there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

SYS_BLOCK = Path("/sys/block")

# How many disks an array can lose. RAID 10 may survive more, depending on which.
_SPARE = {"raid0": 0, "linear": 0, "raid4": 1, "raid5": 1, "raid6": 2, "raid10": 1}


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("ascii", "replace").strip()
    except OSError:   # not there, or the disk is gone
        return ""


def _number(text: str) -> int:
    return int(text) if text.isdecimal() else 0


def _disk(member: Path) -> dict[str, str]:
    """An array member's disk. A dead one may have left nothing but its name."""
    name = member.name.removeprefix("dev-")
    device = (member / "block").resolve()
    if (device / "partition").exists():
        device = device.parent
    serial = _read(device / "serial") or _read(device / "device" / "serial")
    if not serial:
        try:   # SCSI and SATA: a 4-byte header, then the serial number
            serial = (device / "device" / "vpd_pg80").read_bytes()[4:].decode("ascii", "replace").strip()
        except OSError:
            pass
    return {"name": device.name if device.exists() else name, "model": _read(device / "device" / "model"),
            "serial": serial}


def _progress(completed: str) -> int | None:
    done, _, total = completed.partition(" / ")
    return min(99, _number(done) * 100 // _number(total)) if _number(total) else None


def arrays(root: Path = SYS_BLOCK) -> list[dict[str, Any]]:
    """Each array: `state` is ok, rebuilding, degraded (works, a disk is missing) or failed."""
    found = []
    for md in sorted(root.glob("md*/md")):
        disks = _number(_read(md / "raid_disks"))
        if not disks:   # a container of arrays, or one that isn't set up
            continue
        level, missing = _read(md / "level"), _number(_read(md / "degraded"))
        rebuilding = _read(md / "sync_action") == "recover"
        spare = disks - 1 if level == "raid1" else _SPARE.get(level, 0)
        if _read(md / "array_state") in ("inactive", "broken") or missing > spare:
            state = "failed"
        elif missing:
            state = "rebuilding" if rebuilding else "degraded"
        else:
            state = "ok"
        working, broken = [], []
        for member in sorted(md.glob("dev-*")):
            flags = _read(member / "state").split(",")
            if "faulty" in flags:
                broken.append(_disk(member))
            elif "in_sync" in flags:
                working.append(_disk(member))
        found.append({"name": md.parent.name, "state": state, "disks": disks, "missing": missing,
                      "spare": max(0, spare - missing),   # how many more it can lose
                      "progress": _progress(_read(md / "sync_completed")) if state == "rebuilding" else None,
                      "working": working, "broken": broken})
    return found
