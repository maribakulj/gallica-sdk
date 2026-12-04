"""Offline end-to-end tests replaying real responses captured from the BnF API gateway.

The fixtures in ``tests/fixtures/gateway`` were captured with
``scripts/capture_gateway_fixtures.py``; ``PROVENANCE.json`` records their URL, status,
media type and SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import Gallica, GallicaServerError, Transport
from gallica.routes import GATEWAY_URL

FIXTURES = Path(__file__).parent / "fixtures" / "gateway"
PROVENANCE = json.loads((FIXTURES / "PROVENANCE.json").read_text(encoding="utf-8"))
DOC = "bpt6k5738219s"
IMAGES_DOC = "btv1b8427279v"
PERIODICAL = "cb344551004"


def _key(url: httpx.URL) -> tuple[str, frozenset[tuple[str, str]]]:
    # startRecord=1 is SRU's default: a capture without it answers the same request.
    params = frozenset(item for item in url.params.multi_items() if item != ("startRecord", "1"))
    return url.path, params


def _by_url() -> dict[tuple[str, frozenset[tuple[str, str]]], dict[str, object]]:
    return {_key(httpx.URL(str(item["url"]))): item for item in PROVENANCE}


class Replay:
    """Serve recorded gateway responses and remember every requested URL."""

    def __init__(self) -> None:
        self.records = _by_url()
        self.requested: list[httpx.URL] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requested.append(request.url)
        record = self.records.get(_key(request.url))
        if record is None:
            return httpx.Response(599, text=f"no fixture for {request.url}")
        content = (FIXTURES / str(record["file"])).read_bytes()
        headers = {"Content-Type": str(record["content_type"])} if record["content_type"] else {}
        return httpx.Response(int(str(record["status"])), content=content, headers=headers)


@pytest.fixture
def replay() -> Replay:
    return Replay()


@pytest.fixture
def gallica(replay: Replay) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(replay))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def test_fixtures_match_their_recorded_checksums() -> None:
    assert PROVENANCE
    for item in PROVENANCE:
        content = (FIXTURES / str(item["file"])).read_bytes()
        assert hashlib.sha256(content).hexdigest() == item["sha256"], item["file"]
        assert str(item["url"]).startswith(GATEWAY_URL + "/")


def test_search(gallica: Gallica, replay: Replay) -> None:
    results = gallica.search('dc.title all "Etretat"', maximum_records=3)

    assert results.total > 0
    assert len(results) == 3
    assert all(record.title for record in results)
    assert len(results.arks) == 3
    assert replay.requested[-1].path == "/recherche/sru/gallica/1.0.0/sru"
    assert replay.requested[-1].params["startRecord"] == "1"
    assert replay.requested[-1].params["maximumRecords"] == "3"


def test_invalid_query_surfaces_the_service_error_reference(gallica: Gallica) -> None:
    with pytest.raises(GallicaServerError) as exc_info:
        gallica.search('dc.title all "', maximum_records=1)
    assert exc_info.value.status_code == 500
    assert exc_info.value.reference


def test_categories(gallica: Gallica) -> None:
    categories = gallica.categories('dc.title all "Etretat"')

    assert len(categories) > 0
    assert categories.categories
    assert all(value.approximate_count >= 0 for value in categories)


def test_metadata(gallica: Gallica) -> None:
    metadata = gallica.document(DOC).metadata()

    assert metadata.ark == DOC
    assert metadata.record.title
    assert metadata.record.ark == DOC
    assert metadata.ocr_quality is not None


def test_pagination(gallica: Gallica) -> None:
    pagination = gallica.document(DOC).pagination()

    assert pagination.image_views > 10
    assert len(pagination.pages) == pagination.image_views
    assert [page.order for page in pagination.pages[:3]] == [1, 2, 3]


def test_toc_is_tei(gallica: Gallica) -> None:
    toc = gallica.document(DOC).toc()

    assert toc.format == "tei"
    assert toc.well_formed is True
    assert "ETRETAT" in toc.raw


def test_periodical_issue(gallica: Gallica, replay: Replay) -> None:
    issues_xml = ET.fromstring((FIXTURES / "issues_1840.xml").read_bytes())
    first = next(element for element in issues_xml.iter() if element.tag.endswith("issue"))
    day = int(first.attrib["dayOfYear"])
    when = date.fromordinal(date(1840, 1, 1).toordinal() + day - 1)

    issue = gallica.periodical(PERIODICAL).issue(when)

    assert issue is not None
    assert issue.ark == first.attrib["ark"]
    assert replay.requested[-1].params["ark"] == f"ark:/12148/{PERIODICAL}/date"


def test_text_search_occurrences(gallica: Gallica, replay: Replay) -> None:
    results = gallica.document(DOC).search_text("falaises")

    assert results.total == len(results.items) > 0
    assert all(item.page_id and item.page_id.startswith("PAG_") for item in results)
    assert replay.requested[-1].path == "/occurence/texte/gallica/1.0.0/ContentSearch"


def test_text_search_positions(gallica: Gallica, replay: Replay) -> None:
    results = gallica.document(DOC).search_text("Etretat", page=10)

    item = results.items[0]
    assert item.page_width and item.page_height
    assert item.matches and item.matches[0].width > 0
    assert replay.requested[-1].path == "/position/texte/gallica/1.0.0/ContentSearch"


def test_page_text_is_plain_text(gallica: Gallica) -> None:
    text = gallica.document(DOC).page(10).text()

    assert text == "PLAGE D'ÉTRETAT"


def test_page_without_text_returns_empty_string(gallica: Gallica) -> None:
    assert gallica.document(DOC).page(99999).text() == ""


def test_alto_declared_encoding_is_corrected(gallica: Gallica) -> None:
    alto = gallica.document(DOC).page(10).alto()

    assert alto.startswith(b'<?xml version="1.0" encoding="UTF-8"')
    strings = [
        element.attrib["CONTENT"]
        for element in ET.fromstring(alto).iter()
        if element.tag.endswith("String")
    ]
    assert "D'ÉTRETAT" in strings


def test_iiif_alto_keeps_genuine_latin1(gallica: Gallica) -> None:
    alto = gallica.document(DOC).page(10).iiif_alto()

    assert alto.lower().startswith(b'<?xml version="1.0" encoding="iso-8859-1"')
    strings = [
        element.attrib["CONTENT"]
        for element in ET.fromstring(alto).iter()
        if element.tag.endswith("String")
    ]
    assert "D'ÉTRETAT" in strings


def test_iiif_image_info(gallica: Gallica) -> None:
    info = gallica.document(DOC).page(10).iiif_info()

    assert info.version == "3"
    assert info.width > 0 and info.height > 0
    assert info.identifier and info.identifier.endswith(f"{DOC}/f10")


def test_iiif_image(gallica: Gallica, replay: Replay) -> None:
    image = gallica.document(DOC).page(10).image(width=200)

    assert image.startswith(b"\xff\xd8\xff")
    assert replay.requested[-1].path.endswith("/f10/full/200,/0/default.jpg")


def test_iiif_manifest(gallica: Gallica) -> None:
    manifest = gallica.document(IMAGES_DOC).iiif_manifest()

    assert manifest.version == "3"
    assert manifest.canvas_count and manifest.canvas_count > 0
    assert manifest.identifier and IMAGES_DOC in manifest.identifier


def test_precomputed_thumbnail(gallica: Gallica, replay: Replay) -> None:
    image = gallica.document(IMAGES_DOC).page(1).precomputed_image("thumbnail")

    assert image.startswith(b"\xff\xd8\xff")
    assert replay.requested[-1].path == f"/image/gallica/1.0.0/ark:/12148/{IMAGES_DOC}/f1.thumbnail"


def test_precomputed_image_rejects_unknown_sizes(gallica: Gallica) -> None:
    with pytest.raises(ValueError, match="thumbnail"):
        gallica.document(IMAGES_DOC).page(1).precomputed_image("huge")  # type: ignore[arg-type]


def test_no_request_targets_the_gallica_website(gallica: Gallica, replay: Replay) -> None:
    document = gallica.document(DOC)
    document.metadata()
    document.pagination()
    document.page(10).alto()
    document.page(10).image(width=200)

    assert replay.requested
    assert all(url.host == "openapi.bnf.fr" for url in replay.requested)


def test_no_source_file_targets_the_gallica_website() -> None:
    source = Path(__file__).parents[1] / "src" / "gallica"
    legacy = re.compile(r"gallica\.bnf\.fr/(?!ark:)")
    offenders = [
        f"{path.name}:{number}"
        for path in sorted(source.glob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if legacy.search(line)
    ]
    assert offenders == []
