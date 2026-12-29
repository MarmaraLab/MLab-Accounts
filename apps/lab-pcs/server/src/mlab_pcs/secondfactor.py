"""Turning one's own second factor on and off from the dashboard (ADR 0026).

Authelia keeps the secret and checks the codes. This server only does the steps of Authelia's own settings page
for the user, signed in to Authelia with the password they've just typed. Authelia first wants a one-time code
that it would send by e-mail; accounts here have no address, so it writes the code to a file that this server
reads. The password stands in for the e-mail: without it nothing here gets as far as that code.

The password, the secret and the codes are never logged, and are kept only until the request is done; the
half-finished sign-in to Authelia, until the first code comes or WAIT is over.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2 as httpx

from mlab_pcs.config import Settings

WAIT = 600.0          # from the QR code to the first code; Authelia's own limit is the same
MAX_WAITING = 200

_NOTICE_CODE = re.compile(r"^\s*([A-Z0-9]{8})\s*$", re.M)


class WrongPassword(Exception):
    """Authelia refused the password, or keeps the account out for a while."""


class WrongCode(Exception):
    pass


class Unavailable(Exception):
    """For the log, not the user."""


@dataclass
class _Visit:
    """One sign-in to Authelia, with its cookies."""

    cookies: dict[str, str] = field(default_factory=dict)


@dataclass
class _Waiting:
    visit: _Visit
    account: str
    until: float


class SecondFactor:
    def __init__(self, settings: Settings, transport: Any = None, clock: Callable[[], float] = time.monotonic):
        self.base = settings.oidc_issuer.rstrip("/")
        self.ca_file = settings.oidc_ca_file
        self.notice = Path(settings.oidc_notice_file)
        self.transport = transport
        self.clock = clock
        self._waiting: dict[str, _Waiting] = {}
        self._one = asyncio.Lock()   # Authelia has one file for everyone's notices

    async def begin(self, key: str, account: str, password: str) -> tuple[str, str]:
        """A new secret and its otpauth:// address. It counts once `confirm` gets a code made with it. `key` names
        the browser session that may do that."""
        visit = await self._sign_in(account, password)
        await self._elevate(visit)
        ok, data = await self._ask(visit, "PUT", "/api/secondfactor/totp/register",
                                   {"algorithm": "SHA1", "length": 6, "period": 30})
        secret, uri = data.get("base32_secret"), data.get("otpauth_url")
        if not ok or not isinstance(secret, str) or not isinstance(uri, str):
            raise Unavailable("Authelia gave no secret")
        now = self.clock()
        self._waiting = {k: w for k, w in self._waiting.items() if w.until > now}
        while len(self._waiting) >= MAX_WAITING:
            del self._waiting[next(iter(self._waiting))]
        self._waiting[key] = _Waiting(visit, account, now + WAIT)
        return secret, uri

    async def confirm(self, key: str, account: str, code: str) -> bool:
        """Turns it on. False: there's nothing to confirm any more."""
        waiting = self._waiting.get(key)
        if waiting is None or waiting.until <= self.clock() or waiting.account != account:
            return False
        ok, _ = await self._ask(waiting.visit, "POST", "/api/secondfactor/totp/register", {"token": code})
        if not ok:
            raise WrongCode
        self._waiting.pop(key, None)
        await self._leave(waiting.visit)
        return True

    async def check(self, account: str, password: str, code: str) -> None:
        """Whether both are right now, for something that takes a code given recently (ADR 0039)."""
        visit = await self._sign_in(account, password)
        ok, _ = await self._ask(visit, "POST", "/api/secondfactor/totp", {"token": code})
        await self._leave(visit)
        if not ok:
            raise WrongCode

    async def remove(self, account: str, password: str, code: str) -> None:
        """Turns it off, with the password and a code: someone who only has the password can't."""
        visit = await self._sign_in(account, password)
        ok, _ = await self._ask(visit, "POST", "/api/secondfactor/totp", {"token": code})
        if not ok:
            raise WrongCode
        await self._elevate(visit)
        ok, _ = await self._ask(visit, "DELETE", "/api/secondfactor/totp")
        if not ok:
            raise Unavailable("Authelia didn't remove the second factor")
        await self._leave(visit)

    # --- Authelia's steps -----------------------------------------------------------------

    async def _sign_in(self, account: str, password: str) -> _Visit:
        visit = _Visit()
        ok, _ = await self._ask(visit, "POST", "/api/firstfactor",
                                {"username": account, "password": password, "keepMeLoggedIn": False})
        if not ok:
            raise WrongPassword
        return visit

    async def _elevate(self, visit: _Visit) -> None:
        async with self._one:
            for _ in range(2):   # another notice may have replaced ours; its code is no use to this visit
                ok, _ = await self._ask(visit, "POST", "/api/user/session/elevation", {})
                if not ok:
                    raise Unavailable("Authelia made no one-time code")
                try:
                    found = _NOTICE_CODE.search(self.notice.read_text(encoding="utf-8"))
                except OSError as e:
                    raise Unavailable(f"Authelia's notice can't be read: {e}") from None
                if found:
                    ok, _ = await self._ask(visit, "PUT", "/api/user/session/elevation", {"otc": found.group(1)})
                    if ok:
                        return
        raise Unavailable("Authelia's one-time code didn't work")

    async def _leave(self, visit: _Visit) -> None:
        try:
            await self._ask(visit, "POST", "/api/logout", {})
        except Unavailable:
            pass   # the visit ends by itself

    async def _ask(self, visit: _Visit, method: str, path: str, body: Any = None) -> tuple[bool, dict[str, Any]]:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in visit.cookies.items())} if visit.cookies else {}
        try:
            async with httpx.AsyncClient(transport=self.transport, verify=self.ca_file or True, timeout=10.0) as client:
                answer = await client.request(method, self.base + path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise Unavailable(f"{method} {path}: {type(e).__name__}: {e}") from None
        for line in answer.headers.get_list("set-cookie"):
            name, _, value = line.split(";", 1)[0].partition("=")
            visit.cookies[name.strip()] = value.strip()
        if answer.status_code == 429 or answer.status_code >= 500:
            raise Unavailable(f"{method} {path}: HTTP {answer.status_code}")
        try:
            reply = answer.json()
        except ValueError:
            raise Unavailable(f"{method} {path}: HTTP {answer.status_code}, not JSON") from None
        ok = answer.status_code == 200 and isinstance(reply, dict) and reply.get("status") == "OK"
        data = reply.get("data") if isinstance(reply, dict) else None
        return ok, data if isinstance(data, dict) else {}
