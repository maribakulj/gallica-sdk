"""SRU records keep their position, ARK and extra data; walks report (roadmap E1, E2)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import (
    Gallica,
    GallicaIdentityError,
    GallicaIncompleteResultsError,
    GallicaResponseError,
    GallicaServerError,
    SearchStatus,
    Transport,
)
from gallica.parsing import parse_sru

SRU = (Path(__file__).resolve().parent / "fixtures" / "gateway" / "sru_search.xml").read_bytes()


def test_real_page() -> None:
    page = parse_sru(SRU, fallback_query="q")
    assert [item.position for item in page.records] == [1, 2, 3]
    assert page.records[0].ark == "btv1b8442486p"
    assert page.records[0].document_type == "cartes"
    assert page.records[0].ocr_quality == 0.0
    assert page.records[0].first_indexation_date == date(2011, 7, 11)
    assert page.records[0].extra["provenance"] == "Gallica"
    assert page.arks == tuple(record.ark for record in page)
    assert (page.total, page.total_uncollapsed, page.next_record_position) == (311, 377, 4)


def test_positions_are_absolute() -> None:
    # The gateway numbers records from 0 in every page; nextRecordPosition is absolute.
    body = SRU.replace(b"<srw:nextRecordPosition>4<", b"<srw:nextRecordPosition>54<")
    page = parse_sru(body, fallback_query="q", start_record=51)
    assert [item.position for item in page.records] == [51, 52, 53]


def test_records_out_of_order() -> None:
    body = SRU.replace(b"<srw:recordPosition>1<", b"<srw:recordPosition>2<", 1)
    with pytest.raises(GallicaResponseError, match="recordPosition 2 where 1 was expected"):
        parse_sru(body, fallback_query="q")


def test_next_record_position_must_follow() -> None:
    body = SRU.replace(b"<srw:nextRecordPosition>4<", b"<srw:nextRecordPosition>5<")
    with pytest.raises(GallicaResponseError, match="nextRecordPosition is 5"):
        parse_sru(body, fallback_query="q")


def test_uri_and_identifier_must_agree() -> None:
    body = SRU.replace(b"<uri>btv1b8442486p</uri>", b"<uri>btv1b10588710b</uri>", 1)
    first, *others = parse_sru(body, fallback_query="q").records
    assert first.ark is None and "btv1b10588710b" in str(first.problem)
    # One bad record does not make the others unreadable.
    assert all(record.ark and record.problem is None for record in others)
    transport = Transport(
        client=httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
        ),
        intervals={},
    )
    assert Gallica(transport=transport).search("q").without_ark == (first,)
    with pytest.raises(GallicaIdentityError, match="record 1: uri .* disagree"):
        Gallica(transport=transport, strict=True).search("q")


def test_uri_must_be_an_ark() -> None:
    body = SRU.replace(b"<uri>btv1b8442486p</uri>", b"<uri>hello</uri>", 1)
    record = parse_sru(body, fallback_query="q").records[0]
    assert (record.ark, record.problem) == (None, "uri is not an ARK: 'hello'")


def test_record_without_uri() -> None:
    body = SRU.replace(b"<uri>btv1b8442486p</uri>", b"", 1)
    assert parse_sru(body, fallback_query="q").records[0].ark == "btv1b8442486p"  # dc:identifier


@pytest.mark.parametrize("value", [b"nan", b"101", b"-1", b"x"])
def test_ocr_quality_is_a_percentage(value: bytes) -> None:
    body = SRU.replace(b"<nqamoyen>0.0</nqamoyen>", b"<nqamoyen>" + value + b"</nqamoyen>", 1)
    assert value.decode() in [
        record.extra["nqamoyen"]
        for record in parse_sru(body, fallback_query="q").records
        if record.ocr_quality is None
    ]


# --- walks ----------------------------------------------------------------


def _page(arks: list[str], *, total: int, start: int) -> bytes:
    """An SRU page served by the gateway, with ranks from 0 and an absolute next position."""
    records = "".join(
        "<srw:record><srw:recordData><oai_dc:dc>"
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>"
        f"</oai_dc:dc></srw:recordData><srw:recordPosition>{rank}</srw:recordPosition>"
        f"<srw:extraRecordData><uri>{ark}</uri></srw:extraRecordData></srw:record>"
        for rank, ark in enumerate(arks)
    )
    following = start + len(arks)
    nxt = (
        f"<srw:nextRecordPosition>{following}</srw:nextRecordPosition>"
        if following <= total
        else ""
    )
    return (
        '<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/" '
        'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<srw:numberOfRecords>{total}</srw:numberOfRecords><srw:records>{records}</srw:records>"
        f"{nxt}</srw:searchRetrieveResponse>"
    ).encode()


class Index:
    """A fake SRU index whose content and total can change between requests."""

    def __init__(self, arks: list[str]) -> None:
        self.arks = arks
        self.requests: list[dict[str, str]] = []
        self.total_override: int | None = None
        self.after_requests: dict[int, list[str]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append(params)
        arks = self.after_requests.get(len(self.requests), self.arks)
        self.arks = arks
        start, count = int(params["startRecord"]), int(params["maximumRecords"])
        total = self.total_override if self.total_override is not None else len(arks)
        return httpx.Response(
            200, content=_page(arks[start - 1 : start - 1 + count], total=total, start=start)
        )


def _gallica(index: Index, *, strict: bool = False) -> Gallica:
    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(index)), intervals={})
    return Gallica(transport=transport, strict=strict)


ARKS = [f"bpt6k{n}" for n in range(100, 107)]


def test_complete_walk_and_report() -> None:
    index = Index(ARKS)
    walk = _gallica(index).search_all("q", page_size=3, collapsing=False)
    assert walk.report is None
    items = list(walk)
    assert [item.position for item in items] == list(range(1, 8))
    assert [item.ark for item in items] == ARKS
    report = walk.report
    assert report is not None
    assert (report.status, report.received, report.total_at_start, report.total_at_end) == (
        SearchStatus.COMPLETE,
        7,
        7,
        7,
    )
    assert report.collapsing is False and report.anomalies == ()
    assert report.started_at <= report.finished_at
    assert [r["startRecord"] for r in index.requests] == ["1", "4", "7", "1"]
    assert {r["collapsing"] for r in index.requests} == {"false"}


def test_a_limit_below_the_total_is_not_complete() -> None:
    index = Index(ARKS)
    walk = _gallica(index).search_all("q", page_size=3, limit=4)
    assert len(list(walk)) == 4
    assert walk.report is not None
    assert (walk.report.status, walk.report.received, walk.report.total_at_end) == (
        SearchStatus.LIMITED,
        4,
        None,
    )
    assert walk.report.next_record == 5
    assert index.requests[0]["collapsing"] == "true"
    assert len(index.requests) == 2


def test_a_limit_above_the_total_is_complete() -> None:
    walk = _gallica(Index(ARKS)).search_all("q", page_size=3, limit=50)
    assert len(list(walk)) == 7
    assert walk.report is not None
    assert (walk.report.status, walk.report.next_record) == (SearchStatus.COMPLETE, None)


def test_a_failed_request_interrupts_then_the_walk_goes_on() -> None:
    index = Index(ARKS)
    down = [True]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["startRecord"] == "4" and down[0]:
            return httpx.Response(500)
        return index(request)

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)), intervals={})
    walk = Gallica(transport=transport).search_all("q", page_size=3)
    received = [next(walk).ark for _ in range(3)]
    for _ in range(2):  # asking again is not a clean end
        with pytest.raises(GallicaServerError):
            next(walk)
    assert walk.report is not None
    assert (walk.report.status, walk.report.received) == (SearchStatus.INCOMPLETE, 3)
    assert walk.report.next_record == 4 and "GallicaServerError" in walk.report.anomalies[0]
    down[0] = False
    received += [item.ark for item in walk]
    assert received == ARKS
    assert walk.report.status is SearchStatus.COMPLETE and walk.report.received == 7


def test_an_incoherent_walk_never_ends_cleanly() -> None:
    index = Index(ARKS)
    index.total_override = 9
    walk = _gallica(index).search_all("q", page_size=3)
    with pytest.raises(GallicaIncompleteResultsError):
        list(walk)
    with pytest.raises(GallicaIncompleteResultsError):
        next(walk)


def test_start_record_takes_up_an_interrupted_walk() -> None:
    walk = _gallica(Index(ARKS)).search_all("q", page_size=3, start_record=5)
    assert [item.ark for item in walk] == ARKS[4:]
    assert walk.report is not None
    assert (walk.report.status, walk.report.start_record) == (SearchStatus.COMPLETE, 5)
    assert list(walk) == []  # a finished walk stays finished
    beyond = _gallica(Index(ARKS)).search_all("q", start_record=8)
    assert list(beyond) == []


def test_total_changed_at_the_end_is_drift() -> None:
    index = Index(ARKS)
    index.after_requests[4] = ARKS + ["bpt6k200"]
    walk = _gallica(index).search_all("q", page_size=3)
    assert len(list(walk)) == 7
    assert walk.report is not None
    assert walk.report.status is SearchStatus.COMPLETE_WITH_DRIFT
    assert walk.report.total_at_end == 8
    assert walk.report.anomalies == ("total changed from 7 to 8 by the end of the walk",)


def test_non_adjacent_repetition_is_incomplete() -> None:
    index = Index(ARKS)
    # Between the second and third page, the index reorders: a first-page record returns.
    index.after_requests[3] = ARKS[:6] + [ARKS[0]]
    walk = _gallica(index).search_all("q", page_size=3)
    with pytest.raises(GallicaIncompleteResultsError, match="earlier page"):
        list(walk)
    assert walk.report is not None
    assert (walk.report.status, walk.report.received) == (SearchStatus.INCOMPLETE, 6)
    assert re.search("earlier page", walk.report.anomalies[0])


def test_early_end_is_incomplete() -> None:
    index = Index(ARKS)
    index.total_override = 9
    walk = _gallica(index).search_all("q", page_size=3)
    with pytest.raises(
        GallicaIncompleteResultsError, match="announced 9 records but stopped after 7"
    ):
        list(walk)
    assert walk.report is not None and walk.report.status is SearchStatus.INCOMPLETE


def test_collapsing_must_be_a_boolean() -> None:
    with pytest.raises(TypeError):
        _gallica(Index(ARKS)).search("q", collapsing="no")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        _gallica(Index(ARKS)).search_all("q", collapsing=1)  # type: ignore[arg-type]


def test_a_date_qualified_identifier_does_not_contradict_the_uri() -> None:
    title = b"<dc:identifier>https://gallica.bnf.fr/ark:/12148/cb34428663h/date</dc:identifier>"
    body = SRU.replace(b"<uri>btv1b8442486p</uri>", b"<uri>bpt6k6361334q</uri>", 1)
    body = body.replace(
        b"https://gallica.bnf.fr/ark:/12148/btv1b8442486p", b"https://gallica.bnf.fr/ark:/12148/cb34428663h/date", 1
    )
    assert title in body
    assert parse_sru(body, fallback_query="q").records[0].ark == "bpt6k6361334q"


def test_a_foreign_oai_uri_is_a_record_without_ark_but_a_gallica_one_is_checked() -> None:
    foreign = SRU.replace(b"<uri>btv1b8442486p</uri>", b"<uri>oai:www.e-rara.ch:1</uri>", 1)
    assert parse_sru(foreign, fallback_query="q").records[0].ark is None
    gallica = SRU.replace(b"<uri>btv1b8442486p</uri>", b"<uri>oai:bnf.fr:gallica/ark:/12148/nope!</uri>", 1)
    assert "uri is not an ARK" in str(parse_sru(gallica, fallback_query="q").records[0].problem)
    assert parse_sru(foreign, fallback_query="q").records[0].problem is None


def test_a_walk_goes_on_past_a_bad_record_and_says_so() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["startRecord"])
        count = int(request.url.params["maximumRecords"])
        page = _page(ARKS[start - 1 : start - 1 + count], total=len(ARKS), start=start)
        return httpx.Response(200, content=page.replace(b"<uri>bpt6k103</uri>", b"<uri>?</uri>"))

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)), intervals={})
    walk = Gallica(transport=transport).search_all("q", page_size=3)
    records = list(walk)
    assert len(records) == len(ARKS) and [r.position for r in records if r.ark is None] == [4]
    assert walk.report is not None and walk.report.status is SearchStatus.COMPLETE
    assert walk.report.anomalies == ("record 4: uri is not an ARK: '?'",)
