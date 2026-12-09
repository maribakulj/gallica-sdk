"""Smallest well-formed images for offline tests: headers and end marker only.

The SDK reads image headers without decoding (``gallica.formats.image``), so a
frame header followed by the end-of-image marker is enough to stand for a JPEG.
"""

from __future__ import annotations

import struct


def jpeg(width: int, height: int) -> bytes:
    """Return a JPEG made of SOI, a baseline frame header and EOI."""
    frame = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    return b"\xff\xd8" + b"\xff\xc0" + struct.pack(">H", len(frame) + 2) + frame + b"\xff\xd9"


def png(width: int, height: int) -> bytes:
    """Return a PNG made of its signature, an IHDR chunk and IEND."""
    ihdr = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + b"IHDR"
        + ihdr
        + b"\x00\x00\x00\x00"
        + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )
