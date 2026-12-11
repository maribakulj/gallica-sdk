"""A value and the response it comes from: what a citation or a replay needs."""

from __future__ import annotations

import hashlib
import json

import httpx
import pytest
from gateway_replay import FIXTURES, Replay

from gallica import (
    Gallica,
    GallicaIdentityError,
    GallicaNoOcrError,
    GallicaNotFoundError,
    GallicaServerError,
    IdentityScope,
    IdentityStatus,
    Transport,
)

DOC = "bpt6k5738219s"
MANIFEST_DOC = "btv1b8427279v"


def _gallica(handler: object, *, strict: bool = False) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    return Gallica(transport=Transport(client=client, intervals={}, retries=0), strict=strict)


def test_alto_keeps_the_bytes_as_received() -> None:
    received = (FIXTURES / "alto_prod.xml").read_bytes()
    with _gallica(Replay()) as gallica:
        result = gallica.document(DOC).page(10).fetch_alto()
        assert result.value == gallica.document(DOC).page(10).alto()
    assert result.content == received
    assert result.sha256 == hashlib.sha256(received).hexdigest()
    # The service declares ISO-8859-1 for UTF-8 content: the value differs, and says so.
    assert result.value.xml != received and result.transformation == "xml-declaration-utf-8"
    assert result.identity.status is IdentityStatus.PARTIAL
    assert result.identity.scopes == (IdentityScope.DOCUMENT_NUMBER, IdentityScope.PART)
    assert result.url.startswith("https://openapi.bnf.fr/") and "Deb=10" in result.url
    assert result.retrieved_at.endswith("Z")


def test_text_says_how_it_was_decoded() -> None:
    with _gallica(Replay()) as gallica:
        result = gallica.document(DOC).page(10).fetch_text()
    assert result.content == (FIXTURES / "text_view.txt").read_bytes()
    assert result.encoding == "utf-8" and result.transformation == "plain-text"
    assert result.identity.status is IdentityStatus.UNVERIFIABLE


def test_a_guessed_encoding_is_visible() -> None:
    latin = "Étretat".encode("windows-1252")
    plain = {"Content-Type": "text/plain"}
    with _gallica(lambda _: httpx.Response(200, content=latin, headers=plain)) as gallica:
        result = gallica.document(DOC).page(1).fetch_text()
    assert result.value == "Étretat"
    assert (result.encoding, result.encoding_declared) == ("windows-1252", False)


def test_notice_pagination_and_manifest_keep_their_response() -> None:
    with _gallica(Replay()) as gallica:
        document = gallica.document(DOC)
        for result, name in (
            (document.fetch_metadata(), "oairecord.xml"),
            (document.fetch_pagination(), "pagination.xml"),
        ):
            assert result.content == (FIXTURES / name).read_bytes()
            assert result.identity.verified and result.identity == result.value.identity  # type: ignore[attr-defined]
        manifest = gallica.document(MANIFEST_DOC).fetch_iiif_manifest()
    assert json.loads(manifest.content) and manifest.identity.verified


def test_image_gives_its_address() -> None:
    with _gallica(Replay()) as gallica:
        result = gallica.document(DOC).page(10).fetch_image(width=200)
    assert result.value is result.content and result.transformation is None
    assert result.url.endswith("/f10/full/200,/0/default.jpg")


def test_only_content_headers_are_kept() -> None:
    headers = {
        "Content-Type": "text/plain",
        "ETag": '"1"',
        "Last-Modified": "Thu, 10 Dec 2026 10:00:00 GMT",
        "X-Internal-Token": "secret",
        "X-Forwarded-For": "192.0.2.1",
    }
    with _gallica(lambda _: httpx.Response(200, content=b"a", headers=headers)) as gallica:
        result = gallica.document(DOC).page(1).fetch_text()
    assert set(result.headers) == {"content-type", "etag", "last-modified"}


def _without_ocr(request: httpx.Request) -> httpx.Response:
    """A document without OCR as the gateway answers for it (observed, December 2026)."""
    if "Pagination" in request.url.path:
        body = (FIXTURES / "pagination.xml").read_bytes()
        assert b"<hasContent>true" in body
        return httpx.Response(200, content=body.replace(b"<hasContent>true", b"<hasContent>false"))
    if "RequestDigitalElement" not in request.url.path:
        return httpx.Response(200, content=b"")  # no text either
    error = {
        "status": 500,
        "error": "INTERNAL_SERVER_ERROR",
        "message": "An error occured while performing query. Please contact admin with the reference.",
        "reference": "dd240a76",
    }
    return httpx.Response(500, json=error)


def test_a_document_without_ocr_is_not_a_failure_of_the_service() -> None:
    with _gallica(_without_ocr) as gallica, pytest.raises(GallicaNoOcrError) as raised:
        gallica.document(DOC).page(1).alto()
    assert not raised.value.retryable and raised.value.reference == "dd240a76"


@pytest.mark.parametrize("pagination_status", [200, 503])
def test_a_500_on_a_document_with_ocr_stays_a_server_error(pagination_status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "Pagination" in request.url.path:
            body = (FIXTURES / "pagination.xml").read_bytes()
            return httpx.Response(pagination_status, content=body)
        return _without_ocr(request)

    with _gallica(handler) as gallica, pytest.raises(GallicaServerError) as raised:
        gallica.document(DOC).page(1).alto()
    assert raised.value.status_code == 500


@pytest.mark.parametrize("text", [(200, "Un texte océrisé.".encode()), (503, b"")])
def test_a_text_that_exists_or_fails_denies_the_absence_of_ocr(text: tuple[int, bytes]) -> None:
    """``hasContent=false`` is wrong for some documents (observed, December 2026)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "Pagination" in request.url.path or "RequestDigitalElement" in request.url.path:
            return _without_ocr(request)
        return httpx.Response(text[0], content=text[1], headers={"Content-Type": "text/plain"})

    with _gallica(handler) as gallica, pytest.raises(GallicaServerError) as raised:
        gallica.document(DOC).page(1).alto()
    assert raised.value.status_code == 500


def test_alto_of_a_view_out_of_range_is_not_found() -> None:
    body = {
        "status": 404,
        "error": "NOT_FOUND",
        "message": "View out of range: f99999 requested, the document has 374 view(s).",
        "reference": "dbb869a1",
    }
    page = _gallica(lambda _: httpx.Response(404, json=body)).document(DOC).page(99999)
    with pytest.raises(GallicaNotFoundError, match="View out of range"):
        page.alto()


def test_strict_mode_accepts_a_search_without_hits_and_refuses_hits_without_view() -> None:
    empty = b'<results countResults="0"><query>absent</query><items/></results>'
    with _gallica(lambda _: httpx.Response(200, content=empty), strict=True) as gallica:
        assert gallica.document(DOC).search_text("absent", page=10).items == ()
    positions = (FIXTURES / "content_search_positions.xml").read_bytes()
    assert b"<p_id>PAG_10</p_id>" in positions
    unnamed = positions.replace(b"<p_id>PAG_10</p_id>", b"<p_id></p_id>")
    document = _gallica(lambda _: httpx.Response(200, content=unnamed), strict=True).document(DOC)
    with pytest.raises(GallicaIdentityError, match="strict mode"):
        document.search_text("Etretat", page=10)
