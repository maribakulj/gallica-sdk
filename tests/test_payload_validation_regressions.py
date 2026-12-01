"""Adversarial and positive controls for minimal representation validation."""
from __future__ import annotations

import httpx
import pytest

from gallica import GallicaResponseError
from gallica.client import _validate_alto, _validate_iiif_manifest, _validate_image


@pytest.mark.parametrize(
    "content",
    [b"<alto/>", b"<alto><Page/></alto>", b"<alto><Layout/></alto>"],
)
def test_alto_requires_layout_with_page(content: bytes) -> None:
    with pytest.raises(GallicaResponseError, match="Layout/Page"):
        _validate_alto(httpx.Response(200, content=content))


def test_alto_accepts_blank_page_and_preserves_original_bytes() -> None:
    content = (
        b'<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#">'
        b'<Layout><Page ID="P1" WIDTH="100" HEIGHT="100">'
        b"<PrintSpace/></Page></Layout></alto>"
    )
    assert _validate_alto(httpx.Response(200, content=content)) == content


def test_image_media_type_does_not_prove_image_content() -> None:
    response = httpx.Response(
        200, headers={"Content-Type": "image/jpeg"}, content=b"not an image"
    )
    with pytest.raises(GallicaResponseError, match="unrecognized image signature"):
        _validate_image(response)


def test_image_rejects_non_webp_riff() -> None:
    with pytest.raises(GallicaResponseError):
        _validate_image(httpx.Response(200, content=b"RIFF1234WAVEdata"))


def test_image_rejects_mismatched_mime_type() -> None:
    response = httpx.Response(
        200, headers={"Content-Type": "image/png"}, content=b"\xff\xd8\xffpayload"
    )
    with pytest.raises(GallicaResponseError, match="media type conflicts"):
        _validate_image(response)


def test_image_rejects_mismatched_requested_format() -> None:
    response = httpx.Response(200, content=b"\x89PNG\r\n\x1a\npayload")
    with pytest.raises(GallicaResponseError, match="requested format"):
        _validate_image(response, fmt="jpg")


@pytest.mark.parametrize(
    ("fmt", "content"),
    [
        ("jpeg", b"\xff\xd8\xffpayload"),
        ("png", b"\x89PNG\r\n\x1a\npayload"),
        ("gif", b"GIF89apayload"),
        ("tiff", b"II*\x00payload"),
        ("webp", b"RIFF1234WEBPpayload"),
        ("jp2", b"\x00\x00\x00\x0cjP  \r\n\x87\npayload"),
        ("bmp", b"BM123456789012"),
    ],
)
def test_image_signature_accepts_recognized_formats(fmt: str, content: bytes) -> None:
    # These are signature fixtures, not complete decodable image files.
    assert _validate_image(httpx.Response(200, content=content), fmt=fmt) == content


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "https://example.test/object"},
        {"@context": "https://example.test/context"},
        {"id": "https://example.test/collection", "type": "Collection", "items": []},
        {"id": "https://example.test/manifest", "type": "Manifest", "items": ["bad"]},
        {"id": "https://example.test/manifest", "type": "Manifest", "items": [{"type": "Canvas"}]},
        {
            "id": "https://example.test/manifest",
            "type": "Manifest",
            "items": [{"id": "https://example.test/item", "type": "Collection"}],
        },
        {
            "@id": "https://example.test/manifest",
            "@type": "sc:Manifest",
            "sequences": [{"canvases": [{"@type": "sc:Canvas"}]}],
        },
    ],
)
def test_iiif_rejects_unrelated_or_invalid_manifest_payload(payload: object) -> None:
    with pytest.raises(GallicaResponseError):
        _validate_iiif_manifest(httpx.Response(200, json=payload))
