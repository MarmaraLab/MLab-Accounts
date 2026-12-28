"""Profile photos (ADR 0026): what's accepted as one.

The dashboard makes a small square JPEG in the browser. What's kept is the picture alone: anything else in the
file, such as where a camera says it was taken, is left out here too.
"""

from __future__ import annotations

MAX_BYTES = 150_000
MAX_SIDE = 512

_SIZES = {0xC0, 0xC1, 0xC2}                   # frame headers: baseline, extended, progressive
_NEEDED = _SIZES | {0xC4, 0xDB, 0xDD, 0xE0}   # tables and the JFIF header


def cleaned(data: bytes, max_bytes: int = MAX_BYTES, max_side: int = MAX_SIDE) -> bytes | None:
    """A JPEG of at most max_side x max_side, without EXIF, profiles and comments. None if it isn't one."""
    if len(data) > max_bytes or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        return None
    kept, at, sized = bytearray(data[:2]), 2, False
    while at + 4 <= len(data) and data[at] == 0xFF:
        kind, length = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
        if kind == 0xDA:        # the picture itself, up to the end
            return bytes(kept + data[at:]) if sized else None
        end = at + 2 + length
        if length < 2 or end > len(data):
            return None
        if kind in _SIZES:
            height, width = int.from_bytes(data[at + 5:at + 7], "big"), int.from_bytes(data[at + 7:at + 9], "big")
            if length < 8 or not (0 < width <= max_side and 0 < height <= max_side):
                return None
            sized = True
        if kind in _NEEDED:
            kept += data[at:end]
        elif not (0xE1 <= kind <= 0xEF or kind == 0xFE):
            return None
        at = end
    return None
