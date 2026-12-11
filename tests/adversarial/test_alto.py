"""ALTO: well-formed XML whose root is called ``alto`` is not enough."""

from __future__ import annotations

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, respond

ALTO = fixture("alto_prod.xml")
IIIF_ALTO = fixture("iiif_alto.xml")


def test_control_real_alto_is_accepted() -> None:
    assert client(respond(ALTO, "text/xml")).document(DOC).page(VIEW).alto()


def test_control_real_iiif_alto_is_accepted() -> None:
    gallica = client(respond(IIIF_ALTO, "application/xml;charset=ISO-8859-1"))
    assert gallica.document(DOC).page(VIEW).iiif_alto()


def test_empty_alto_is_rejected() -> None:
    with pytest.raises(GallicaResponseError):
        client(respond(b"<alto/>", "text/xml")).document(DOC).page(VIEW).alto()


def test_unknown_namespace_is_rejected() -> None:
    body = ALTO.replace(b"http://bibnum.bnf.fr/ns/alto_prod", b"http://example.org/not-alto", 2)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


@pytest.mark.parametrize("name", [b"00000010.tif", b"PAG_00000010"])
def test_alto_of_another_view_is_rejected(name: bytes) -> None:
    """Either name of the view is enough to refuse the page."""
    assert name in ALTO
    body = ALTO.replace(name, name.replace(b"10", b"11"))
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


def test_alto_of_another_document_is_rejected() -> None:
    body = ALTO.replace(b'ID="alto.5738219"', b'ID="alto.1234567"')
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


def test_word_outside_the_page_is_rejected() -> None:
    body = ALTO.replace(b'HPOS="', b'HPOS="99999', 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


@pytest.mark.parametrize(
    ("old", "new"), [(b'HPOS="', b'HPOS="99999'), (b'ID="alto.5738219"', b'ID="alto.1234567"')]
)
def test_a_refused_alto_can_still_be_read(old: bytes, new: bytes) -> None:
    body = ALTO.replace(old, new, 1)
    with pytest.raises(GallicaResponseError) as raised:
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()
    assert raised.value.content == body
