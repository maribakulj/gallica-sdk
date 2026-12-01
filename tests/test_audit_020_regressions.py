"""Regression contracts for the 0.2.0 audit.

These tests deliberately assert the desired behavior rather than normalize
known defects into the public contract. On the audit baseline some fail.
No test contacts Gallica.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import Gallica, GallicaResponseError
from gallica.client import _validate_alto, _validate_image, _validate_iiif_manifest
from gallica.document import Page
from gallica.evidence import EvidenceAttestation, evidence_freshness
from gallica.parsing import parse_content_search, parse_oai_record, parse_sru


def test_sru_missing_counter_is_not_empty_search() -> None:
    with pytest.raises(GallicaResponseError):
        parse_sru("<searchRetrieveResponse/>", fallback_query="test")


def test_sru_diagnostic_is_not_empty_search() -> None:
    xml = """
    <searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">
        <numberOfRecords>0</numberOfRecords>
        <diagnostics>
            <diagnostic xmlns="http://www.loc.gov/zing/srw/diagnostic/">
                <uri>info:srw/diagnostic/1/10</uri>
                <message>Query syntax error</message>
            </diagnostic>
        </diagnostics>
    </searchRetrieveResponse>
    """
    with pytest.raises(GallicaResponseError):
        parse_sru(xml, fallback_query="invalid")


def test_sru_explicit_zero_is_a_valid_empty_search() -> None:
    result = parse_sru(
        "<searchRetrieveResponse><numberOfRecords>0</numberOfRecords>"
        "</searchRetrieveResponse>",
        fallback_query="test",
    )
    assert result.total == 0
    assert not result.records


def test_oai_missing_record_is_not_success() -> None:
    with pytest.raises(GallicaResponseError):
        parse_oai_record("<results/>", ark="bpt6k5738219s")


def test_content_search_missing_counter_is_not_empty_search() -> None:
    with pytest.raises(GallicaResponseError):
        parse_content_search("<results/>", fallback_query="test")


def test_content_search_explicit_zero_is_a_valid_empty_search() -> None:
    result = parse_content_search(
        '<results countResults="0"/>', fallback_query="test"
    )
    assert result.total == 0
    assert not result.items


def test_alto_root_alone_is_not_an_alto_document() -> None:
    response = httpx.Response(200, content=b"<alto/>")
    with pytest.raises(GallicaResponseError):
        _validate_alto(response)


def test_image_media_type_does_not_prove_image_content() -> None:
    response = httpx.Response(
        200, headers={"Content-Type": "image/jpeg"}, content=b"not an image"
    )
    with pytest.raises(GallicaResponseError):
        _validate_image(response)


def test_arbitrary_json_identifier_is_not_iiif_manifest() -> None:
    response = httpx.Response(200, json={"id": "https://example.org/object"})
    with pytest.raises(GallicaResponseError):
        _validate_iiif_manifest(response)


def test_interrupted_document_reuses_committed_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    interrupted = True

    def fake_alto(page: Page) -> bytes:
        calls.append(page.number)
        if page.number == 2 and interrupted:
            raise KeyboardInterrupt
        return (
            b'<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#">'
            b'<Layout><Page ID="P1" WIDTH="100" HEIGHT="100">'
            b"<PrintSpace/></Page></Layout></alto>"
        )

    monkeypatch.setattr(Page, "alto", fake_alto)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k5738219s"])
        with pytest.raises(KeyboardInterrupt):
            corpus.fetch(
                tmp_path, metadata=False, alto=True, views=[1, 2]
            )
        interrupted = False
        report = corpus.fetch(
            tmp_path, metadata=False, alto=True, views=[1, 2]
        )

    assert not report.failures
    assert calls == [1, 2, 2]


def test_distinct_image_variants_do_not_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_image(page: Page, *, width: int = 1000, fmt: str = "jpg") -> bytes:
        return f"{page.number}:{width}:{fmt}".encode()

    monkeypatch.setattr(Page, "image", fake_image)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k5738219s"])
        first = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=800
        )
        second = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=1000
        )

    assert not first.failures
    assert not second.failures
    first_path = Path(first.items[0].image_paths[0])
    second_path = Path(second.items[0].image_paths[0])
    assert first_path != second_path
    assert first_path.read_bytes() == b"1:800:jpg"
    assert second_path.read_bytes() == b"1:1000:jpg"


def test_future_observation_is_not_fresh() -> None:
    attestation: EvidenceAttestation = {
        "schema_version": "2.0",
        "generated_at": "2026-09-11T00:00:00Z",
        "commit": "a" * 40,
        "run_url": "https://example.org/run",
        "records": (
            {
                "evidence_id": "live.vertical_slice",
                "test_outcome": "passed",
                "service_outcome": "operational",
                "observed_at": "2026-09-11T00:00:00Z",
                "commit": "a" * 40,
                "run_url": "https://example.org/run",
                "confidence": "high",
            },
        ),
    }
    freshness = evidence_freshness(
        attestation=attestation, as_of=date(2026, 9, 10)
    )
    item = next(x for x in freshness if x["id"] == "live.vertical_slice")
    assert item["state"] != "fresh"
