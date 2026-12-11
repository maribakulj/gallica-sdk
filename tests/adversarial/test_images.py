"""Images: a 200 with an image content type is not proof of an image."""

from __future__ import annotations

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, respond

JPEG = fixture("iiif_image.jpg")
PNG_HEADER = (
    b"\x89PNG\r\n\x1a\n"
    + b"\x00\x00\x00\rIHDR"
    + b"\x00\x00\x00\xc8\x00\x00\x01\x00"
    + b"\x08\x02\x00\x00\x00"
)


def test_control_real_iiif_jpeg_is_accepted() -> None:
    gallica = client(respond(JPEG, "image/jpeg"))
    assert gallica.document(DOC).page(VIEW).image(width=200) == JPEG


def test_text_served_as_jpeg_is_rejected() -> None:
    gallica = client(respond(b"Internal server error", "image/jpeg"))
    with pytest.raises(GallicaResponseError, match="is not an image"):
        gallica.document(DOC).page(VIEW).image(width=200)


def test_jpeg_signature_followed_by_text_is_rejected() -> None:
    # It also ends as a JPEG does: only the missing frame header gives it away.
    gallica = client(respond(b"\xff\xd8\xffpayload\xff\xd9"))
    with pytest.raises(GallicaResponseError):
        gallica.document(DOC).page(VIEW).image(width=200)


def test_json_error_served_as_png_is_rejected() -> None:
    gallica = client(respond(b'{"error": "x"}', "image/png"))
    with pytest.raises(GallicaResponseError):
        gallica.document(DOC).page(VIEW).image(width=200)


def test_truncated_jpeg_is_rejected() -> None:
    gallica = client(respond(JPEG[: len(JPEG) // 2], "image/jpeg"))
    with pytest.raises(GallicaResponseError):
        gallica.document(DOC).page(VIEW).image(width=200)


def test_png_received_for_a_jpg_request_is_rejected() -> None:
    whole = PNG_HEADER + b"\x00" * 64 + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    gallica = client(respond(whole, "image/jpeg"))
    with pytest.raises(GallicaResponseError, match="PNG instead of JPEG"):
        gallica.document(DOC).page(VIEW).image(width=200, fmt="jpg")


def test_image_of_another_width_is_rejected() -> None:
    gallica = client(respond(JPEG, "image/jpeg"))
    with pytest.raises(GallicaResponseError):
        gallica.document(DOC).page(VIEW).image(width=800)
