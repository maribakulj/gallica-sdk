"""Image payloads: identify the format and read the dimensions without decoding.

The gateway serves JPEG, PNG and WebP (``info.json`` lists ``webp`` and ``jpg`` as
preferred formats; precomputed thumbnails are PNG). A 200 response with an image
content type is not proof of an image: :func:`read_image_header` checks the
signature, the header that carries the dimensions, and the end of the stream.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Literal

ImageFormat = Literal["jpeg", "png", "webp", "gif"]

#: IIIF format extensions accepted by the SDK and the payload format each one names.
IIIF_FORMATS: dict[str, ImageFormat] = {"jpg": "jpeg", "png": "png", "webp": "webp", "gif": "gif"}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"


@dataclass(frozen=True, slots=True)
class ImageHeader:
    """What the bytes of an image say about themselves."""

    format: ImageFormat
    width: int
    height: int
    #: The stream ends where its format says it ends (JPEG ``EOI``, PNG ``IEND``,
    #: RIFF length for WebP, trailer for GIF): a truncated transfer is not complete.
    complete: bool


class ImageFormatError(ValueError):
    """The payload is not a readable image."""


def _jpeg(data: bytes) -> ImageHeader:
    index = 2
    size: tuple[int, int] | None = None
    while index + 4 <= len(data):
        if data[index] != 0xFF:
            raise ImageFormatError("JPEG marker expected")
        marker = data[index + 1]
        if marker == 0xFF:  # fill byte
            index += 1
            continue
        if marker == 0xD9:  # end of image
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # pragma: no mutate - standalone markers
            index += 2
            continue
        length = struct.unpack(">H", data[index + 2 : index + 4])[0]
        if length < 2:
            raise ImageFormatError("invalid JPEG segment length")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if index + 9 > len(data):
                break
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            size = (width, height)
        if marker == 0xDA:  # start of scan: entropy-coded data follows
            break
        index += 2 + length
    if size is None:
        raise ImageFormatError("JPEG without frame header")
    width, height = size
    complete = data.rstrip(b"\x00").endswith(b"\xff\xd9")
    return ImageHeader("jpeg", width, height, complete)


def _png(data: bytes) -> ImageHeader:
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise ImageFormatError("PNG without IHDR header")
    width, height = struct.unpack(">II", data[16:24])
    return ImageHeader("png", width, height, data.endswith(_PNG_END))


def _webp(data: bytes) -> ImageHeader:
    if len(data) < 30:
        raise ImageFormatError("WebP header truncated")
    declared = struct.unpack("<I", data[4:8])[0] + 8
    chunk = data[12:16]
    if chunk == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise ImageFormatError("WebP VP8 frame without start code")
        width, height = struct.unpack("<HH", data[26:30])  # pragma: no mutate
        width, height = width & 0x3FFF, height & 0x3FFF
    elif chunk == b"VP8L":
        if data[20] != 0x2F:
            raise ImageFormatError("WebP VP8L without signature")
        bits = int.from_bytes(data[21:25], "little")  # pragma: no mutate
        width, height = (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    elif chunk == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
    else:
        raise ImageFormatError("unknown WebP chunk")
    return ImageHeader("webp", width, height, len(data) >= declared)


def _gif(data: bytes) -> ImageHeader:
    if len(data) < 10:
        raise ImageFormatError("GIF header truncated")
    width, height = struct.unpack("<HH", data[6:10])
    return ImageHeader("gif", width, height, data.endswith(b"\x3b"))


def read_image_header(data: bytes) -> ImageHeader:
    """Identify ``data`` and read its dimensions; raise :class:`ImageFormatError`.

    Only the headers are read: the image is not decoded. Width and height must be
    positive.
    """
    if data[:3] == b"\xff\xd8\xff":
        header = _jpeg(data)
    elif data[:8] == _PNG_SIGNATURE:
        header = _png(data)
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        header = _webp(data)
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        header = _gif(data)
    else:
        raise ImageFormatError("not a JPEG, PNG, WebP or GIF image")
    if header.width < 1 or header.height < 1:
        raise ImageFormatError("image without dimensions")
    return header
