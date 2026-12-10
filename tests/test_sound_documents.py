"""Documents with sound, as documentary bench A3 met them on the public gateway
(December 2026): their pagination and their table of contents were refused."""

from __future__ import annotations

import json

import httpx
import pytest
from gateway_replay import FIXTURES, Replay

from gallica import Gallica, GallicaNotFoundError, GallicaResponseError, Transport
from gallica.identity import IdentityStatus, toc_identity
from gallica.parsing import parse_pagination

SOUND = "bpt6k127780h"


@pytest.fixture
def gallica() -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(Replay()))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def test_image_ranks_count_the_sound_views(gallica: Gallica) -> None:
    pagination = gallica.document(SOUND).pagination()
    assert (pagination.image_views, pagination.audio_views) == (2, 2)
    # The service ranks the sleeve's images 3 and 4, after the record's two sides...
    assert [page.order for page in pagination.pages] == [3, 4]
    # ... and they are requested as f1 and f2.
    assert [page.view for page in pagination.pages] == [1, 2]
    assert pagination.identity is not None
    assert pagination.identity.status is IdentityStatus.VERIFIED


def test_the_gateway_numbers_the_images_from_one(gallica: Gallica) -> None:
    document = gallica.document(SOUND)
    pages = document.pagination().pages
    # The manifest has the two sound canvases, then canvases f1 and f2 labelled 3 and 4.
    manifest = document.iiif_manifest()
    assert len(manifest.canvases) == 4
    canvases = json.loads((FIXTURES / "sound_manifest.json").read_bytes())["items"][2:]
    assert [(c["id"].split("/")[-2], c["label"]["fr"]) for c in canvases] == [
        (f"f{page.view}", [str(page.order)]) for page in pages
    ]
    info = document.page(pages[0].view).iiif_info()
    assert (info.width, info.height) == (pages[0].width, pages[0].height)
    with pytest.raises(GallicaNotFoundError, match="the document has 2 view"):
        document.page(pages[0].order).iiif_info()


def test_unknown_sizes_do_not_refuse_the_document(gallica: Gallica) -> None:
    pagination = gallica.document("bpt6k906190w").pagination()
    assert pagination.image_views == len(pagination.pages) == 392
    assert {(page.width, page.height) for page in pagination.pages} == {(None, None)}


def test_padded_tei_id_is_the_same_document(gallica: Gallica) -> None:
    toc = gallica.document(SOUND).toc()
    assert toc.format == "tei"
    assert toc.identity is not None and toc.identity.status is IdentityStatus.PARTIAL
    assert toc_identity("0127780", (), SOUND).status is IdentityStatus.PARTIAL
    assert toc_identity("0127781", (), SOUND).status is IdentityStatus.CONTRADICTED
    assert toc_identity(None, ("0127780",), SOUND).status is IdentityStatus.PARTIAL


def _pagination(structure: str, pages: str) -> str:
    return f"<livre><structure>{structure}</structure><pages>{pages}</pages></livre>"


def _pages(*orders: int) -> str:
    return "".join(f"<page><ordre>{order}</ordre></page>" for order in orders)


def _views(xml: str) -> list[tuple[int, int]]:
    return [(page.order, page.view) for page in parse_pagination(xml).pages]


def test_image_ranks_must_fit_with_the_sound_views() -> None:
    structure = "<nbVueImages>2</nbVueImages><nbVueAudio>2</nbVueAudio>"
    assert _views(_pagination(structure, _pages(3, 4))) == [(3, 1), (4, 2)]
    assert _views(_pagination(structure, _pages(4, 1))) == [(4, 2), (1, 1)]
    for orders in ((4, 5), (3,), (2, 3, 4)):
        pagination = parse_pagination(_pagination(structure, _pages(*orders)))
        assert pagination.pages == ()
        assert "do not fit 2 images and 2 sound views" in pagination.anomalies[0]


def test_without_sound_the_rank_is_the_view() -> None:
    xml = _pagination("<nbVueImages>3</nbVueImages>", _pages(1, 2, 3))
    assert _views(xml) == [(1, 1), (2, 2), (3, 3)]


@pytest.mark.parametrize("size", ["0", "-2"])
def test_impossible_sizes_are_still_refused(size: str) -> None:
    page = f"<page><ordre>1</ordre><image_width>{size}</image_width></page>"
    with pytest.raises(GallicaResponseError, match="image_width"):
        parse_pagination(_pagination("<nbVueImages>1</nbVueImages>", page))
