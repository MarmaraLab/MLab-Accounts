"""Which Windows updates each PC may install (ADR 0018). Agents report what Windows offers them; test
PCs get an update at once, the others once it's released: by an admin, or by itself after three weeks."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from mlab_pcs.config import Settings
from mlab_pcs.db import Database, Event, Pc, WinUpdate, parse_iso

log = logging.getLogger(__name__)

AUTO, APPROVE = "auto", "approve"
MODES = (AUTO, APPROVE)
RELEASED, HELD = "released", "held"
# A monthly update is gone once the next one is out, as little as 28 days later: Windows offers only the
# newest. So the wait ends a week before that.
WAIT = timedelta(days=21)
# Microsoft's extra updates in between restart the wait. So that a PC can't wait forever, after this
# long without a monthly update it gets the newest one that has been out for a week.
BEHIND = timedelta(days=60)
SETTLED = timedelta(days=7)
# A test PC the agent restarted for an update must be back by then.
BACK_WITHIN = timedelta(days=1)
SERVER = "sunucu"


def everyone(u: WinUpdate, mode: str, now: datetime) -> bool:
    """Whether every PC may have it, not only the test PCs."""
    if u.state is not None:
        return u.state == RELEASED
    return mode == AUTO and now - parse_iso(u.first_seen) >= WAIT


def allowed(missing: list[WinUpdate], mode: str, test_pc: bool, build_since: str | None, now: datetime) -> list[str]:
    """The IDs of the updates a PC lacks that it may install now."""
    ok = {u.id for u in missing if everyone(u, mode, now) or (test_pc and u.state != HELD)}
    if mode == AUTO and build_since and now - parse_iso(build_since) >= BEHIND:
        monthly = [u for u in missing if u.build and u.state != HELD and now - parse_iso(u.first_seen) >= SETTLED]
        if monthly:
            ok.add(max(monthly, key=lambda u: build_key(u.build)).id)
    return sorted(ok)


def build_key(build: str | None) -> tuple[int, ...]:
    return tuple(int(n) for n in (build or "0").split("."))


def offer(s: Settings, db: Database, pc: str, now: datetime) -> dict[str, Any] | None:
    """The config's `updates` for a PC. None: the server leaves Windows' updates to Windows."""
    if not s.updates:
        return None
    since, missing = db.pc_updates(pc)
    start, end = s.update_hours.split("-")
    return {"install": allowed(missing, db.update_mode(), pc in db.agent_rollout().test_pcs, since, now),
            "restartFrom": start, "restartTo": end}


def learn(db: Database, pc: str, events: list[Event], now: datetime) -> None:
    """What a check-in's events say about updates: one that fails on a test PC is held."""
    restart = next((e for e in events if e.kind == "update-restart"), None)
    ids = [i for i in str(restart.data.get("ids") or "").split(",") if i] if restart else []
    db.set_update_restart(pc, now if ids else None, ids)
    if pc not in db.agent_rollout().test_pcs:
        return
    for e in events:
        if e.kind == "update-failed" and e.data.get("id"):
            hold(db, str(e.data["id"]), f"{pc}: kurulamadı ({e.data.get('error') or '?'})", now)


def hold(db: Database, update: str, reason: str, now: datetime) -> None:
    """Holds an update nobody has decided on yet: an admin's word stands."""
    if (u := db.hold_update(update, reason, now)) is not None:
        log.warning("Update %s held: %s", u.kb or u.id, reason)
        db.log_change(now, SERVER, "update held", f"{u.kb or u.title}, {reason}")


def check_restarts(db: Database, now: datetime) -> None:
    """Holds what a test PC was restarted for if it hasn't been back since."""
    test = db.agent_rollout().test_pcs
    for pc, ids in db.lost_restarts(now - BACK_WITHIN):
        if pc in test:
            for update in ids:
                hold(db, update, f"{pc}: yeniden başlatmadan sonra dönmedi", now)


def overview(s: Settings, db: Database, pcs: list[Pc], now: datetime) -> dict[str, Any]:
    """The dashboard's Güncellemeler page."""
    mode, names = db.update_mode(), {pc.name for pc in pcs}
    updates = []
    for u, missing in db.win_updates():
        first = parse_iso(u.first_seen)
        if not missing and now - first > BEHIND:
            continue   # long done everywhere
        updates.append({
            "id": u.id, "title": u.title, "kb": u.kb, "build": u.build, "security": u.security,
            "firstSeen": u.first_seen, "missing": sorted(set(missing) & names), "state": u.state, "reason": u.reason,
            "everyone": everyone(u, mode, now),
            "daysLeft": max(0, -((now - first - WAIT) // timedelta(days=1))) if mode == AUTO and u.state is None else None,
            "days": (now - first).days})
    waiting = [u["days"] for u in updates if u["security"] and u["missing"] and not u["everyone"]]
    return {"on": s.updates, "mode": mode, "testPcs": list(db.agent_rollout().test_pcs), "hours": s.update_hours,
            "oldestWaiting": max(waiting, default=None),
            "pcs": [{"name": pc.name, "build": pc.build, "restartPending": bool((pc.status or {}).get("restartPending")),
                     "behindDays": (now - parse_iso(pc.build_since)).days if pc.build_since else None} for pc in pcs],
            "updates": updates}
