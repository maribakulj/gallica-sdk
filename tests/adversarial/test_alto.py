"""ALTO: well-formed XML whose root is called ``alto`` is not enough."""

from __future__ import annotations

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, known_defect, respond

ALTO = fixture("alto_prod.xml")
IIIF_ALTO = fixture("iiif_alto.xml")


def test_control_real_alto_is_accepted() -> None:
    assert client(respond(ALTO, "text/xml")).document(DOC).page(VIEW).alto()


def test_control_real_iiif_alto_is_accepted() -> None:
    gallica = client(respond(IIIF_ALTO, "application/xml;charset=ISO-8859-1"))
    assert gallica.document(DOC).page(VIEW).iiif_alto()


@known_defect("C3: an empty ALTO is accepted")
def test_empty_alto_is_rejected() -> None:
    with pytest.raises(GallicaResponseError):
        client(respond(b"<alto/>", "text/xml")).document(DOC).page(VIEW).alto()


@known_defect("C3: the namespace is not checked")
def test_unknown_namespace_is_rejected() -> None:
    body = ALTO.replace(b"http://bibnum.bnf.fr/ns/alto_prod", b"http://example.org/not-alto", 2)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


@known_defect("C1: the view of the ALTO is not checked")
def test_alto_of_another_view_is_rejected() -> None:
    body = ALTO.replace(b"00000010.tif", b"00000011.tif").replace(b"PAG_00000010", b"PAG_00000011")
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


@known_defect("C1: the document of the ALTO is not checked")
def test_alto_of_another_document_is_rejected() -> None:
    body = ALTO.replace(b'ID="alto.5738219"', b'ID="alto.1234567"')
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()


@known_defect("C3: word geometry is not checked")
def test_word_outside_the_page_is_rejected() -> None:
    body = ALTO.replace(b'HPOS="', b'HPOS="99999', 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).page(VIEW).alto()
