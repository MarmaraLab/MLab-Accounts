"""Commands to a PC and temporary SSH (ADR 0032): what may be asked, and what became of it.

A command waits in the database until the PC's next check-in. It's handed out once, so a lost answer means it
never runs, not that it runs twice."""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from mlab_pcs.agentconfig import file_sha256
from mlab_pcs.config import Settings
from mlab_pcs.db import Database, Pc, RemoteCommand, iso, parse_iso

AGENT = (0, 15, 0)             # older agents don't know these commands
MAX_SCRIPT = 8000              # characters; the agent refuses more
MAX_OUTPUT = 60_000
SECONDS = (5, 1800)
MINUTES = (5, 480)
PICK_UP = timedelta(minutes=10)      # a PC that's off longer never gets it
ANSWER = timedelta(minutes=10)       # past its time limit, a command without a result is given up on
OPENING = timedelta(minutes=3)       # with SSH asked for and nothing heard since, it's not coming
BUSY = timedelta(minutes=3)          # a PC checks in quickly for this long after the last command
BUSY_SECONDS = 5
REMOTE_DAYS = 30
SSH_PORT, SSH_ACCOUNT = 2222, "mlab-ssh"     # as in the agent's WinRemoteSsh

_KEY = re.compile(r"(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa|sk-ssh-ed25519@openssh\.com|"
                  r"sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/]{40,2000}={0,2}")


class Refused(ValueError):
    """Shown as it is."""


def public_key(text: object) -> str:
    """A public key's line without its comment; refused with options in front, or more than one line."""
    words = text.strip().split(" ") if isinstance(text, str) and len(text) < 4000 else []
    key = " ".join(words[:2])
    if len(words) < 2 or not _KEY.fullmatch(key) or "\n" in text.strip():
        raise Refused("tek satırlık bir açık SSH anahtarı gerekli (ssh-ed25519 …)")
    return key


def script(text: object) -> str:
    if not isinstance(text, str) or not text.strip():
        raise Refused("komut boş")
    if len(text) > MAX_SCRIPT:
        raise Refused(f"komut en çok {MAX_SCRIPT} karakter olabilir")
    return text.replace("\r\n", "\n")


def number(value: object, limits: tuple[int, int], what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not limits[0] <= value <= limits[1]:
        raise Refused(f"{what} {limits[0]}-{limits[1]} olmalı")
    return value


def check(settings: Settings, pc: Pc, now: datetime) -> None:
    parts = (pc.agent_version or "").split(".")
    if not all(p.isdigit() for p in parts) or tuple(map(int, parts)) < AGENT:
        raise Refused(f"ajan {'.'.join(map(str, AGENT))} veya yenisi gerekli")
    if not settings.is_online(pc.last_seen, now):
        raise Refused("bilgisayar kapalı")


def offer(settings: Settings, db: Database, pc: str, server: str | None, now: datetime) -> tuple[list[dict[str, Any]], int | None]:
    """What this check-in carries, and how soon the PC should check in again (None: as usual)."""
    if not settings.remote:
        return [], None
    out: list[dict[str, Any]] = []
    for c in db.take_remote(pc, now):
        item: dict[str, Any] = {"id": c.id, "kind": c.kind}
        if c.kind == "run":
            item |= {"script": c.script, "seconds": c.seconds, "until": c.until}
        elif c.kind == "ssh-open":
            sha256 = openssh_hash(settings)
            if sha256 is None or not _ipv4(server):
                db.finish_remote(pc, c.id, now, error="sunucunun adresi ya da OpenSSH dosyası yok")
                continue
            # The address this PC reached the server at, which is where the server's connections come from.
            item |= {"publicKey": c.script, "from": server, "sha256": sha256,
                     "until": iso(now + timedelta(seconds=c.seconds))}
        out.append(item)
    return out, BUSY_SECONDS if db.remote_since(pc, now - BUSY) else None


def openssh_hash(settings: Settings) -> str | None:
    return file_sha256(settings.openssh) if settings.openssh and Path(settings.openssh).is_file() else None


def _ipv4(address: str | None) -> bool:
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    return ip.version == 4 and not ip.is_loopback and not ip.is_unspecified


def ssh_state(pc: Pc, commands: list[RemoteCommand], now: datetime) -> dict[str, Any] | None:
    """What the PC last said about its SSH, or that it's being opened or couldn't be. None: closed."""
    status = pc.status or {}
    key, until = status.get("sshHostKey"), status.get("sshUntil")
    last = next((c for c in commands if c.kind != "run"), None)
    if key and until:
        if last is not None and last.kind == "ssh-close" and now < parse_iso(last.created_at) + PICK_UP:
            return {"state": "closing"}
        return {"state": "open", "until": until, "hostKey": key, "address": pc.address, "port": SSH_PORT, "account": SSH_ACCOUNT}
    if last is None or last.kind == "ssh-close":
        return None
    if last.finished_at:
        return {"state": "failed", "error": last.error} if last.error else None
    limit = parse_iso(last.delivered_at) + OPENING if last.delivered_at else parse_iso(last.until)
    return {"state": "opening"} if now < limit else None


def state(c: RemoteCommand, now: datetime) -> str:
    """waiting, running, done, late (never picked up) or lost (picked up, no answer)."""
    if c.finished_at:
        return "done"
    if c.delivered_at:
        return "lost" if now > parse_iso(c.delivered_at) + timedelta(seconds=c.seconds) + ANSWER else "running"
    return "late" if now > parse_iso(c.until) else "waiting"
