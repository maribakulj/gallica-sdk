"""Documents with sound, as documentary bench A3 met them on the public gateway
(December 2026): their pagination and their table of contents were refused."""

from __future__ import annotations

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, GallicaResponseError, Transport
from gallica.identity import IdentityStatus, toc_identity
from gallica.parsing import parse_pagination

SOUND = "bpt6k127780h"


@pytest.fixture
def gallica() -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(Replay()))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def test_images_follow_the_sound_views(gallica: Gallica) -> None:
    pagination = gallica.document(SOUND).pagination()
    assert (pagination.image_views, pagination.audio_views) == (2, 2)
    # The record's two sides are views 1 and 2; the sleeve's images are 3 and 4.
    assert pagination.image_view_numbers == (3, 4)
    assert pagination.identity is not None
    assert pagination.identity.status is IdentityStatus.VERIFIED


def test_padded_tei_id_is_the_same_document(gallica: Gallica) -> None:
    toc = gallica.document(SOUND).toc()
    assert toc.format == "tei"
    assert toc.identity is not None and toc.identity.status is IdentityStatus.VERIFIED
    assert toc_identity("0127780", (), SOUND).status is IdentityStatus.VERIFIED
    assert toc_identity("0127781", (), SOUND).status is IdentityStatus.CONTRADICTED
    assert toc_identity(None, ("0127780",), SOUND).status is IdentityStatus.VERIFIED


def _pagination(structure: str, pages: str) -> str:
    return f"<livre><structure>{structure}</structure><pages>{pages}</pages></livre>"


def _pages(*orders: int) -> str:
    return "".join(f"<page><ordre>{order}</ordre></page>" for order in orders)


def test_image_views_must_fit_after_the_sound_views() -> None:
    structure = "<nbVueImages>2</nbVueImages><nbVueAudio>2</nbVueAudio>"
    assert parse_pagination(_pagination(structure, _pages(3, 4))).image_view_numbers == (3, 4)
    assert parse_pagination(_pagination(structure, _pages(1, 4))).image_view_numbers == (1, 4)
    for orders in ((4, 5), (3,), (2, 3, 4)):
        with pytest.raises(GallicaResponseError, match="do not fit 2 images after 2 sound views"):
            parse_pagination(_pagination(structure, _pages(*orders)))


def test_without_listed_pages_images_are_numbered_from_one() -> None:
    pagination = parse_pagination(_pagination("<nbVueImages>3</nbVueImages>", ""))
    assert pagination.image_view_numbers == (1, 2, 3)
    sound_only = parse_pagination(
        _pagination("<nbVueImages>0</nbVueImages><nbVueAudio>2</nbVueAudio>", "")
    )
    assert sound_only.image_view_numbers == ()
