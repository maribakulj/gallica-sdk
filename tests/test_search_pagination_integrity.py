from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from gallica import Gallica, GallicaResponseError
from gallica.transport import Transport


def sru_xml(total: int, names: list[str], *, next_position: str = "", positions: str = "") -> str:
    records = "".join(
        '<record><recordData><oai_dc:dc>'
        f'<dc:title>{name}</dc:title><dc:identifier>https://gallica.bnf.fr/ark:/12148/{name}</dc:identifier>'
        '</oai_dc:dc></recordData>' + positions + '</record>'
        for name in names
    )
    return (
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
        f'<numberOfRecords>{total}</numberOfRecords><records>{records}</records>'
        f'{next_position}</searchRetrieveResponse>'
    )


def content_xml(total: int, names: list[str]) -> str:
    items = "".join(
        f'<item><p_id>{name}</p_id><content>{name}</content></item>' for name in names
    )
    return f'<results countResults="{total}"><items>{items}</items></results>'


@pytest.fixture
def client_for_pages():
    from contextlib import contextmanager

    @contextmanager
    def make(pages: list[str]):
        payloads = iter(pages)
        offsets: list[int] = []

        def respond(request: httpx.Request) -> httpx.Response:
            offset = request.url.params.get("startRecord") or request.url.params.get("startResult")
            offsets.append(int(offset or "1"))
            return httpx.Response(200, text=next(payloads))

        with (
            httpx.Client(transport=httpx.MockTransport(respond)) as http,
            Gallica(transport=Transport(client=http, intervals={})) as gallica,
        ):
            yield gallica, offsets

    return make


def iterate(gallica: Gallica, service: str, *, limit: int | None = None) -> Iterator[object]:
    if service == "SRU":
        yield from gallica.search_all("test", page_size=2, limit=limit)
    else:
        yield from gallica.document("bpt6k1").search_text_all("test", limit=limit)


@pytest.mark.parametrize("service", ["SRU", "ContentSearch"])
def test_short_nonterminal_pages_continue_and_zero_is_valid(client_for_pages, service: str) -> None:
    xml = sru_xml if service == "SRU" else content_xml
    with client_for_pages([xml(3, ["bpt6k1"]), xml(3, ["bpt6k2", "bpt6k3"])]) as (g, offsets):
        assert len(list(iterate(g, service))) == 3
        assert offsets == [1, 2]
    with client_for_pages([xml(0, [])]) as (g, offsets):
        assert list(iterate(g, service)) == []
        assert offsets == [1]


@pytest.mark.parametrize("service", ["SRU", "ContentSearch"])
@pytest.mark.parametrize(
    ("second_total", "second_names", "message"),
    [
        (4, [], "empty page"),
        (3, ["bpt6k3"], "advertised total changed"),
        (5, ["bpt6k3"], "advertised total changed"),
        (4, ["bpt6k1", "bpt6k2"], "repeated result page"),
        (3, ["bpt6k3", "bpt6k4"], "exceeds advertised total"),
    ],
)
def test_traversal_never_silently_accepts_inconsistent_second_page(
    client_for_pages, service: str, second_total: int, second_names: list[str], message: str
) -> None:
    xml = sru_xml if service == "SRU" else content_xml
    with client_for_pages([
        xml(4, ["bpt6k1", "bpt6k2"]), xml(second_total, second_names)
    ]) as (g, offsets):
        iterator = iterate(g, service)
        next(iterator)
        next(iterator)
        with pytest.raises(GallicaResponseError, match=message):
            next(iterator)
        assert offsets == [1, 3]


@pytest.mark.parametrize("service", ["SRU", "ContentSearch"])
def test_explicit_limit_does_not_fetch_unneeded_page(client_for_pages, service: str) -> None:
    xml = sru_xml if service == "SRU" else content_xml
    with client_for_pages([xml(100, ["bpt6k1"])]) as (g, offsets):
        assert len(list(iterate(g, service, limit=1))) == 1
        assert offsets == [1]


def test_sru_valid_continuation_and_record_positions(client_for_pages) -> None:
    with client_for_pages([
        sru_xml(2, ["bpt6k1"], next_position="<nextRecordPosition>2</nextRecordPosition>",
                positions="<recordPosition>1</recordPosition>"),
        sru_xml(2, ["bpt6k2"], positions="<recordPosition>2</recordPosition>"),
    ]) as (g, offsets):
        assert len(list(g.search_all("test", page_size=1))) == 2
        assert offsets == [1, 2]


@pytest.mark.parametrize(
    "marker",
    [
        "<nextRecordPosition>1</nextRecordPosition>",
        "<nextRecordPosition>3</nextRecordPosition>",
        "<nextRecordPosition>0</nextRecordPosition>",
        "<nextRecordPosition>bad</nextRecordPosition>",
        "<nextRecordPosition>2</nextRecordPosition><nextRecordPosition>2</nextRecordPosition>",
    ],
)
def test_sru_invalid_continuation_is_rejected(client_for_pages, marker: str) -> None:
    with (
        client_for_pages([sru_xml(3, ["bpt6k1"], next_position=marker)]) as (g, _),
        pytest.raises(GallicaResponseError, match="nextRecordPosition"),
    ):
        g.search("test", maximum_records=1)


def test_sru_record_position_cannot_disagree_with_offset(client_for_pages) -> None:
    with (
        client_for_pages([sru_xml(5, ["bpt6k1"], positions="<recordPosition>1</recordPosition>")])
        as (g, _),
        pytest.raises(GallicaResponseError, match="recordPosition"),
    ):
        g.search("test", start_record=2)


def test_sru_terminal_page_cannot_advertise_continuation(client_for_pages) -> None:
    with (
        client_for_pages([sru_xml(1, ["bpt6k1"], next_position="<nextRecordPosition>2</nextRecordPosition>")])
        as (g, _),
        pytest.raises(GallicaResponseError, match="nextRecordPosition"),
    ):
        g.search("test", maximum_records=1)


@pytest.mark.parametrize("service", ["SRU", "ContentSearch"])
def test_returned_page_cannot_exceed_request_or_service_cap(client_for_pages, service: str) -> None:
    xml = sru_xml if service == "SRU" else content_xml
    names = [f"bpt6k{i}" for i in range(1, 12)]
    with (
        client_for_pages([xml(20, names)]) as (g, _),
        pytest.raises(GallicaResponseError, match="more items"),
    ):
        next(iterate(g, service))
