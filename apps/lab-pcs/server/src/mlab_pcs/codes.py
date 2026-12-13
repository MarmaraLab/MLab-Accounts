"""The offline classroom code (ADR 0005): TOTP with a long step, behind a fixed prefix.

TOTP for time t is HOTP with counter t // step (RFC 6238). The code is computed that way, as the
agent does with Otp.NET, because pyotp's TOTP class refuses periods over 120 s: NIST's limit for
login second factors. This is a different thing, a code a teacher reads out to a room, and ADR
0005 accepts that it stays valid for its whole step. Both test suites check the same vectors.
"""

from __future__ import annotations

import time

import pyotp
import pyotp.utils


def new_secret() -> str:
    """A fresh room secret: 32 base32 characters, 160 bits (RFC 4226's recommended length)."""
    return pyotp.random_base32(length=32)


def current(secret: str, step: int, digits: int, prefix: str, at: float | None = None) -> tuple[str, int]:
    """The code to type right now, and the seconds until it changes."""
    t = int(time.time() if at is None else at)
    return prefix + pyotp.HOTP(secret, digits=digits).at(t // step), step - t % step


def provisioning_uri(secret: str, room: str, issuer: str, step: int, digits: int, prefix: str) -> str:
    """The otpauth://totp URI a teacher's authenticator app scans. The label reminds them of the prefix."""
    label = f"{room} ({prefix}+kod)" if prefix else room
    return pyotp.utils.build_uri(secret, label, issuer=issuer, digits=digits, period=step)
