"""A Veyon key pair for each room (ADR 0006): the room's lab PCs trust its public half, and the
room's teacher PC gets the private half, so a teacher PC controls its own room only. A leaked key
opens one room, and `mlab-pcs rooms veyon-key <room>` replaces it everywhere at the next check-in."""

from __future__ import annotations

from functools import lru_cache

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

KEY_BITS = 4096  # what `veyon-cli authkeys create` makes
PREFIX = "room-"


def key_name(room: str) -> str:
    """Veyon's name for a room's key. Room names are lowercase letters, digits and -, which Veyon
    accepts; keys in MLAB_PCS_VEYON_KEYS_DIR may not start with this prefix."""
    return PREFIX + room


def new_private_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_BITS)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")


@lru_cache(maxsize=256)
def public_key(private_pem: str) -> str:
    """The public half, as Veyon exports it (`-----BEGIN PUBLIC KEY-----`)."""
    key = serialization.load_pem_private_key(private_pem.encode("ascii"), password=None)
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
