"""Agent authentication: HTTP Negotiate (Kerberos) as the PC's computer account (ADR 0006).

Agents run as LocalSystem, whose network identity is the computer account NAME$@REALM. The
server holds a keytab for its HTTP/ service principal and checks each request's ticket with
MIT Kerberos through python-gssapi. No per-PC secret exists: disabling the computer in AD
revokes it.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger(__name__)

_COMPUTER = re.compile(r"^([A-Za-z0-9-]{1,15})\$@(.+)$")


@dataclass(frozen=True)
class AuthResult:
    principal: str | None
    """The authenticated principal, or None when the client must (re)authenticate."""
    response_token: str | None = None
    """Base64 token for the final WWW-Authenticate header (mutual authentication)."""


class Authenticator(Protocol):
    def authenticate(self, authorization: str | None) -> AuthResult: ...


def computer_name(principal: str, realm: str) -> str | None:
    """`LAB1-PC07$@AD.EXAMPLE.ORG` -> `LAB1-PC07`. None for users and other realms."""
    m = _COMPUTER.match(principal)
    if not m or m.group(2).upper() != realm.upper():
        return None
    return m.group(1).upper()


class KerberosAuthenticator:
    def __init__(self, keytab: str):
        import gssapi  # imported here so tests and CLI commands don't need Kerberos libraries

        self._gssapi = gssapi
        self._creds = gssapi.Credentials(usage="accept", store={"keytab": f"FILE:{keytab}"})

    def authenticate(self, authorization: str | None) -> AuthResult:
        if not authorization or not authorization.lower().startswith("negotiate "):
            return AuthResult(None)
        try:
            token = base64.b64decode(authorization.split(" ", 1)[1].strip(), validate=True)
            ctx = self._gssapi.SecurityContext(creds=self._creds, usage="accept")
            out = ctx.step(token)
        except (binascii.Error, self._gssapi.exceptions.GSSError) as e:
            log.warning("Kerberos authentication failed: %s", e)
            return AuthResult(None)
        if not ctx.complete:
            log.warning("Kerberos authentication needs more than one round trip; not supported")
            return AuthResult(None)
        return AuthResult(str(ctx.initiator_name), base64.b64encode(out).decode() if out else None)
