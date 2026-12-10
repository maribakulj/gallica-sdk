"""Plain text is checked and decoded without silent replacement (``gallica.formats.text``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gallica.formats.text import TextFormatError, decode_text, media_type

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"


def test_real_view_text_is_utf8_without_declared_charset() -> None:
    decoded = decode_text((FIXTURES / "text_view.txt").read_bytes(), "text/plain")
    assert "ÉTRETAT" in decoded.text
    assert (decoded.encoding, decoded.declared) == ("utf-8", False)


def test_declared_charset_is_applied_strictly() -> None:
    decoded = decode_text("Été".encode("latin-1"), "text/plain; charset=ISO-8859-1")
    assert (decoded.text, decoded.encoding, decoded.declared) == ("Été", "iso-8859-1", True)
    with pytest.raises(TextFormatError, match="not valid utf-8"):
        decode_text("Été".encode("latin-1"), "text/plain;charset=UTF-8")
    with pytest.raises(TextFormatError, match="unknown charset"):
        decode_text(b"x", "text/plain; charset=klingon")


def test_undeclared_text_falls_back_to_windows_1252_then_latin1() -> None:
    assert decode_text("œuvre — Été".encode("windows-1252"), None).encoding == "windows-1252"
    assert decode_text(b"\x81", None).encoding == "iso-8859-1"


def test_markup_lines_of_the_gateway_are_text() -> None:
    assert decode_text(b"<br/>ligne<br/>", "text/plain").text == "<br/>ligne<br/>"
    assert decode_text(b"<escape><br/></escape>", "text/plain").encoding == "utf-8"
    assert decode_text(b"a < b et c > d", "text/plain").text == "a < b et c > d"


@pytest.mark.parametrize(
    ("body", "content_type", "reason"),
    [
        (b'{"error": "x"}', "text/plain", "JSON"),
        (b"[1, 2]", None, "JSON"),
        (b'<?xml version="1.0"?><error/>', "text/plain", "XML"),
        (b"<error>Oops</error>", None, "XML"),
        (b"<!DOCTYPE html><p>x</p>", "text/plain", "HTML"),
        (b"<body>x</body>", None, "HTML"),
        (b"x", "text/html; charset=UTF-8", "HTML"),
        (b"x", "application/json", "content type"),
    ],
)
def test_error_bodies_are_not_text(body: bytes, content_type: str | None, reason: str) -> None:
    with pytest.raises(TextFormatError, match=reason):
        decode_text(body, content_type)


def test_media_type() -> None:
    assert media_type('Text/Plain; Charset="UTF-8"') == ("text/plain", "utf-8")
    assert media_type("") == ("", None)
