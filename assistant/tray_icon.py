# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The orb's icon for the menu bar, drawn when the orb is built (orb_build.py):
a ring, a star of four points in it, and a small moon. The orb, as much of it
as fits in eighteen dots, and the same twice the size for a sharp screen.

macOS gives such an icon its color, so there's only black and how solid it is.
Drawn here and not kept as pictures, there's no file in the code whose insides
have to be taken on trust.
"""
from __future__ import annotations

import math
import struct
import zlib

SIZES = {f"trayTemplate{scale}.png": size for scale, size in {"": 18, "@2x": 36}.items()}      # macOS's names for the two
FINE = 8                                      # each dot is this many across, for a smooth edge


def inside(x: float, y: float) -> bool:
    """Whether the drawing covers this spot; it's 18 wide and high, and 0, 0 is its middle."""
    r = math.hypot(x, y)
    moon = math.hypot(x - 5.0, y + 5.0)
    if moon <= 1.6:
        return True
    if 6.3 <= r <= 7.7 and moon > 2.7:        # a gap round the moon, so the two stay apart
        return True
    return math.sqrt(abs(x)) + math.sqrt(abs(y)) <= math.sqrt(4.6)       # the star


def packed(size: int, kind: int, rows: bytes, squeeze: int = 0) -> bytes:
    """A square picture file from its dots: `kind` is PNG's own number for what a dot is made of."""
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, kind, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, squeeze)) + chunk(b"IEND", b""))


def png(size: int) -> bytes:
    def solid(col: int, row: int) -> int:
        spots = [((n + 0.5) / FINE) for n in range(FINE)]
        hit = sum(inside((col + a) * 18 / size - 9, (row + b) * 18 / size - 9) for a in spots for b in spots)
        return round(255 * hit / FINE ** 2)

    # Not squeezed, so it's the same on any Mac.
    return packed(size, 4, b"".join(b"\0" + b"".join(bytes((0, solid(col, row))) for col in range(size)) for row in range(size)))


def drawn() -> dict[str, bytes]:
    return {name: png(size) for name, size in SIZES.items()}
