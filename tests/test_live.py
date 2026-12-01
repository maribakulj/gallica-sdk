from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import Gallica, GallicaResponseError
from gallica.evidence import record_live_evidence

pytestmark = pytest.mark.live


@contextmanager
def _probe(evidence_id: str) -> Iterator[None]:
    """Record successful validation or explicit runner denial; retain failures."""
    try:
        yield
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            record_live_evidence(
                evidence_id,
                service_outcome="environment-limited",
                detail="HTTP 403 from this runner",
            )
        raise
    else:
        record_live_evidence(evidence_id, service_outcome="operational")


def test_public_gallica_sru_search() -> None:
    with _probe("live.sru_search"), Gallica() as gallica:
        results = gallica.search('gallica all "Verdun"', maximum_records=1)
        assert results.total > 0
        assert len(results) == 1
        assert results.records[0].title is not None
        assert results.records[0].ark is not None
        assert "searchRetrieveResponse" in results.raw_xml


def test_public_gallica_pagination() -> None:
    with _probe("live.pagination"), Gallica() as gallica:
        doc = gallica.document("bpt6k5738219s")
        pagination = doc.pagination()
        assert pagination.image_views == 374
        assert pagination.first_displayed_page == 12
        assert pagination.has_toc is True
        assert pagination.toc_location == 328
        assert pagination.has_content is True
        assert pagination.digital_id == "bpt6k5738219s"
        assert pagination.pages
        assert pagination.pages[0].order == 1
        assert doc.page_count() == pagination.image_views


def test_public_gallica_toc() -> None:
    with _probe("live.toc"), Gallica() as gallica:
        toc = gallica.document("bpt6k97540464").toc()
        assert toc.format == "tei"
        assert "TEI.2" in toc.raw or "<TEI" in toc.raw


def test_public_gallica_oai_record() -> None:
    with _probe("live.oai_record"), Gallica() as gallica:
        doc = gallica.document("bpt6k5738219s")
        metadata = doc.metadata()
        assert metadata.ark == "bpt6k5738219s"
        assert metadata.record.identifiers
        assert "results" in metadata.raw_xml


def test_public_gallica_alto() -> None:
    with _probe("live.alto"), Gallica() as gallica:
        alto = gallica.document("bpt6k5619759j").page(3).alto()
        assert len(alto) > 1000


def test_public_gallica_iiif_info() -> None:
    with _probe("live.iiif_info"), Gallica() as gallica:
        info = gallica.document("btv1b53066668g").page(1).iiif_info()
        assert info.width > 1000
        assert info.height > 1000
        # Do not freeze a historical missing protocol marker as a requirement.
        assert info.version in {"2", "3", "unknown"}
        assert info.raw_json


def test_public_gallica_iiif_image() -> None:
    with _probe("live.iiif_image"), Gallica() as gallica:
        image = gallica.document("btv1b53066668g").page(1).image(width=1000)
        assert len(image) > 1000


def test_public_gallica_text_access() -> None:
    with Gallica() as gallica:
        text_doc = gallica.document("bpt6k5460422k")
        try:
            text = text_doc.text()
            assert len(text) > 100
            assert len(text_doc.page(1).text()) > 10
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 403:
                raise
            record_live_evidence(
                "live.text_access",
                service_outcome="environment-limited",
                detail="texteBrut returned HTTP 403 from this runner",
            )
            return
        except GallicaResponseError as exc:
            if "anti-bot challenge" not in str(exc):
                raise
            record_live_evidence(
                "live.text_access",
                service_outcome="environment-limited",
                detail="texteBrut returned the detected Gallica anti-bot challenge from this runner",
            )
            return
    record_live_evidence("live.text_access", service_outcome="operational")


def test_public_gallica_content_search() -> None:
    with _probe("live.content_search"), Gallica() as gallica:
        text_doc = gallica.document("bpt6k5460422k")
        search = text_doc.search_text("hugo", start_result=1)
        assert search.total >= 1
        assert len(search) >= 1
        assert search.items[0].page_id is not None
        assert search.items[0].content_html is not None
        assert "results" in search.raw_xml.lower()


def test_public_gallica_content_geometry() -> None:
    with _probe("live.content_geometry"), Gallica() as gallica:
        text_doc = gallica.document("bpt6k5460422k")
        geometry = text_doc.search_text("hugo", page=173)
        assert geometry.total == 1
        assert len(geometry.items) == 1
        geometry_item = geometry.items[0]
        assert geometry_item.page_id == "PAG_173"
        assert geometry_item.page_width == 1153
        assert geometry_item.page_height == 2138
        assert geometry_item.matches
        assert geometry_item.matches[0].alto_id
        assert geometry_item.matches[0].width > 0
        assert geometry_item.matches[0].height > 0


def test_public_gallica_content_pagination() -> None:
    with _probe("live.content_pagination"), Gallica() as gallica:
        text_doc = gallica.document("bpt6k5460422k")
        lazy_items = list(text_doc.search_text_all("hugo", limit=3))
        assert len(lazy_items) == 3
        assert all(item.page_id is not None for item in lazy_items)


def test_public_gallica_issues() -> None:
    with _probe("live.issues"), Gallica() as gallica:
        issue = gallica.periodical("cb32798952c").issue(date(1937, 3, 25))
        assert issue is not None
        assert issue.ark == "bpt6k5509212w"


def test_public_gallica_corpus_v1(tmp_path: Path) -> None:
    with Gallica() as gallica:
        corpus = gallica.corpus(["ark:/12148/bpt6k5460422k", "bpt6k5460422k"])
        assert len(corpus) == 1
        report = corpus.fetch(tmp_path, metadata=True, text=False, resume=True)
        assert len(report.successes) == 1
        assert not report.failures

        document_dir = tmp_path / "documents" / "bpt6k5460422k"
        metadata = json.loads((document_dir / "metadata.json").read_text(encoding="utf-8"))
        assert metadata["ark"] == "bpt6k5460422k"
        assert metadata["fields"]

        second = corpus.fetch(tmp_path, metadata=True, text=False, resume=True)
        assert len(second.skipped) == 1
        assert len((tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()) == 1

    record_live_evidence("live.corpus_document", service_outcome="operational")


def test_public_gallica_corpus_page_artifacts(tmp_path: Path) -> None:
    with Gallica() as gallica:
        corpus = gallica.corpus(["bpt6k5619759j"])
        report = corpus.fetch(
            tmp_path,
            metadata=False,
            alto=True,
            images=True,
            views=[3],
            image_width=800,
            resume=True,
        )
        assert len(report.successes) == 1
        page_dir = tmp_path / "documents" / "bpt6k5619759j" / "pages" / "3"
        assert len((page_dir / "alto.xml").read_bytes()) > 1000
        assert len((page_dir / "image-800.jpg").read_bytes()) > 1000

        second = corpus.fetch(
            tmp_path,
            metadata=False,
            alto=True,
            images=True,
            views=[3],
            image_width=800,
            resume=True,
        )
        assert len(second.skipped) == 1

    record_live_evidence("live.corpus_pages", service_outcome="operational")
