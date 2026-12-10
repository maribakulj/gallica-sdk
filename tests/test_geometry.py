"""Regions, scaling between coordinate spaces, and evidence (roadmap D6)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from gallica import (
    CoordinateSpace,
    Gallica,
    GallicaIdentityError,
    GallicaResponseError,
    GeometryError,
    Region,
    Transport,
)
from gallica.identity import IdentityStatus

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"
POSITIONS = (FIXTURES / "content_search_positions.xml").read_bytes()
INFO = json.loads((FIXTURES / "iiif_info.json").read_text("utf-8"))
PAGE = CoordinateSpace(1252, 2103)


def test_region_checks() -> None:
    with pytest.raises(GeometryError, match="positive"):
        CoordinateSpace(0, 10)
    with pytest.raises(GeometryError, match="finite"):
        CoordinateSpace(float("inf"), 10)
    with pytest.raises(GeometryError, match="non-negative"):
        Region(-1, 0, 1, 1, PAGE)
    with pytest.raises(GeometryError, match="finite"):
        Region(float("nan"), 0, 1, 1, PAGE)
    with pytest.raises(GeometryError, match="outside"):
        Region(1200, 0, 53, 1, PAGE)
    assert Region(1200, 0, 52, 2103, PAGE).width == 52


def test_scaling_to_another_resolution() -> None:
    region = Region(447, 882, 471, 70, PAGE).scaled_to(CoordinateSpace(626, 1051.5))
    assert (region.x, region.y, region.width, region.height) == (223.5, 441, 235.5, 35)
    assert region.pixel_box() == (223, 441, 236, 35)


def test_scaling_refuses_another_surface() -> None:
    with pytest.raises(GeometryError, match="aspect ratios differ"):
        Region(0, 0, 10, 10, PAGE).scaled_to(CoordinateSpace(2103, 1252))
    with pytest.raises(GeometryError, match="cannot scale pixel to mm10"):
        Region(0, 0, 10, 10, PAGE).scaled_to(CoordinateSpace(1252, 2103, unit="mm10"))
    # Within 1 %: accepted.
    assert Region(0, 0, 10, 10, PAGE).scaled_to(CoordinateSpace(1260, 2103)).space.width == 1260


def test_iiif_parameters() -> None:
    region = Region(447.2, 882.6, 471.1, 70, PAGE)
    assert region.iiif_region == "447,882,472,71"
    assert region.iiif_size == "472,"
    assert region.fragment == "xywh=447,882,472,71"
    tall = Region(0, 0, 600, 2103, PAGE)
    assert tall.iiif_size == "427,"  # 2103 high: scaled to 1500 px, as published
    assert Region(0, 0, 0, 0, PAGE).pixel_box() == (0, 0, 1, 1)


def _gallica(
    *, info: dict[str, object] = INFO, positions: bytes = POSITIONS
) -> tuple[Gallica, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("info.json"):
            return httpx.Response(200, json=info)
        return httpx.Response(200, content=positions, headers={"Content-Type": "text/xml"})

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)), intervals={})
    return Gallica(transport=transport), seen


def test_evidence_from_real_responses() -> None:
    gallica, seen = _gallica()
    (evidence,) = gallica.document("bpt6k5738219s").page(10).evidence("Etretat")
    assert (evidence.ark, evidence.view, evidence.alto_id, evidence.query) == (
        "bpt6k5738219s",
        10,
        "PAG_00000010_ST000002",
        "Etretat",
    )
    assert evidence.region.pixel_box() == (447, 882, 471, 70)
    assert evidence.permalink == "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item"
    assert evidence.image_url == (
        "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/ark:/12148/bpt6k5738219s/f10"
        "/447,882,471,70/471,/0/default.jpg"
    )
    assert evidence.canvas_target == (
        "https://openapi.bnf.fr/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/"
        "bpt6k5738219s/f10/canvas#xywh=447,882,471,70"
    )
    # ContentSearch names the view, never the document.
    assert evidence.identity is IdentityStatus.PARTIAL
    assert evidence.retrieved_at.endswith("+00:00")
    assert len(seen) == 2


def test_no_hit_costs_one_request() -> None:
    body = POSITIONS.split(b"<items>")[0] + b"<items/></results>"
    gallica, seen = _gallica(positions=body.replace(b'countResults="1"', b'countResults="0"'))
    assert gallica.document("bpt6k5738219s").page(10).evidence("absent") == ()
    assert len(seen) == 1


def test_unverifiable_info_makes_evidence_unverifiable() -> None:
    gallica, _ = _gallica(info={**INFO, "id": "https://example.test/image"})
    (evidence,) = gallica.document("bpt6k5738219s").page(10).evidence("Etretat")
    assert evidence.identity is IdentityStatus.UNVERIFIABLE


def test_info_of_another_view_is_refused() -> None:
    gallica, _ = _gallica(info={**INFO, "id": str(INFO["id"]).replace("/f10", "/f11")})
    with pytest.raises(GallicaIdentityError):
        gallica.document("bpt6k5738219s").page(10).evidence("Etretat")


def test_image_of_another_shape_is_refused() -> None:
    gallica, _ = _gallica(info={**INFO, "width": 2103, "height": 1252})
    with pytest.raises(GallicaResponseError, match="aspect ratios differ"):
        gallica.document("bpt6k5738219s").page(10).evidence("Etretat")


def test_boxes_without_page_size_are_refused() -> None:
    body = POSITIONS.replace(b"<p_width>1252</p_width>", b"")
    gallica, _ = _gallica(positions=body)
    with pytest.raises(GallicaResponseError, match="without the page size"):
        gallica.document("bpt6k5738219s").page(10).evidence("Etretat")


def test_geometry_messages_and_limits() -> None:
    assert CoordinateSpace(1, 1).width == 1
    for width, height, message in (
        (5, 0, "positive"),
        (0.5, 0, "positive"),
        (5, -1, "positive"),
        (float("nan"), 5, "finite"),
    ):
        with pytest.raises(GeometryError, match=f"^coordinate space sizes must be {message}$"):
            CoordinateSpace(width, height)
    with pytest.raises(GeometryError, match="^region values must be finite$"):
        Region(0, 0, float("inf"), 1, PAGE)
    with pytest.raises(GeometryError, match="^region values must be non-negative$"):
        Region(0, 0, 1, -1, PAGE)
    with pytest.raises(GeometryError, match="^region lies outside its coordinate space$"):
        Region(0, 2000, 1, 104, PAGE)


def test_aspect_tolerance_is_relative() -> None:
    strip = CoordinateSpace(1000, 100)
    # Ratios 10 and 10.05: 0.5 % apart.
    assert Region(0, 0, 10, 10, strip).scaled_to(CoordinateSpace(1005, 100)).space.width == 1005
    with pytest.raises(GeometryError):
        Region(0, 0, 10, 10, strip).scaled_to(CoordinateSpace(1020, 100))


def test_scaled_region_stays_inside() -> None:
    region = Region(1200, 2000, 52, 103, PAGE).scaled_to(CoordinateSpace(626, 1051.5))
    assert region.x + region.width <= 626 and region.y + region.height <= 1051.5
