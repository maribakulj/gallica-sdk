"""What a corpus directory proves years later: the responses as received, what does not
exist as opposed to what failed, and where the list of documents comes from."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
from gateway_replay import FIXTURES, Replay

from gallica import Corpus, Gallica, SearchResults, Transport
from gallica.corpus import JOURNAL_NAME, RUNS_NAME
from gallica.parsing import parse_sru

DOC = "bpt6k5738219s"


def _gallica(handler: Any, *, strict: bool = False) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    transport = Transport(client=client, intervals={}, retries=0, sleeper=lambda _: None)
    return Gallica(transport=transport, strict=strict)


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_every_response_is_kept_as_received(tmp_path: Path) -> None:
    report = _gallica(Replay()).corpus([DOC]).fetch(
        tmp_path, text=True, alto=True, images=True, views=[10], image_width=200
    )
    (item,) = report.items
    fixtures = {
        "metadata": "oairecord.xml",
        "pagination": "pagination.xml",
        "text": "text_view.txt",
        "alto": "alto_prod.xml",
        "image": "iiif_image.jpg",
    }
    assert [record.kind for record in item.artifacts] == list(fixtures)
    for record in item.artifacts:
        received = (FIXTURES / fixtures[record.kind]).read_bytes()
        assert (tmp_path / str(record.received_path)).read_bytes() == received
        assert record.received_sha256 == hashlib.sha256(received).hexdigest()
        assert record.received_size == len(received)
        # The second file exists only when the SDK changed something, and says what.
        assert (record.received_path == record.path) == (record.transformation is None)
    changed = {record.kind: record.transformation for record in item.artifacts}
    assert changed == {
        "metadata": "oai-record",
        "pagination": None,
        "text": "plain-text",
        "alto": "xml-declaration-utf-8",
        "image": None,
    }
    identities = {record.kind: record.identity for record in item.artifacts}
    assert identities == {
        "metadata": "verified",
        "pagination": "verified",
        "text": "unverifiable",
        "alto": "partial",
        "image": "unverifiable",
    }
    # What the ALTO says of its OCR, and nothing for the others.
    ocr = {record.kind: (record.ocr_date, record.ocr_software) for record in item.artifacts}
    date, software = ocr.pop("alto")
    assert date == "2009-10-02" and software is not None and software.startswith("Isako")
    assert set(ocr.values()) == {(None, None)}
    journal = _lines(tmp_path / JOURNAL_NAME)
    assert [line["artifact"]["ocr_date"] for line in journal].count("2009-10-02") == 1
    again = _gallica(Replay()).corpus([DOC]).fetch(tmp_path, alto=True, views=[10])
    assert {record.ocr_date for record in again.items[0].artifacts if record.kind == "alto"} == {date}
    assert "raw_xml" not in json.loads(Path(str(item.metadata_path)).read_text(encoding="utf-8"))


def test_a_damaged_response_is_fetched_again(tmp_path: Path) -> None:
    corpus = _gallica(Replay()).corpus([DOC])
    corpus.fetch(tmp_path, alto=True, views=[10])
    received = tmp_path / f"documents/{DOC}/pages/10/alto.received.xml"
    original = received.read_bytes()
    received.write_bytes(original[:-1])
    assert Corpus.status(tmp_path).count("damaged") == 1
    replay = Replay()
    _gallica(replay).corpus([DOC]).fetch(tmp_path, alto=True, views=[10])
    assert [url.path.rpartition("/")[2] for url in replay.requested] == ["RequestDigitalElement"]
    assert received.read_bytes() == original and Corpus.status(tmp_path).complete


class _WithoutOcr(Replay):
    """The replayed document, with a pagination that says it has no OCR, and an ALTO
    service that agrees (``alto``: its HTTP status) or serves the file all the same."""

    def __init__(self, alto: int = 500) -> None:
        super().__init__()
        self.alto = alto

    def __call__(self, request: httpx.Request) -> httpx.Response:
        response = super().__call__(request)
        if "RequestDigitalElement" in request.url.path and self.alto != 200:
            return httpx.Response(self.alto, json={"status": self.alto})
        if "Pagination" not in request.url.path:
            return response
        body = response.content.replace(b"<hasContent>true", b"<hasContent>false")
        return httpx.Response(200, content=body, headers={"Content-Type": "text/xml"})


def test_a_document_without_ocr_is_complete_after_one_alto_request(tmp_path: Path) -> None:
    replay = _WithoutOcr()
    report = _gallica(replay).corpus([DOC]).fetch(
        tmp_path, text=True, alto=True, images=True, views=[10], image_width=200
    )
    (item,) = report.items
    assert item.status == "success" and item.failure_details == ()
    assert [(absence.kind, absence.reason, absence.views) for absence in item.absences] == [
        ("text", "no-ocr", 1),
        ("alto", "no-ocr", 1),
    ]
    evidence = "Pagination hasContent=false; ALTO of view 10: HTTP 500"
    assert {absence.evidence for absence in item.absences} == {evidence}
    assert [url.path.rpartition("/")[2] for url in replay.requested if "texte" in url.path] == [
        "RequestDigitalElement"
    ]
    status = Corpus.status(tmp_path)
    assert status.complete
    assert (status.count("absent"), status.count("stored"), status.count("failed")) == (2, 3, 0)
    assert [line["event"] for line in _lines(tmp_path / JOURNAL_NAME)].count("absent") == 2
    # Known absences are not asked for again, nor written again.
    replay = _WithoutOcr()
    again = _gallica(replay).corpus([DOC]).fetch(
        tmp_path, text=True, alto=True, images=True, views=[10], image_width=200
    )
    assert again.items[0].status == "skipped" and replay.requested == []
    assert [absence.evidence for absence in again.items[0].absences] == [evidence] * 2
    assert [line["event"] for line in _lines(tmp_path / JOURNAL_NAME)].count("absent") == 2


def test_ocr_that_the_pagination_denies_is_fetched(tmp_path: Path) -> None:
    """Seen in December 2026: hasContent=false, and the ALTO of every view served."""
    replay = _WithoutOcr(alto=200)
    report = _gallica(replay).corpus([DOC]).fetch(tmp_path, text=True, alto=True, views=[10])
    (item,) = report.items
    assert item.absences == () and item.failure_details == ()
    assert [record.kind for record in item.artifacts] == ["metadata", "pagination", "text", "alto"]
    # The ALTO asked for to settle the question is the one stored.
    assert [url.path for url in replay.requested].count(
        "/texte/ocr/gallica/1.0.0/RequestDigitalElement"
    ) == 1
    assert Corpus.status(tmp_path).complete


def test_an_absence_ends_when_the_ocr_appears(tmp_path: Path) -> None:
    corpus = _gallica(_WithoutOcr()).corpus([DOC])
    assert corpus.fetch(tmp_path, alto=True, views=[10]).items[0].absences
    later = _gallica(_WithoutOcr(alto=200)).corpus([DOC])
    assert later.fetch(tmp_path, alto=True, views=[10]).items[0].absences  # known: not asked
    (item,) = later.fetch(tmp_path, alto=True, views=[10], resume=False).items
    assert item.absences == () and len(item.alto_paths) == 1
    assert Corpus.status(tmp_path).count("absent") == 0
    (item,) = later.fetch(tmp_path, alto=True, views=[10]).items
    assert (item.status, item.absences) == ("skipped", ())


def test_no_absence_is_concluded_from_an_incident(tmp_path: Path) -> None:
    report = _gallica(_WithoutOcr(alto=503)).corpus([DOC]).fetch(tmp_path, alto=True, views=[10])
    (item,) = report.items
    assert item.absences == ()
    assert [failure.status_code for failure in item.failure_details] == [503]
    assert item.failure_details[0].retryable
    assert not Corpus.status(tmp_path).complete


def test_a_refused_alto_agrees_with_the_pagination(tmp_path: Path) -> None:
    """Sound recordings: hasContent=false, and 403 from the ALTO service."""
    report = _gallica(_WithoutOcr(alto=403)).corpus([DOC]).fetch(tmp_path, alto=True, views=[10])
    (absence,) = report.items[0].absences
    assert absence.evidence == "Pagination hasContent=false; ALTO of view 10: HTTP 403"


def test_a_view_that_does_not_exist_is_a_failure_even_without_ocr(tmp_path: Path) -> None:
    report = _gallica(_WithoutOcr()).corpus([DOC]).fetch(tmp_path, text=True, views=[10, 99999])
    (item,) = report.items
    assert [failure.error_type for failure in item.failure_details] == ["ViewNotFound"]
    assert [absence.views for absence in item.absences] == [1]
    status = Corpus.status(tmp_path)
    assert (status.count("absent"), status.count("failed")) == (1, 1)


def test_a_server_error_on_a_document_with_ocr_is_a_retryable_failure(tmp_path: Path) -> None:
    replay = Replay()

    def handler(request: httpx.Request) -> httpx.Response:
        if "RequestDigitalElement" in request.url.path:
            return httpx.Response(500, json={"status": 500})
        return replay(request)

    report = _gallica(handler).corpus([DOC]).fetch(tmp_path, alto=True, views=[10])
    (failure,) = report.items[0].failure_details
    assert (failure.error_type, failure.status_code, failure.retryable) == (
        "GallicaServerError",
        500,
        True,
    )


def test_a_view_without_text_is_empty_not_stored(tmp_path: Path) -> None:
    replay = Replay()

    def handler(request: httpx.Request) -> httpx.Response:
        if "texteBrut" in request.url.path:
            return httpx.Response(200, content=b"")
        return replay(request)

    report = _gallica(handler).corpus([DOC]).fetch(tmp_path, text=True, views=[10])
    record = report.items[0].artifacts[-1]
    assert (record.kind, record.outcome, record.size) == ("text", "empty", 0)
    status = Corpus.status(tmp_path)
    assert status.count("empty") == 1 and status.complete


def test_the_manifest_is_stored_on_request(tmp_path: Path) -> None:
    ark = "bpt6k127780h"
    report = _gallica(Replay()).corpus([ark]).fetch(tmp_path, metadata=False, iiif_manifest=True)
    (item,) = report.items
    stored = Path(str(item.iiif_manifest_path))
    assert stored.read_bytes() == (FIXTURES / "sound_manifest.json").read_bytes()
    assert item.artifacts[0].identity == "verified"
    assert Corpus.status(tmp_path).complete


def test_a_corpus_remembers_the_search_it_comes_from(tmp_path: Path) -> None:
    gallica = _gallica(Replay())
    walk = gallica.search_all('dc.title all "Etretat"', limit=3, page_size=3)
    corpus = gallica.corpus(walk)
    assert len(corpus) == 3 and corpus.selection is not None
    search = corpus.selection["search"]
    assert isinstance(search, dict)
    assert (search["query"], search["status"]) == ('dc.title all "Etretat"', "limited")
    list(corpus.fetch_iter(tmp_path, metadata=False, iiif_manifest=True))
    (started, _) = _lines(tmp_path / RUNS_NAME)
    assert started["selection"]["search"]["total_at_start"] == 311
    assert started["policy"] == {"intervals": {}}
    assert Corpus.status(tmp_path).selection == started["selection"]


def test_records_without_a_document_on_gallica_are_listed() -> None:
    results: SearchResults = parse_sru(
        (FIXTURES / "sru_partenaires.xml").read_bytes(), fallback_query="q"
    )
    corpus = _gallica(Replay()).corpus(results)
    assert len(corpus) == 0 and corpus.selection is not None
    assert corpus.selection["records"] == 3
    without = corpus.selection["without_ark"]
    assert isinstance(without, list) and without[0]["provenance"] == "e-rara.ch"


def test_an_empty_search_and_a_list_of_arks() -> None:
    empty = SearchResults(query="q", total=0, records=(), raw_xml="")
    selection = _gallica(Replay()).corpus(empty).selection
    assert selection is not None and selection["records"] == 0
    assert _gallica(Replay()).corpus([DOC]).selection is None


def test_strict_mode_is_part_of_the_plan(tmp_path: Path) -> None:
    runs = [
        _gallica(Replay(), strict=strict).corpus([DOC]).fetch_iter(tmp_path)
        for strict in (False, True)
    ]
    assert [run.plan["strict"] for run in runs] == [False, True]
    assert runs[0].plan_id != runs[1].plan_id
