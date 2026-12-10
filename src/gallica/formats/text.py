"""Plain text (``texteBrut``): refuse error bodies, decode without guessing silently.

A 200 response is not proof of OCR text: a JSON or XML error body, or an HTML page,
must never be returned as text. Decoding never inserts replacement characters:
the declared charset is applied strictly; without one, UTF-8 is tried first, then
Windows-1252, then ISO-8859-1, and the encoding used is returned.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from ._json import load_json

#: Markup the gateway itself puts in plain text: line breaks.
_TEXT_MARKUP_ROOTS = frozenset({"br", "escape"})


class TextFormatError(ValueError):
    """The payload is not plain OCR text."""


@dataclass(frozen=True, slots=True)
class DecodedText:
    text: str
    #: Encoding actually used to decode the bytes.
    encoding: str
    #: Whether that encoding was declared by the response (``charset``).
    declared: bool


def media_type(content_type: str) -> tuple[str, str | None]:
    """Split a Content-Type header into its lowercase media type and charset."""
    parts = [part.strip() for part in content_type.split(";")]
    charset = None
    for part in parts[1:]:
        name, _, value = part.partition("=")  # pragma: no mutate
        if name.strip().lower() == "charset" and value.strip():
            charset = value.strip().strip('"').lower()
    return parts[0].lower(), charset


def _is_json(stripped: bytes) -> bool:
    if stripped[:1] not in (b"{", b"["):
        return False
    try:
        load_json(stripped)
    except ValueError:
        return False
    return True


def _is_xml_document(stripped: bytes) -> bool:
    if stripped.startswith(b"<?xml"):
        return True
    if not stripped.startswith(b"<"):
        return False
    try:
        root = ET.fromstring(stripped)
    except (ET.ParseError, LookupError, ValueError):
        return False
    return root.tag.rsplit("}", 1)[-1].lower() not in _TEXT_MARKUP_ROOTS  # pragma: no mutate


def _is_html(stripped: bytes) -> bool:
    prefix = stripped[:64].lower()  # pragma: no mutate
    return prefix.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


def decode_text(content: bytes, content_type: str | None) -> DecodedText:
    """Check that ``content`` is plain text and decode it; raise :class:`TextFormatError`."""
    kind, charset = media_type(content_type or "")  # pragma: no mutate
    if kind in ("text/html", "application/xhtml+xml"):
        raise TextFormatError("HTML page instead of text")
    if content_type and kind != "text/plain":
        raise TextFormatError(f"content type {kind!r} instead of text/plain")
    stripped = content.lstrip()
    if _is_html(stripped):
        raise TextFormatError("HTML page instead of text")
    if _is_json(stripped):
        raise TextFormatError("JSON body instead of text")
    if _is_xml_document(stripped):
        raise TextFormatError("XML document instead of text")
    if charset is not None:
        try:
            return DecodedText(content.decode(charset), charset, True)
        except LookupError as exc:
            raise TextFormatError(f"unknown charset {charset!r}") from exc
        except UnicodeDecodeError as exc:
            raise TextFormatError(f"text is not valid {charset}") from exc
    for encoding in ("utf-8", "windows-1252", "iso-8859-1"):
        try:
            return DecodedText(content.decode(encoding), encoding, False)
        except UnicodeDecodeError:
            continue
    raise AssertionError("unreachable: ISO-8859-1 decodes any byte")  # pragma: no cover, no mutate
