"""Live tests against the BnF API gateway.

Run with ``pytest -m live tests/live``. The whole module sends about 25 requests,
at least two seconds apart (roughly two minutes in total). It needs
network access to https://openapi.bnf.fr and nothing else.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest

from gallica import (
    DEFAULT_INTERVALS,
    Gallica,
    GallicaError,
    GallicaServerError,
    RateLimiter,
    Transport,
)

pytestmark = pytest.mark.live

DOC = "bpt6k5738219s"  # illustrated book about Étretat, with OCR and a TEI table of contents
IMAGES_DOC = "btv1b8427279v"  # photograph with a IIIF manifest
PERIODICAL = "cb344551004"  # periodical with issues listed for 1840


@pytest.fixture(scope="module")
def gallica() -> Iterator[Gallica]:
    # Twice the default global spacing: the suite runs unattended and should stay discreet.
    limiter = RateLimiter({**DEFAULT_INTERVALS, "global": 2.0})
    with Gallica(transport=Transport(limiter=limiter)) as client:
        yield client


def _alto_strings(alto: bytes) -> list[str]:
    return [
        element.attrib["CONTENT"]
        for element in ET.fromstring(alto).iter()
        if element.tag.endswith("String") and "CONTENT" in element.attrib
    ]


def test_search(gallica: Gallica) -> None:
    results = gallica.search('dc.title all "Etretat"', maximum_records=3)

    assert results.total > 3
    assert len(results.records) == 3
    assert all(record.ark for record in results.records)


def test_search_all_follows_pages(gallica: Gallica) -> None:
    records = list(gallica.search_all('dc.title all "Etretat"', limit=8, page_size=4))

    assert len(records) == 8
    assert len({record.ark for record in records}) == 8


def test_categories(gallica: Gallica) -> None:
    categories = gallica.categories('dc.title all "Etretat"')

    assert len(categories) > 0


def test_metadata(gallica: Gallica) -> None:
    metadata = gallica.document(DOC).metadata()

    assert metadata.record.ark == DOC
    assert metadata.record.title


def test_pagination_and_toc(gallica: Gallica) -> None:
    document = gallica.document(DOC)

    pagination = document.pagination()
    toc = document.toc()

    assert pagination.image_views > 100
    assert len(pagination.pages) == pagination.image_views
    assert toc.format == "tei"
    assert toc.well_formed is True


def test_text_search(gallica: Gallica) -> None:
    document = gallica.document(DOC)

    occurrences = document.search_text("falaises")
    positions = document.search_text("Etretat", page=10)

    assert occurrences.total > 0
    assert all(item.page_id for item in occurrences.items)
    assert positions.items and positions.items[0].matches
    assert positions.items[0].matches[0].width > 0


def test_page_text_and_alto(gallica: Gallica) -> None:
    page = gallica.document(DOC).page(10)

    text = page.text()
    alto = page.alto()
    iiif_alto = page.iiif_alto()

    assert "ÉTRETAT" in text.upper()
    assert alto.startswith(b'<?xml version="1.0" encoding="UTF-8"')
    assert "D'ÉTRETAT" in _alto_strings(alto)
    assert "D'ÉTRETAT" in _alto_strings(iiif_alto)


def test_missing_alto_view_is_a_non_retryable_server_error(gallica: Gallica) -> None:
    with pytest.raises(GallicaServerError) as exc_info:
        gallica.document(DOC).page(99999).alto()

    assert exc_info.value.status_code == 500
    assert exc_info.value.retryable is False


def test_iiif_image(gallica: Gallica) -> None:
    page = gallica.document(DOC).page(10)

    info = page.iiif_info()
    image = page.image(width=200)

    assert info.version == "3"
    assert info.width > 200
    assert image.startswith(b"\xff\xd8\xff")


def test_iiif_manifest_and_precomputed_image(gallica: Gallica) -> None:
    document = gallica.document(IMAGES_DOC)

    manifest = document.iiif_manifest()
    thumbnail = document.page(1).precomputed_image("thumbnail")

    assert manifest.version == "3"
    assert manifest.canvas_count and manifest.canvas_count > 0
    assert thumbnail.startswith(b"\xff\xd8\xff")


def test_periodical_issues(gallica: Gallica) -> None:
    periodical = gallica.periodical(PERIODICAL)

    years = periodical.years()
    issues = periodical.issues(1840)

    assert 1840 in years
    assert issues
    first_day, first_issue = issues[0]
    assert first_day.year == 1840
    assert first_issue.ark.startswith("bpt6k")
    editions = periodical.issues_on(first_day)
    assert first_issue.ark in [document.ark for document in editions]
    if len(editions) == 1:
        issue = periodical.issue(first_day)
        assert issue is not None and issue.ark == first_issue.ark
    else:
        with pytest.raises(GallicaError, match="issues were published"):
            periodical.issue(first_day)


def test_corpus_fetch_and_resume(gallica: Gallica, tmp_path: Path) -> None:
    corpus = gallica.corpus([DOC])

    first = corpus.fetch(tmp_path, text=True, alto=True, images=True, views=[10], image_width=300)
    second = corpus.fetch(tmp_path, text=True, alto=True, images=True, views=[10], image_width=300)

    item = first.items[0]
    assert item.status == "success", item.error
    assert [record.kind for record in item.artifacts] == ["metadata", "pagination", "text", "alto", "image"]
    assert all(record.source_url.startswith("https://openapi.bnf.fr/") for record in item.artifacts)
    assert second.items[0].status == "skipped"
