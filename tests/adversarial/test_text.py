"""Plain text: an error body must never become OCR text."""

from __future__ import annotations

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, known_defect, respond


def test_control_real_view_text_is_accepted() -> None:
    gallica = client(respond(fixture("text_view.txt"), "text/plain;charset=UTF-8"))
    assert "TRETAT" in gallica.document(DOC).page(VIEW).text()


@known_defect("C4: a JSON error is returned as text")
def test_json_error_is_rejected() -> None:
    body = b'{"error": "Service temporarily unavailable"}'
    with pytest.raises(GallicaResponseError):
        client(respond(body, "application/json")).document(DOC).page(VIEW).text()


@known_defect("C4: an XML error is returned as text")
def test_xml_error_is_rejected() -> None:
    body = b'<?xml version="1.0"?><error>Oops</error>'
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).text()


@known_defect("C4: the HTML content type is ignored")
def test_html_content_type_is_rejected() -> None:
    body = b"<div class='error'>Erreur</div>"
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/html")).document(DOC).page(VIEW).text()


@known_defect("C4: undeclared Latin-1 is not decoded explicitly")
def test_undeclared_latin1_is_decoded_without_replacement() -> None:
    body = "Été à Étretat".encode("latin-1")
    assert client(respond(body, "text/plain")).document(DOC).page(VIEW).text() == "Été à Étretat"
