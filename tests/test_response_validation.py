from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from fake_images import jpeg, png

from gallica import Gallica, GallicaHTTPError, GallicaResponseError, Transport


class StaticTransport:
    def __init__(self, response: httpx.Response) -> None:
        self.response = response

    def close(self) -> None:
        pass

    def get(self, url: str, *, params=None, bucket: str = "default") -> httpx.Response:
        return self.response


def _response(
    content: bytes,
    *,
    content_type: str | None = None,
    url: str = "https://gallica.bnf.fr/test",
) -> httpx.Response:
    headers = {"Content-Type": content_type} if content_type is not None else None
    return httpx.Response(
        200,
        content=content,
        headers=headers,
        request=httpx.Request("GET", url),
    )


def test_alto_rejects_html_success_payload() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"<html><body>error</body></html>", content_type="text/html")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="ALTO returned HTML"):
        gallica.document("bpt6k1").page(1).alto()


def test_alto_rejects_malformed_xml() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"<alto>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not valid XML"):
        gallica.document("bpt6k1").page(1).alto()


def test_alto_rejects_wrong_xml_root() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"<results/>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="unexpected root"):
        gallica.document("bpt6k1").page(1).alto()


def test_image_rejects_empty_success_payload() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="empty"):
        gallica.document("bpt6k1").page(1).image()


def test_image_rejects_html_success_payload() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"<!doctype html><html></html>", content_type="text/html")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="IIIF image returned HTML"):
        gallica.document("bpt6k1").page(1).image()


def test_image_rejects_unknown_non_image_payload() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"this is neither an image nor html")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not an image"):
        gallica.document("bpt6k1").page(1).image()


def test_image_rejects_a_jpeg_signature_followed_by_anything() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"\xff\xd8\xffpayload")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not an image"):
        gallica.document("bpt6k1").page(1).image()


def test_image_accepts_a_well_formed_jpeg_without_content_type() -> None:
    payload = jpeg(1000, 1500)
    gallica = Gallica(transport=StaticTransport(_response(payload)))  # type: ignore[arg-type]
    assert gallica.document("bpt6k1").page(1).image() == payload


def test_image_scaled_down_to_the_published_limit_is_accepted() -> None:
    payload = jpeg(893, 1500)  # 1252 px requested; the gateway caps each side at 1500 px
    gallica = Gallica(transport=StaticTransport(_response(payload, content_type="image/jpeg")))  # type: ignore[arg-type]
    assert gallica.document("bpt6k1").page(1).image(width=1252) == payload


def _narrow_view(request: httpx.Request) -> httpx.Response:
    """A view 800 px wide, as the gateway answers for it (bodies observed)."""
    if request.url.path.endswith("info.json"):
        base = str(request.url).removesuffix("/info.json")
        info = {
            "@context": "http://iiif.io/api/image/3/context.json",
            "id": base,
            "type": "ImageService3",
            "protocol": "http://iiif.io/api/image",
            "profile": "level2",
            "width": 800,
            "height": 1200,
        }
        return httpx.Response(200, json=info)
    width = int(request.url.path.split("/full/")[1].split(",")[0])
    if width > 800:
        message = (
            "Bad Size parameter value: w must not be greater than the width of the extracted region."
        )
        return httpx.Response(400, json={"status": 400, "message": message, "reference": "r"})
    if width == 13:
        return httpx.Response(400, json={"status": 400, "message": "other", "reference": "r"})
    return httpx.Response(200, content=jpeg(width, width * 3 // 2))


def test_a_view_narrower_than_the_width_comes_at_its_own_width() -> None:
    client = httpx.Client(transport=httpx.MockTransport(_narrow_view))
    page = Gallica(transport=Transport(client=client, intervals={})).document("bpt6k1").page(1)
    assert page.image() == jpeg(800, 1200)  # the default width used to fail with HTTP 400
    assert page.image(width=600) == jpeg(600, 900)
    with pytest.raises(GallicaHTTPError, match="other"):
        page.image(width=13)


def test_image_format_must_be_supported() -> None:
    gallica = Gallica(transport=StaticTransport(_response(jpeg(10, 10))))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="fmt must be one of"):
        gallica.document("bpt6k1").page(1).image(fmt="tif")


def test_precomputed_thumbnail_may_be_png() -> None:
    payload = png(114, 192)
    gallica = Gallica(transport=StaticTransport(_response(payload, content_type="image/png")))  # type: ignore[arg-type]
    assert gallica.document("bpt6k1").page(1).precomputed_image("thumbnail") == payload


def test_text_of_a_view_without_ocr_is_empty() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"", content_type="text/plain")))  # type: ignore[arg-type]
    assert gallica.document("bpt6k1").page(2).text() == ""


def test_text_rejects_an_html_page_instead_of_plain_text() -> None:
    payload = b"<html><body><p>Rappel de votre demande</p><p>OCR text</p></body></html>"
    gallica = Gallica(transport=StaticTransport(_response(payload, content_type="text/html; charset=utf-8")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="HTML page"), pytest.warns(DeprecationWarning):
        gallica.document("bpt6k1").text()


def test_text_markup_becomes_plain_text_with_page_breaks() -> None:
    raw = "TITRE <br/><br/></BR>Premiere ligne <br/>seconde ligne <br/><br/>a < b <br/><br/></BR>"
    gallica = Gallica(transport=StaticTransport(_response(raw.encode(), content_type="text/plain")))  # type: ignore[arg-type]
    with pytest.deprecated_call():
        assert gallica.document("bpt6k1").text() == "TITRE\fPremiere ligne\nseconde ligne\n\na < b"


def test_sru_rejects_html_root_even_with_http_200() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b"<html><body>error</body></html>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="unexpected XML root"):
        gallica.search("test", maximum_records=1)


def test_pagination_rejects_malformed_and_non_integer_counts() -> None:
    malformed = Gallica(transport=StaticTransport(_response(b"<livre>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="invalid XML"):
        malformed.document("bpt6k1").page_count()

    non_integer = Gallica(transport=StaticTransport(_response(b"<livre><structure><nbVueImages>many</nbVueImages></structure></livre>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not an integer"):
        non_integer.document("bpt6k1").page_count()

    missing = Gallica(transport=StaticTransport(_response(b"<livre><structure/></livre>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="does not contain"):
        missing.document("bpt6k1").page_count()


def test_content_search_rejects_invalid_count_results() -> None:
    gallica = Gallica(transport=StaticTransport(_response(b'<results countResults="not-a-number"/>')))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="countResults"):
        gallica.document("bpt6k1").search_text("test")


def test_content_search_rejects_malformed_geometry_and_score() -> None:
    bad_geometry = b'<results countResults="1"><item><altoid><altoidstring hpos="x" vpos="1" width="2" height="3">ID</altoidstring></altoid></item></results>'
    gallica = Gallica(transport=StaticTransport(_response(bad_geometry)))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="hpos is not an integer"):
        gallica.document("bpt6k1").search_text("test", page=1)

    bad_score = b'<results countResults="1"><item score="nope"><p_id>PAG_1</p_id></item></results>'
    gallica = Gallica(transport=StaticTransport(_response(bad_score)))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="score is not numeric"):
        gallica.document("bpt6k1").search_text("test")


def test_iiif_info_rejects_invalid_json_and_non_object_payloads() -> None:
    malformed = Gallica(transport=StaticTransport(_response(b"not-json", content_type="application/json")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not valid JSON"):
        malformed.document("bpt6k1").page(1).iiif_info()

    non_object = Gallica(transport=StaticTransport(_response(b"[]", content_type="application/json")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not a JSON object"):
        non_object.document("bpt6k1").page(1).iiif_info()


def test_iiif_info_requires_dimensions() -> None:
    context = "http://iiif.io/api/image/3/context.json"
    payload = json.dumps({"@context": context, "id": "https://x", "width": 1000}).encode()
    gallica = Gallica(transport=StaticTransport(_response(payload, content_type="application/json")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="width/height"):
        gallica.document("bpt6k1").page(1).iiif_info()


def test_issues_rejects_malformed_xml_and_wrong_root() -> None:
    malformed = Gallica(transport=StaticTransport(_response(b"<issues>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="not valid XML"):
        malformed.periodical("cb10").issue(date(1937, 3, 25))

    wrong_root = Gallica(transport=StaticTransport(_response(b"<html/>")))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="unexpected root"):
        wrong_root.periodical("cb10").issue(date(1937, 3, 25))
