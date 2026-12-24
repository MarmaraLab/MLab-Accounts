"""Changing one's own password from the sign-in page and the dashboard (ADR 0024).

It's done as the user, with their current password, over Kerberos' password-change service: the only
sign-in AD still allows with a temporary password. This server's own rights aren't used, so it can't
change anybody's password by itself. Neither password is kept or logged.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol

MIN_LENGTH = 8      # the domain's only rules (deploy/images/dc/domain.py): 8 characters, and a new one
MAX_LENGTH = 128
# As Authelia's (deploy/lib/config.sh), so this isn't the easier door to guess at.
TRIES, WITHIN, BLOCK = 5, 120.0, 600.0
MAX_ACCOUNTS = 10_000

# MIT krb5's error codes.
_WRONG = {-1765328360,   # KDC_ERR_PREAUTH_FAILED
          -1765328353,   # KRB_AP_ERR_BAD_INTEGRITY
          -1765328378,   # KDC_ERR_C_PRINCIPAL_UNKNOWN
          -1765328366}   # KDC_ERR_CLIENT_REVOKED: disabled


class WrongPassword(Exception):
    pass


class Refused(Exception):
    """The domain doesn't take the new password."""


class Unavailable(Exception):
    """For the log, not the user."""


class Passwords(Protocol):
    def check(self, account: str, password: str) -> Any:
        """What `change` needs, if the password is right, a temporary one too. Else WrongPassword."""

    def change(self, ticket: Any, new: str) -> None: ...


class KerberosPasswords:
    def __init__(self, realm: str):
        self.realm = realm

    def check(self, account: str, password: str) -> Any:
        import krb5

        try:
            ctx = krb5.init_context()
            who = krb5.parse_name_flags(ctx, f"{account}@{self.realm}".encode())
            options = krb5.get_init_creds_opt_alloc(ctx)
            # A ticket for this service only, which AD gives to an account that must change its password.
            creds = krb5.get_init_creds_password(ctx, who, options, password.encode(), in_tkt_service=b"kadmin/changepw")
        except krb5.Krb5Error as e:
            if e.err_code in _WRONG:
                raise WrongPassword from None
            raise Unavailable(f"Kerberos: {e}") from None
        return ctx, creds

    def change(self, ticket: Any, new: str) -> None:
        import krb5

        ctx, creds = ticket
        try:
            result = krb5.set_password(ctx, creds, new.encode())
        except krb5.Krb5Error as e:
            raise Unavailable(f"password change: {e}") from None
        if result.result_code == 0:
            return
        if result.result_code == 4:   # KRB5_KPASSWD_SOFTERROR: the domain's rules
            raise Refused
        raise Unavailable(f"password change: result {result.result_code}")


class Limiter:
    """Wrong passwords per account: 5 in 2 minutes block it here for 10 minutes."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._tries: dict[str, deque[float]] = {}
        self._blocked: dict[str, float] = {}

    def attempt(self, account: str) -> bool:
        """Counts a try before the password is checked, so that many sent at once don't all get one.
        False: the account is blocked."""
        key, now = account.casefold(), self._clock()
        with self._lock:
            if self._blocked.get(key, 0.0) > now:
                return False
            tries = self._tries.setdefault(key, deque())
            tries.append(now)
            while tries[0] < now - WITHIN:
                tries.popleft()
            if len(tries) >= TRIES:   # right() lifts it if this one is right
                self._blocked[key] = now + BLOCK
                del self._tries[key]
            if len(self._tries) + len(self._blocked) > MAX_ACCOUNTS:
                self._tries = {k: t for k, t in self._tries.items() if t[-1] >= now - WITHIN}
                self._blocked = {k: until for k, until in self._blocked.items() if until > now}
            return True

    def right(self, account: str) -> None:
        with self._lock:
            self._tries.pop(account.casefold(), None)
            self._blocked.pop(account.casefold(), None)
