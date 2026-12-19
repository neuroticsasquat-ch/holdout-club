"""Render the PNG app icons (green tile, gold star) with no dependencies."""

import struct
import sys
import zlib
from pathlib import Path

STAR = [
    (256, 96),
    (297, 206),
    (414, 210),
    (322, 282),
    (354, 396),
    (256, 330),
    (158, 396),
    (190, 282),
    (98, 210),
    (215, 206),
]
BG, FG = (0x1F, 0x51, 0x30), (0xF2, 0xC1, 0x4E)


def inside(x, y, poly):
    c = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def png(size, path):
    k = 512 / size
    rows = b""
    for py in range(size):
        row = bytearray(b"\x00")
        for px in range(size):
            row += bytes(FG if inside((px + 0.5) * k, (py + 0.5) * k, STAR) else BG)
        rows += bytes(row)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )
    Path(path).write_bytes(data)


out = Path(sys.argv[1] if len(sys.argv) > 1 else "app/static")
for s in (192, 512):
    png(s, out / f"icon-{s}.png")
