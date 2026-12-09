"""Image headers are read without decoding (``gallica.formats.image``)."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from fake_images import jpeg, png

from gallica.formats.image import ImageFormatError, read_image_header

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"


def _summary(data: bytes) -> tuple[str, int, int]:
    header = read_image_header(data)
    return header.format, header.width, header.height


def test_real_iiif_jpeg() -> None:
    header = read_image_header((FIXTURES / "iiif_image.jpg").read_bytes())
    assert (header.format, header.width, header.height, header.complete) == ("jpeg", 200, 336, True)


def test_real_precomputed_image() -> None:
    header = read_image_header((FIXTURES / "precomputed_thumbnail.jpg").read_bytes())
    assert header.complete and header.width > 0 and header.height > 0


def test_minimal_jpeg_and_png() -> None:
    assert _summary(jpeg(1252, 2103)) == ("jpeg", 1252, 2103)
    assert _summary(png(114, 192)) == ("png", 114, 192)


def test_truncated_streams_are_incomplete() -> None:
    assert not read_image_header(jpeg(10, 10)[:-2]).complete
    assert not read_image_header(png(10, 10)[:-12]).complete


def _webp(chunk: bytes, payload: bytes, size: int | None = None) -> bytes:
    body = b"WEBP" + chunk + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", size if size is not None else len(body)) + body


def test_webp_lossy_lossless_and_extended() -> None:
    lossy = b"\x00" * 3 + b"\x9d\x01\x2a" + struct.pack("<HH", 640, 480) + b"\x00" * 4
    assert _summary(_webp(b"VP8 ", lossy)) == ("webp", 640, 480)
    bits = (640 - 1) | ((480 - 1) << 14)
    lossless = b"\x2f" + bits.to_bytes(4, "little") + b"\x00" * 6
    assert _summary(_webp(b"VP8L", lossless)) == ("webp", 640, 480)
    extended = b"\x00" * 4 + (639).to_bytes(3, "little") + (479).to_bytes(3, "little")
    assert _summary(_webp(b"VP8X", extended)) == ("webp", 640, 480)
    assert not read_image_header(_webp(b"VP8X", extended, size=10_000)).complete


def test_gif() -> None:
    data = b"GIF89a" + struct.pack("<HH", 32, 16) + b"\x00" * 10 + b"\x3b"
    assert _summary(data) == ("gif", 32, 16) and read_image_header(data).complete


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"Internal server error",
        b'{"error": "x"}',
        b"\xff\xd8\xffpayload",
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 8,
        jpeg(0, 10),
        png(10, 0),
        b"RIFF\x00\x00\x00\x00WEBPVP8 ",
        _webp(b"ABCD", b"\x00" * 12),
    ],
)
def test_not_an_image(data: bytes) -> None:
    with pytest.raises(ImageFormatError):
        read_image_header(data)
