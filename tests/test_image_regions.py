"""Regions, heights and tiles of an image (``Page.image``, ``Page.tiles``)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from fake_images import jpeg
from gateway_replay import Replay

from gallica import (
    AltoBox,
    CoordinateSpace,
    Gallica,
    GallicaHTTPError,
    GallicaResponseError,
    GeometryError,
    Region,
    Transport,
)
from gallica._cache import ExpiringCache
from gallica.formats.alto import read_alto
from gallica.geometry import tiles

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"
DOC = "bpt6k5738219s"
#: Size of view 10 (``iiif_info.json``).
WIDTH, HEIGHT = 1252, 2103
IMAGE = re.compile(r"/f10/(full|[\d,]+)/(\d*),(\d*)/0/default\.(\w+)$")


class _Images:
    """IIIF Image as the gateway answers: any region, never enlarged."""

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.replay = Replay()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request.url.path.partition("/f10/")[2])
        match = IMAGE.search(request.url.path)
        if match is None:
            return self.replay(request)
        area, width, height, _ = match.groups()
        box = (0, 0, WIDTH, HEIGHT) if area == "full" else tuple(map(int, area.split(",")))
        scale = int(width) / box[2] if width else int(height) / box[3]
        if scale > 1:
            return httpx.Response(400, json={"status": 400, "message": "Bad Size parameter value"})
        return httpx.Response(200, content=jpeg(round(box[2] * scale), round(box[3] * scale)))


@pytest.fixture
def images() -> _Images:
    return _Images()


@pytest.fixture
def gallica(images: _Images) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(images))
    return Gallica(transport=Transport(client=client, intervals={}, retries=0))


def test_a_region_comes_at_full_resolution(gallica: Gallica, images: _Images) -> None:
    page = gallica.document(DOC).page(10)
    region = Region(400, 800, 600, 300, CoordinateSpace(WIDTH, HEIGHT))
    assert page.image(region=region) == jpeg(600, 300)
    assert page.image(region=region, width=200) == jpeg(200, 100)
    assert page.image(region=region, height=100) == jpeg(200, 100)
    # A region is never enlarged: asking for more gives what there is.
    assert page.image(region=region, width=5000) == jpeg(600, 300)
    assert images.seen[0] == "info.json" and images.seen.count("info.json") == 1
    assert images.seen[1] == "400,800,600,300/600,/0/default.jpg"


def test_the_size_read_by_iiif_info_is_not_asked_again(gallica: Gallica, images: _Images) -> None:
    page = gallica.document(DOC).page(10)
    info = page.iiif_info()
    region = Region(400, 800, 600, 300, CoordinateSpace(info.width, info.height))
    assert page.image(region=region) == jpeg(600, 300)
    # Wider than the image: the gateway refuses, and the size already read gives the width.
    assert page.image(width=5000) == jpeg(WIDTH, HEIGHT)
    assert images.seen.count("info.json") == 1


def test_a_region_is_scaled_to_the_full_image(gallica: Gallica, images: _Images) -> None:
    half = Region(200, 400, 300, 150, CoordinateSpace(WIDTH / 2, HEIGHT / 2))
    gallica.document(DOC).page(10).image(region=half)
    assert images.seen[-1].startswith("400,800,600,300/")
    with pytest.raises(GeometryError, match="aspect ratios differ"):
        gallica.document(DOC).page(10).image(
            region=Region(0, 0, 10, 10, CoordinateSpace(1000, 1000))
        )


def test_evidence_and_alto_give_regions(gallica: Gallica, images: _Images) -> None:
    page = gallica.document(DOC).page(10)
    (evidence, *_) = page.evidence("Etretat")
    before = images.seen.count("info.json")
    assert page.image(region=evidence.region)
    assert images.seen.count("info.json") == before  # the size is already known
    alto = page.alto()
    word = next(word for word in alto.words if "TRETAT" in word.text)
    assert word.box is not None
    region = Region.from_alto(alto, word.box)
    assert region == evidence.region
    assert page.image(region=region) == page.image(region=evidence.region)


def test_height(gallica: Gallica) -> None:
    page = gallica.document(DOC).page(10)
    assert page.image(height=1400) == jpeg(round(WIDTH * 1400 / HEIGHT), 1400)
    assert page.image(height=9000) == jpeg(WIDTH, HEIGHT)  # its own height
    assert page.image() == jpeg(1000, round(HEIGHT * 1000 / WIDTH))
    with pytest.raises(ValueError, match="not both"):
        page.image(width=10, height=10)
    with pytest.raises(TypeError, match="must be a Region"):
        page.image(region="full")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="fmt must be one of jpg, png, webp"):
        page.image(fmt="gif")


def test_an_image_of_another_height_is_refused() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=jpeg(100, 300)))
    )
    page = Gallica(transport=Transport(client=client, intervals={})).document(DOC).page(10)
    with pytest.raises(GallicaResponseError, match="300 px high instead of 200"):
        page.image(height=200)


def test_a_refused_region_is_not_asked_twice(images: _Images) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("info.json"):
            return images(request)
        images.seen.append("image")
        return httpx.Response(400, json={"status": 400, "message": "Bad Region"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    page = Gallica(transport=Transport(client=client, intervals={})).document(DOC).page(10)
    with pytest.raises(GallicaHTTPError, match="Bad Region"):
        page.image(region=Region(0, 0, 10, 10, CoordinateSpace(WIDTH, HEIGHT)))
    assert images.seen.count("image") == 1


def test_tiles_cover_the_view_once(gallica: Gallica, images: _Images) -> None:
    page = gallica.document(DOC).page(10)
    regions = page.tiles()
    assert [region.pixel_box() for region in regions] == [(0, 0, 1252, 1500), (0, 1500, 1252, 603)]
    assert [page.image(region=region) for region in regions] == [jpeg(1252, 1500), jpeg(1252, 603)]
    assert images.seen.count("info.json") == 1


@pytest.mark.parametrize(("width", "height", "count"), [(1, 1, 1), (1500, 1500, 1), (3001, 1501, 6)])
def test_tiles_have_no_gap_and_no_overlap(width: int, height: int, count: int) -> None:
    regions = tiles(CoordinateSpace(width, height))
    assert len(regions) == count
    assert sum(region.width * region.height for region in regions) == width * height
    assert all(max(region.width, region.height) <= 1500 for region in regions)
    assert len({(region.x, region.y) for region in regions}) == count


def test_region_helpers() -> None:
    space = CoordinateSpace(100, 200)
    assert Region(10, 10, 20, 20, space).padded(15) == Region(0, 0, 45, 45, space)
    assert Region(80, 180, 20, 20, space).padded(5) == Region(75, 175, 25, 25, space)
    with pytest.raises(GeometryError, match="margin"):
        Region(10, 10, 20, 20, space).padded(-1)
    page = read_alto(
        (FIXTURES / "alto_prod.xml").read_bytes().replace(b"ISO-8859-1", b"UTF-8")
    )
    # A box may exceed the page by a rounding error: it is cut.
    edge = Region.from_alto(page, AltoBox(1200, 2090, 60, 20))
    assert (edge.width, edge.height, edge.space.unit) == (52, 13, "pixel")


def test_cache_entries_expire_and_are_bounded() -> None:
    now = 0.0
    cache: ExpiringCache[str, int] = ExpiringCache(2, 10.0, clock=lambda: now)
    cache.set("a", 1)
    assert cache.get("a") == 1 and cache.get("b") is None
    now = 10.0
    assert cache.get("a") is None and len(cache) == 0
    for index, key in enumerate("abc"):
        cache.set(key, index)
    assert cache.get("a") is None and (cache.get("b"), cache.get("c")) == (1, 2)


def test_info_fixture_is_the_size_used_here() -> None:
    info = json.loads((FIXTURES / "iiif_info.json").read_text("utf-8"))
    assert (info["width"], info["height"]) == (WIDTH, HEIGHT)
