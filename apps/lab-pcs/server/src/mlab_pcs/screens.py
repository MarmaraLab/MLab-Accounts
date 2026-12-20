"""PCs' screens for the dashboard, through Veyon's WebAPI (ADR 0013).

The WebAPI keeps a Veyon connection to each PC someone is watching, and hands out its screen as a
JPEG, scaled to the size asked for. This module signs in to a PC once, with the key that PC
trusts (key_for: its room's own key, else the configured one), shares that connection between
everyone watching it, and leaves it to the WebAPI to drop it after a minute without requests. The
WebAPI does the Veyon protocol; nothing here speaks it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2 as httpx

from mlab_pcs import agentconfig, veyonkeys
from mlab_pcs.config import Settings
from mlab_pcs.db import Pc, Room

log = logging.getLogger(__name__)

KEY_SIGN_IN = "0c69b301-81b4-42d6-8fae-128cdd113314"   # Veyon's sign-in with a key pair
SCREEN_LOCK = "ScreenLock"
DOWN_SECONDS = 30      # how long a PC that didn't answer is left alone, so a grid of PCs that are off doesn't wait
READY_SECONDS = 3.0    # how long to wait for the first picture after signing in
READY_POLL = 0.15
FEATURE_SECONDS = 3.0  # the PC reports a lock or unlock about a second after it's asked
SIGN_IN_TIMEOUT = 20   # the WebAPI itself gives up on a PC after 15 s


class ScreenError(Exception):
    def __init__(self, message: str, status: int = 503) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class VeyonKey:
    """A Veyon key pair's name and private half (PEM), to sign in to PCs that trust its public half."""
    name: str
    pem: str = field(repr=False)

    @property
    def id(self) -> str:
        """Tells keys apart, so a connection made with an old key isn't reused with a new one."""
        return f"{self.name}:{hashlib.sha256(self.pem.encode()).hexdigest()[:16]}"


def key_for(settings: Settings, pc: Pc, room: Room | None) -> VeyonKey | None:
    """The key a PC trusts: its room's own key pair, for a lab PC in a room (agent 0.9.0), else the
    configured one (MLAB_PCS_VEYON_KEY_NAME, MLAB_PCS_VEYON_PRIVATE_KEY). Rooms' keys reach PCs only
    with MLAB_PCS_VEYON_CONFIG, and a teacher PC doesn't trust its own room's key. None: no key we
    have opens this PC."""
    if settings.veyon_config and room is not None and room.veyon_key and pc.role != agentconfig.TEACHER:
        return VeyonKey(veyonkeys.key_name(room.name), room.veyon_key)
    if settings.veyon_private_key:
        try:   # read each time, so a replaced file needs no restart
            return VeyonKey(settings.veyon_key_name, Path(settings.veyon_private_key).read_text())
        except OSError as e:
            log.error("Screens: can't read MLAB_PCS_VEYON_PRIVATE_KEY: %s", e)
    return None


@dataclass
class _Connection:
    uid: str
    fresh: bool          # just signed in: the first picture may not be there yet
    key: str = ""        # VeyonKey.id of the key it was made with


class Screens:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._api = settings.veyon_webapi + "/api/v1"
        self._clock = clock
        self._sleep = sleep
        self._connections: dict[str, _Connection] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._down: dict[str, float] = {}
        self._client = httpx.AsyncClient(timeout=SIGN_IN_TIMEOUT, transport=transport)

    async def aclose(self) -> None:
        for host, c in list(self._connections.items()):
            await self._sign_out(host, c)
        self._connections.clear()
        await self._client.aclose()

    @property
    def watched(self) -> int:
        """How many PCs have a connection open."""
        return len(self._connections)

    async def frame(self, host: str, key: VeyonKey, width: int, quality: int) -> bytes:
        """The PC's screen now, as a JPEG `width` pixels wide."""
        params = {"format": "jpeg", "quality": str(quality), "width": str(width)}
        for attempt in (1, 2):
            c = await self._connection(host, key)
            deadline = self._clock() + READY_SECONDS
            while True:
                r = await self._call("GET", "framebuffer", c.uid, params=params)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
                    c.fresh = False
                    return r.content
                if r.status_code == 503 and c.fresh and self._clock() < deadline:
                    await self._sleep(READY_POLL)   # the first picture comes a moment after signing in
                    continue
                break
            if r.status_code == 401 and attempt == 1:
                self._connections.pop(host, None)   # the WebAPI dropped it (idle a minute, or 3 h old)
                continue
            raise ScreenError(f"ekran alınamadı ({_message(r)})")
        raise AssertionError("unreachable")

    async def locked(self, host: str, key: VeyonKey) -> bool:
        feature = await self._feature(host, key, SCREEN_LOCK)
        return bool(feature.get("active"))

    async def set_locked(self, host: str, key: VeyonKey, locked: bool) -> bool:
        """Locks or unlocks the screen, and returns whether it's locked once the PC says so."""
        uid = (await self._feature(host, key, SCREEN_LOCK))["uid"]
        c = await self._connection(host, key)
        r = await self._call("PUT", f"feature/{uid}", c.uid, json={"active": locked})
        if r.status_code != 200:
            raise ScreenError(f"ekran kilidi değiştirilemedi ({_message(r)})")
        deadline = self._clock() + FEATURE_SECONDS
        while (now := await self.locked(host, key)) != locked and self._clock() < deadline:
            await self._sleep(0.25)
        return now

    async def _feature(self, host: str, key: VeyonKey, name: str) -> dict[str, Any]:
        for attempt in (1, 2):
            c = await self._connection(host, key)
            r = await self._call("GET", "feature", c.uid)
            if r.status_code == 401 and attempt == 1:
                self._connections.pop(host, None)
                continue
            if r.status_code != 200:
                raise ScreenError(f"özellikler okunamadı ({_message(r)})")
            for f in r.json():
                if f.get("name") == name:
                    return f
            raise ScreenError(f"Veyon'da {name} yok", 502)
        raise AssertionError("unreachable")

    async def _connection(self, host: str, key: VeyonKey) -> _Connection:
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:   # thirty thumbnails asking at once sign in once
            if (c := self._connections.get(host)) is not None:
                if c.key == key.id:
                    return c
                # The PC moved rooms, or its room has a new key: sign in with the key it trusts now.
                del self._connections[host]
                await self._sign_out(host, c)
            if self._clock() < self._down.get(host, 0):
                raise ScreenError("bilgisayara ulaşılamıyor", 504)
            body = {"method": KEY_SIGN_IN, "credentials": {"keyname": key.name, "keydata": key.pem}}
            try:
                r = await self._client.post(f"{self._api}/authentication/{host}", json=body)
            except httpx.HTTPError as e:
                raise ScreenError(f"Veyon WebAPI'ye ulaşılamıyor: {type(e).__name__}") from e
            if r.status_code != 200:
                if r.status_code in (408, 503, 504):
                    self._down[host] = self._clock() + DOWN_SECONDS
                log.info("Screens: can't sign in to %s: %s", host, _message(r))
                raise ScreenError("bilgisayara ulaşılamıyor" if r.status_code in (408, 504)
                                  else f"bilgisayara bağlanılamadı ({_message(r)})", 504 if r.status_code == 408 else 502)
            self._down.pop(host, None)
            c = _Connection(r.json()["connection-uid"], fresh=True, key=key.id)
            self._connections[host] = c
            return c

    async def _sign_out(self, host: str, c: _Connection) -> None:
        try:
            await self._client.delete(f"{self._api}/authentication/{host}", headers={"Connection-Uid": c.uid})
        except httpx.HTTPError:
            pass

    async def _call(self, method: str, path: str, uid: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._client.request(method, f"{self._api}/{path}", headers={"Connection-Uid": uid}, **kwargs)
        except httpx.HTTPError as e:
            raise ScreenError(f"Veyon WebAPI'ye ulaşılamıyor: {type(e).__name__}") from e


def _message(r: httpx.Response) -> str:
    try:
        return str(r.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {r.status_code}"
