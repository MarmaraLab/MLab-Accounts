"""Turning one's own second factor on and off from the dashboard (ADR 0026), and adding passkeys (ADR 0039).

Authelia keeps the secret and checks the codes. This server only does the steps of Authelia's own settings page
for the user, signed in to Authelia with the password they've just typed. Authelia first wants a one-time code
that it would send by e-mail; accounts here have no address, so it writes the code to a file that this server
reads. The password stands in for the e-mail: without it nothing here gets as far as that code.

The password, the secret and the codes are never logged, and are kept only until the request is done; the
half-finished sign-in to Authelia, until the first code comes or WAIT is over.

A passkey belongs to the address of the page it's made on, which is Authelia's. So the steps before are done here, and
our sign-in page does the rest with a ticket. Authelia makes the challenge and checks the answer; both only pass through.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2 as httpx

from mlab_pcs.config import Settings

WAIT = 600.0          # from the QR code to the first code; Authelia's own limit is the same
PASSKEY_WAIT = 240.0  # from the dialog to the passkey; Authelia forgets a visit after 5 idle minutes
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
    headers: dict[str, str] = field(default_factory=dict)   # which of its addresses it's at


@dataclass
class _Waiting:
    visit: _Visit
    account: str
    until: float


@dataclass
class NewPasskey:
    visit: _Visit
    account: str
    password_set: str    # AD's pwdLastSet, to notice another password by
    device: str          # the sign-in that asked for it
    name: str
    public: bool
    until: float


class SecondFactor:
    def __init__(self, settings: Settings, transport: Any = None, clock: Callable[[], float] = time.monotonic):
        self.base = settings.oidc_issuer.rstrip("/")
        self.ca_file = settings.oidc_ca_file
        self.public_issuer = settings.public_issuer.rstrip("/")
        self.notice = Path(settings.oidc_notice_file)
        self.transport = transport
        self.clock = clock
        self._waiting: dict[str, _Waiting] = {}
        self._passkeys: dict[str, NewPasskey] = {}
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

    # --- Passkeys -------------------------------------------------------------------------

    async def begin_passkey(self, account: str, password: str, code: str | None, password_set: str, device: str, name: str,
                            public: bool, known: set[str]) -> str:
        """A ticket for the sign-in page. code: from whoever has a second factor, as a passkey counts for both. known: the
        IDs of those they have; any other that Authelia still has was taken away without their password, and goes now."""
        visit = await self._sign_in(account, password, public)
        if code is not None and not (await self._ask(visit, "POST", "/api/secondfactor/totp", {"token": code}))[0]:
            await self._leave(visit)
            raise WrongCode
        await self._elevate(visit)
        for key in await self._keys(visit):
            if key.get("kid") not in known:
                await self._delete_key(visit, key)
        now = self.clock()
        self._passkeys = {t: p for t, p in self._passkeys.items() if p.until > now}
        while len(self._passkeys) >= MAX_WAITING:
            del self._passkeys[next(iter(self._passkeys))]
        ticket = secrets.token_urlsafe(32)
        self._passkeys[ticket] = NewPasskey(visit, account, password_set, device, name, public, now + PASSKEY_WAIT)
        return ticket

    def new_passkey(self, ticket: str) -> NewPasskey | None:
        new = self._passkeys.get(ticket)
        return new if new and new.until > self.clock() else None

    async def passkey_options(self, new: NewPasskey) -> dict[str, Any]:
        """What the browser needs to make one."""
        ok, data = await self._ask(new.visit, "PUT", "/api/secondfactor/webauthn/credential/register", {"description": new.name})
        if not ok or not isinstance(data.get("publicKey"), dict):
            raise Unavailable("Authelia made no passkey challenge")
        return data["publicKey"]

    async def finish_passkey(self, ticket: str, response: dict[str, Any]) -> str | None:
        """The new passkey's ID, or None if Authelia didn't take the browser's answer. The ticket is used up."""
        new = self._passkeys.pop(ticket)
        before = {key.get("kid") for key in await self._keys(new.visit)}
        ok, _ = await self._ask(new.visit, "POST", "/api/secondfactor/webauthn/credential/register", response, created=True)
        added = [key["kid"] for key in await self._keys(new.visit) if key.get("kid") not in before] if ok else []
        await self._leave(new.visit)
        return added[0] if added else None

    async def remove_passkey(self, account: str, password: str, public: bool, kid: str) -> None:
        visit = await self._sign_in(account, password, public)
        await self._elevate(visit)
        for key in await self._keys(visit):
            if key.get("kid") == kid:
                await self._delete_key(visit, key)
        await self._leave(visit)

    async def _keys(self, visit: _Visit) -> list[dict[str, Any]]:
        ok, data = await self._ask(visit, "GET", "/api/secondfactor/webauthn/credentials")
        if not ok:
            raise Unavailable("Authelia didn't list the passkeys")
        return [key for key in data.get("list", []) if isinstance(key, dict)]

    async def _delete_key(self, visit: _Visit, key: dict[str, Any]) -> None:
        if not (await self._ask(visit, "DELETE", f"/api/secondfactor/webauthn/credential/{int(key['id'])}"))[0]:
            raise Unavailable("Authelia didn't remove a passkey")

    # --- Authelia's steps -----------------------------------------------------------------

    async def _sign_in(self, account: str, password: str, public: bool = False) -> _Visit:
        # Authelia is asked at its inside address, and told the public one as the proxy in front of it does (Oidc._inside).
        visit = _Visit(headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": self.public_issuer.removeprefix("https://")}
                       if public else {})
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

    async def _ask(self, visit: _Visit, method: str, path: str, body: Any = None,
                   created: bool = False) -> tuple[bool, dict[str, Any]]:
        """Whether it worked, and the answer's data; a list comes under "list". created: it answers 201."""
        headers = visit.headers | ({"Cookie": "; ".join(f"{k}={v}" for k, v in visit.cookies.items())} if visit.cookies else {})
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
        ok = answer.status_code == (201 if created else 200) and isinstance(reply, dict) and reply.get("status") == "OK"
        data = reply.get("data") if isinstance(reply, dict) else None
        return ok, data if isinstance(data, dict) else {"list": data} if isinstance(data, list) else {}
