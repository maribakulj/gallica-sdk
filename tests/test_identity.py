"""Identity checks compare the identifiers a response carries with the request."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fake_alto import alto

from gallica import Gallica, GallicaIdentityError, Transport
from gallica.identity import (
    IdentityScope,
    IdentityStatus,
    alto_identity,
    ark_number,
    content_search_identity,
    image_info_identity,
    issues_identity,
    manifest_identity,
    pagination_identity,
    record_identity,
    weakest,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"
V, P, U, C = (
    IdentityStatus.VERIFIED,
    IdentityStatus.PARTIAL,
    IdentityStatus.UNVERIFIABLE,
    IdentityStatus.CONTRADICTED,
)


@pytest.mark.parametrize(
    ("ark", "number"),
    [
        ("bpt6k5738219s", "5738219"),
        ("btv1b8427279v", "8427279"),
        ("bpt6k2692367", "269236"),
        ("cb344551004", None),
        ("bpt6k1", None),
    ],
)
def test_ark_number(ark: str, number: str | None) -> None:
    assert ark_number(ark) == number


def test_record() -> None:
    header = "oai:bnf.fr:gallica/ark:/12148/bpt6k5738219s"
    assert record_identity(header, ("bpt6k5738219s",), "bpt6k5738219s").status is V
    assert record_identity(None, (), "bpt6k5738219s").status is U
    assert record_identity(header, (), "bpt6k1234567x").status is C
    assert record_identity(None, ("bpt6k1",), "bpt6k5738219s").status is C


def test_pagination() -> None:
    assert pagination_identity("bpt6k5738219s", "bpt6k5738219s").status is V
    assert pagination_identity("bpt6k1", "bpt6k5738219s").status is C
    assert pagination_identity(None, "bpt6k5738219s").status is U
    assert pagination_identity("NUMM-5738219", "bpt6k5738219s").status is P
    assert pagination_identity("NUMM-1", "bpt6k5738219s").status is C
    assert pagination_identity("NUMM-1", "cb344551004").status is U


def test_image_info() -> None:
    base = "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/ark:/12148/bpt6k5738219s"
    assert image_info_identity(f"{base}/f10", "bpt6k5738219s", 10).status is V
    assert image_info_identity(f"{base}/f11", "bpt6k5738219s", 10).status is C
    assert image_info_identity("https://example.test/x", "bpt6k5738219s", 10).status is U
    assert image_info_identity(None, "bpt6k5738219s", 10).status is U


def test_manifest() -> None:
    base = "https://openapi.bnf.fr/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148"
    canvases = (f"{base}/btv1b8427279v/f1/canvas",)
    assert (
        manifest_identity(f"{base}/btv1b8427279v/manifest.json", canvases, "btv1b8427279v").status
        is V
    )
    assert manifest_identity(f"{base}/btv1b8427279v/manifest.json", canvases, "bpt6k1").status is C
    other = (f"{base}/bpt6k1/f1/canvas",)
    assert (
        manifest_identity(f"{base}/btv1b8427279v/manifest.json", other, "btv1b8427279v").status is C
    )
    assert manifest_identity("https://example.test/m", (), "btv1b8427279v").status is U


def test_issues() -> None:
    assert issues_identity("cb344551004/date", "1840", "cb344551004", 1840).status is V
    assert issues_identity("cb344551004/date", "1841", "cb344551004", 1840).status is C
    assert issues_identity("cb1/date", None, "cb344551004", None).status is C
    assert issues_identity(None, None, "cb344551004", 1840).status is U


def test_alto_never_uses_physical_image_number() -> None:
    page = alto_identity("alto.5738219", "00000010.tif", "PAG_00000010", "bpt6k5738219s", 10)
    assert page.status is P and len(page.signals) == 3
    assert page.scopes == (IdentityScope.DOCUMENT_NUMBER, IdentityScope.PART)
    assert alto_identity("alto.5738219", "00000011.tif", None, "bpt6k5738219s", 10).status is C
    assert alto_identity("alto.1", None, None, "bpt6k5738219s", 10).status is C
    # Numbers padded with zeros, seen in December 2026 in two documents of the bench.
    padded = alto_identity("alto.081426", "00000028.tif", "PAG_28", "bpt6k81426n", 28)
    assert padded.status is P and IdentityScope.DOCUMENT_NUMBER in padded.scopes
    assert alto_identity("alto.0264267", None, None, "bpt6k2642678", 2).status is P
    assert alto_identity("alto.0814260", None, None, "bpt6k81426n", 28).status is C
    assert alto_identity(None, None, None, "bpt6k5738219s", 10).status is U
    # An ARK whose numeric part cannot be read: the document part is not compared.
    assert alto_identity("alto.1", "00000010.tif", None, "cb344551004", 10).status is P


def test_content_search() -> None:
    assert content_search_identity(("PAG_10", "PAG_10"), 10).scopes == (IdentityScope.PART,)
    assert content_search_identity(("PAG_10", "PAG_11"), 10).status is C
    assert content_search_identity((None,), 10).status is U


def _client(body: bytes, *, strict: bool = False) -> Gallica:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"Content-Type": "text/xml"})

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)), intervals={})
    return Gallica(transport=transport, strict=strict)


def test_real_responses_are_verified() -> None:
    oai = (FIXTURES / "oairecord.xml").read_bytes()
    assert _client(oai).document("bpt6k5738219s").metadata().identity.status is V  # type: ignore[union-attr]
    pagination = (FIXTURES / "pagination.xml").read_bytes()
    assert _client(pagination).document("bpt6k5738219s").pagination().identity.status is V  # type: ignore[union-attr]


def test_contradiction_raises_with_evidence() -> None:
    with pytest.raises(GallicaIdentityError, match="another resource") as raised:
        _client(alto(11, "5738219")).document("bpt6k5738219s").page(10).alto()
    assert raised.value.evidence.status is C  # type: ignore[attr-defined]


def test_strict_mode_refuses_what_cannot_be_verified() -> None:
    assert _client(alto(10)).document("cb344551004").page(10).alto()
    page = b"<livre><structure><nbVueImages>1</nbVueImages></structure></livre>"
    assert _client(page).document("bpt6k5738219s").pagination().identity.status is U  # type: ignore[union-attr]
    with pytest.raises(GallicaIdentityError, match="strict mode"):
        _client(page, strict=True).document("bpt6k5738219s").pagination()


def test_strict_must_be_a_boolean() -> None:
    with pytest.raises(TypeError):
        Gallica(strict="yes")  # type: ignore[arg-type]


def test_marks_shared_with_another_document_do_not_verify() -> None:
    # Same number, another prefix: the ALTO cannot tell the two documents apart.
    other = alto_identity("alto.5738219", "00000010.tif", "PAG_00000010", "btv1b5738219z", 10)
    assert other.status is P
    # Every view 10 of every document is PAG_00000010.
    assert alto_identity(None, None, "PAG_00000010", "bpt6k5738219s", 10).scopes == (
        IdentityScope.PART,
    )


def test_the_part_asked_must_be_named_to_verify() -> None:
    assert issues_identity("cb344551004/date", None, "cb344551004", 1840).status is P
    assert issues_identity("cb344551004/date", None, "cb344551004", None).status is V


def test_weakest() -> None:
    assert weakest((V, P)) is P and weakest((U, P, V)) is U and weakest((V, C)) is C
    assert weakest(()) is U
