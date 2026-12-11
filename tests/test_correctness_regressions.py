"""One regression test per correctness bug fixed before 1.0."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import (
    Gallica,
    GallicaError,
    GallicaIncompleteResultsError,
    GallicaQueryError,
    GallicaResponseError,
    Transport,
)
from gallica.ark import normalize_ark

SRU_NS = (
    'xmlns:srw="http://www.loc.gov/zing/srw/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'
)


def _record(ark: str) -> str:
    return (
        "<srw:record><srw:recordData><oai_dc:dc>"
        f"<dc:title>{ark}</dc:title>"
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>"
        "</oai_dc:dc></srw:recordData></srw:record>"
    )


def _sru(total: str | None, arks: list[str], extra: str = "") -> bytes:
    counter = "" if total is None else f"<srw:numberOfRecords>{total}</srw:numberOfRecords>"
    records = "".join(_record(ark) for ark in arks)
    return (
        f"<srw:searchRetrieveResponse {SRU_NS}>{counter}{extra}"
        f"<srw:records>{records}</srw:records></srw:searchRetrieveResponse>"
    ).encode()


def _gallica(handler: Callable[[httpx.Request], httpx.Response]) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def _always(content: bytes, content_type: str = "application/xml") -> Gallica:
    return _gallica(
        lambda request: httpx.Response(200, content=content, headers={"Content-Type": content_type})
    )


def test_sru_diagnostic_is_a_query_error_not_an_empty_success() -> None:
    diagnostic = (
        "<srw:diagnostics><diag:diagnostic xmlns:diag='http://www.loc.gov/zing/srw/diagnostic/'>"
        "<diag:uri>info:srw/diagnostic/1/10</diag:uri><diag:message>Query syntax error</diag:message>"
        "</diag:diagnostic></srw:diagnostics>"
    )
    with pytest.raises(GallicaQueryError, match="Query syntax error"):
        _always(_sru("0", [], diagnostic)).search('dc.title all "', maximum_records=1)


def test_sru_without_record_count_is_rejected() -> None:
    with pytest.raises(GallicaResponseError, match="numberOfRecords"):
        _always(_sru(None, ["bpt6k1"])).search("x", maximum_records=1)


def test_sru_with_more_records_than_announced_is_rejected() -> None:
    with pytest.raises(GallicaResponseError, match="more records"):
        _always(_sru("1", ["bpt6k1", "bpt6k2"])).search("x", maximum_records=2)


def test_oai_record_without_dublin_core_is_an_error() -> None:
    with pytest.raises(GallicaResponseError, match="Dublin Core"):
        _always(b"<results><nqamoyen>99</nqamoyen></results>").document("bpt6k1").metadata()


def test_oai_record_of_another_document_is_an_error() -> None:
    xml = (
        b'<results xmlns:dc="http://purl.org/dc/elements/1.1/" '
        b'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"><oai_dc:dc>'
        b"<dc:identifier>https://gallica.bnf.fr/ark:/12148/bpt6k999</dc:identifier>"
        b"</oai_dc:dc></results>"
    )
    with pytest.raises(GallicaResponseError, match="bpt6k999"):
        _always(xml).document("bpt6k1").metadata()


def test_oai_record_listing_the_requested_ark_among_several_is_accepted() -> None:
    xml = (
        b'<results xmlns:dc="http://purl.org/dc/elements/1.1/" '
        b'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"><oai_dc:dc>'
        b"<dc:identifier>https://gallica.bnf.fr/ark:/12148/cb32798952c/date</dc:identifier>"
        b"<dc:identifier>https://gallica.bnf.fr/ark:/12148/bpt6k1.item</dc:identifier>"
        b"</oai_dc:dc></results>"
    )
    assert _always(xml).document("bpt6k1").metadata().record.gallica_arks == ("cb32798952c", "bpt6k1")


def test_content_search_without_count_is_rejected() -> None:
    with pytest.raises(GallicaResponseError, match="countResults"):
        _always(b"<results><items/></results>").document("bpt6k1").search_text("x")


def test_search_all_reports_a_traversal_that_stops_early() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["startRecord"] == "1":
            return httpx.Response(200, content=_sru("5", ["bpt6k1", "bpt6k2"]))
        return httpx.Response(200, content=_sru("5", []))

    iterator = _gallica(handler).search_all("x", page_size=2)
    assert [record.ark for record in (next(iterator), next(iterator))] == ["bpt6k1", "bpt6k2"]
    with pytest.raises(GallicaIncompleteResultsError) as exc_info:
        next(iterator)
    assert (exc_info.value.expected, exc_info.value.received) == (5, 2)


def test_search_all_rejects_a_service_that_ignores_start_record() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sru("10", ["bpt6k1", "bpt6k2"]))

    with pytest.raises(GallicaIncompleteResultsError, match="earlier page") as raised:
        list(_gallica(handler).search_all("x", page_size=2))
    assert (raised.value.expected, raised.value.received) == (10, 2)


def test_search_all_rejects_overlapping_pages() -> None:
    pages = {"1": ["bpt6k1", "bpt6k2"], "3": ["bpt6k2", "bpt6k3"]}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sru("4", pages[request.url.params["startRecord"]]))

    with pytest.raises(GallicaIncompleteResultsError, match="overlap"):
        list(_gallica(handler).search_all("x", page_size=2))


def test_identical_records_within_one_page_are_kept() -> None:
    record = "<srw:record><srw:recordData><oai_dc:dc><dc:title>Sans titre</dc:title></oai_dc:dc></srw:recordData></srw:record>"
    body = (
        f'<srw:searchRetrieveResponse {SRU_NS}><srw:numberOfRecords>2</srw:numberOfRecords>'
        f"<srw:records>{record}{record}</srw:records></srw:searchRetrieveResponse>"
    ).encode()

    records = list(_always(body).search_all("x", page_size=2))

    assert len(records) == 2


def test_identical_text_hits_within_one_page_are_kept() -> None:
    item = "<item><p_id>PAG_1</p_id><content>la falaise</content></item>"
    body = f'<results countResults="2"><query>x</query><items>{item}{item}</items></results>'

    items = list(_always(body.encode()).document("bpt6k1").search_text_all("x"))

    assert len(items) == 2


def test_search_all_rejects_a_total_that_changes() -> None:
    totals = {"1": "5", "3": "3"}

    def handler(request: httpx.Request) -> httpx.Response:
        start = request.url.params["startRecord"]
        arks = ["bpt6k1", "bpt6k2"] if start == "1" else ["bpt6k3"]
        return httpx.Response(200, content=_sru(totals[start], arks))

    with pytest.raises(GallicaIncompleteResultsError, match="changed from 5 to 3"):
        list(_gallica(handler).search_all("x", page_size=2))


def test_text_search_all_rejects_overlapping_pages() -> None:
    def item(page: str) -> str:
        return f"<item><p_id>{page}</p_id><content>x</content></item>"

    pages = {"1": ["PAG_1", "PAG_2"], "3": ["PAG_2", "PAG_3"]}

    def handler(request: httpx.Request) -> httpx.Response:
        items = "".join(item(page) for page in pages[request.url.params.get("startResult", "1")])
        body = f'<results countResults="4"><query>x</query><items>{items}</items></results>'
        return httpx.Response(200, content=body.encode())

    with pytest.raises(GallicaIncompleteResultsError, match="overlap"):
        list(_gallica(handler).document("bpt6k1").search_text_all("x"))


def test_search_all_with_limit_below_total_ends_cleanly() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sru("100", ["bpt6k1", "bpt6k2"]))

    assert len(list(_gallica(handler).search_all("x", limit=2, page_size=2))) == 2


def test_text_search_announcing_results_without_items_is_reported() -> None:
    xml = b'<results countResults="15"><query>x</query><items/></results>'
    with pytest.raises(GallicaIncompleteResultsError) as exc_info:
        list(_always(xml).document("bpt6k1").search_text_all("x"))
    assert (exc_info.value.expected, exc_info.value.received) == (15, 0)


@pytest.mark.parametrize(
    "value",
    [
        "hello",
        "services",
        "SRU",
        "SRU/x",
        "https://gallica.bnf.fr/services/engine/search/sru",
        "https://example.org/ark:/12148/bpt6k5738219s",
        "https://example.org/gallica.bnf.fr/ark:/12148/bpt6k5738219s",
        "https://catalogue.bnf.fr/ark:/12148/cb344551004",
        "gallica.bnf.fr?x=/ark:/12148/bpt6k5738219s",
        "6bpt5738219s",
        "bpt6k5738219s extra",
        "openapi.bnf.fr.evil.com/ark:/12148/bpt6k5738219s",
        "",
    ],
)
def test_normalize_ark_rejects_values_that_are_not_gallica_arks(value: str) -> None:
    with pytest.raises(ValueError, match="Invalid Gallica ARK"):
        normalize_ark(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("bpt6k5738219s", "bpt6k5738219s"),
        ("ark:/12148/cb344551004/date", "cb344551004"),
        ("cb32798952c/date", "cb32798952c"),
        ("bpt6k5738219s/f1.item", "bpt6k5738219s"),
        ("bpt6k5738219s.texteBrut", "bpt6k5738219s"),
        ("https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item", "bpt6k5738219s"),
        ("http://www.gallica.bnf.fr/ark:/12148/bpt6k5738219s", "bpt6k5738219s"),
        ("gallica.bnf.fr/ark:/12148/bpt6k5738219s.r=Etretat", "bpt6k5738219s"),
        ("https://gallica.bnf.fr/iiif/ark:/12148/btv1b8427279v/f1/info.json", "btv1b8427279v"),
        (
            "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/ark:/12148/btv1b8427279v/f1/info.json",
            "btv1b8427279v",
        ),
    ],
)
def test_normalize_ark_accepts_gallica_forms(value: str, expected: str) -> None:
    assert normalize_ark(value) == expected


@pytest.mark.parametrize(
    ("views", "error"), [([True], TypeError), ([1, 2.5], TypeError), (["3"], TypeError), ([0], ValueError)]
)
def test_corpus_rejects_views_that_are_not_positive_integers(
    tmp_path: Path, views: list[object], error: type[Exception]
) -> None:
    corpus = Gallica(transport=Transport(intervals={})).corpus(["bpt6k1"])
    with pytest.raises(error, match="view"):
        corpus.fetch(tmp_path, metadata=False, alto=True, views=views)  # type: ignore[arg-type]


@pytest.mark.parametrize(("width", "error"), [(True, TypeError), (2.5, TypeError), (0, ValueError)])
def test_corpus_rejects_image_widths_that_are_not_positive_integers(
    tmp_path: Path, width: object, error: type[Exception]
) -> None:
    corpus = Gallica(transport=Transport(intervals={})).corpus(["bpt6k1"])
    with pytest.raises(error, match="image_width"):
        corpus.fetch(tmp_path, images=True, views=[1], image_width=width)  # type: ignore[arg-type]


def test_page_number_must_be_an_integer() -> None:
    document = Gallica(transport=Transport(intervals={})).document("bpt6k1")
    with pytest.raises(TypeError):
        document.page(True)


def test_document_repr_does_not_expose_the_client() -> None:
    document = Gallica(transport=Transport(intervals={})).document("bpt6k1")
    assert repr(document) == "Document(ark='bpt6k1')"
    assert repr(document.page(2)) == "Page(ark='bpt6k1', number=2)"


ISSUES_1937 = (
    b'<issues><issue ark="bpt6k111" dayOfYear="84"/><issue ark="bpt6k222" dayOfYear="84"/>'
    b'<issue ark="bpt6k333" dayOfYear="85"/></issues>'
)


def test_periodical_lists_every_edition_of_a_day() -> None:
    calls: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if "date" not in request.url.params:
            return httpx.Response(200, content=b"<issues><year>1938</year><year>1937</year></issues>")
        return httpx.Response(200, content=ISSUES_1937)

    periodical = _gallica(handler).periodical("cb32798952c")

    assert periodical.years() == (1937, 1938)
    assert [doc.ark for doc in periodical.issues_on(date(1937, 3, 25))] == ["bpt6k111", "bpt6k222"]
    assert periodical.issue(date(1937, 3, 26)) is not None
    assert periodical.issue(date(1937, 3, 27)) is None
    with pytest.raises(GallicaError, match="2 issues"):
        periodical.issue(date(1937, 3, 25))
    # One request for the years, one for 1937: later lookups reuse the year listing.
    assert len(calls) == 2


def test_issue_listings_cache_is_bounded() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params["date"])
        return httpx.Response(200, content=b"<issues/>")

    gallica = _gallica(handler)
    periodical = gallica.periodical("cb32798952c")
    for year in range(1800, 1870):
        periodical.issues(year)
    periodical.issues(1869)  # still cached
    periodical.issues(1800)  # evicted, fetched again

    assert len(gallica._issues_cache) == 64
    assert calls.count("1869") == 1
    assert calls.count("1800") == 2


@pytest.mark.parametrize(
    ("page_id", "view"),
    [("PAG_64", 64), ("PAG_00000010", 10), ("PAG_0", None), ("PAG_x", None), ("F64", None), (None, None)],
)
def test_content_search_item_view_is_the_number_of_its_page_id(page_id: str | None, view: int | None) -> None:
    from gallica import ContentSearchItem

    item = ContentSearchItem(page_id=page_id, content_html=None, alto_id=None, score=None)
    assert item.view == view
