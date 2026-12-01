from __future__ import annotations

from datetime import date

import httpx
import pytest

from gallica import DublinCoreRecord, Gallica, GallicaResponseError, parse_identifier
from gallica.ark import normalize_ark
from gallica.parsing import parse_pagination
from gallica.transport import Transport


@pytest.mark.parametrize(
    ("suffix", "view"),
    [("/f42", 42), ("/f42.item", 42), ("/f42n3.texteBrut", None),
     ("/date", None), (".texteBrut", None), ("?x=1", None), ("#fragment", None)],
)
def test_qualified_identifiers_are_preserved_not_silently_normalized(
    suffix: str, view: int | None
) -> None:
    uri = f"ark:/12148/bpt6k1{suffix}"
    identifier = parse_identifier(f"https://gallica.bnf.fr/{uri}")
    assert identifier.ark == "bpt6k1"
    assert identifier.qualifier == suffix
    assert identifier.uri == uri
    assert identifier.view == view
    with pytest.raises(ValueError, match="qualified"):
        normalize_ark(uri)
    with Gallica() as g:
        with pytest.raises(ValueError, match="qualified"):
            g.document(uri)
        with pytest.raises(ValueError, match="qualified"):
            g.corpus([uri])
        with pytest.raises(ValueError, match="qualified"):
            g.periodical(uri)


def test_dublin_core_explicitly_projects_document_and_preserves_original_identifier() -> None:
    uri = "https://gallica.bnf.fr/ark:/12148/bpt6k1/f42.item"
    record = DublinCoreRecord({"identifier": (uri,)})
    assert record.ark == "bpt6k1"
    assert record.identifiers == (uri,)


def test_non_gallica_url_is_not_an_identifier() -> None:
    with pytest.raises(ValueError):
        parse_identifier("https://example.test/ark:/12148/bpt6k1")


@pytest.mark.parametrize("number", [0, -1, True, 1.5])
def test_view_rejects_non_positive_or_non_integer_orders(number: int) -> None:
    with Gallica() as g, pytest.raises(ValueError, match="integer"):
        g.document("bpt6k1").view(number)


def test_views_follow_explicit_orders_not_printed_labels_or_count() -> None:
    xml = (
        "<livre><structure><nbVueImages>8</nbVueImages></structure>"
        "<pages><page><numero>IV</numero><ordre>2</ordre></page>"
        "<page><numero>IV</numero><ordre>7</ordre></page></pages></livre>"
    )
    urls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        urls.append(request.url.path)
        return httpx.Response(200, text=xml)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http_client,
        Gallica(transport=Transport(client=http_client, intervals={})) as g,
    ):
        document = g.document("bpt6k1")
        assert document.view(7) == document.page(7)
        assert not urls
        assert [view.number for view in document.views()] == [2, 7]
        assert urls == ["/services/Pagination"]


def test_duplicate_pagination_order_is_not_a_valid_view_listing() -> None:
    xml = (
        "<livre><structure><nbVueImages>2</nbVueImages></structure>"
        "<pages><page><ordre>1</ordre></page><page><ordre>1</ordre></page></pages></livre>"
    )
    with pytest.raises(GallicaResponseError, match="duplicate"):
        parse_pagination(xml)


def test_issues_preserve_multiplicity_and_service_order() -> None:
    xml = (
        '<issues><issue ark="ark:/12148/bpt6k1" dayOfYear="60"/>'
        '<issue ark="ark:/12148/bpt6k2" dayOfYear="60"/>'
        '<issue ark="ark:/12148/bpt6k1" dayOfYear="60"/>'
        '<issue ark="ark:/12148/bpt6k3" dayOfYear="61"/></issues>'
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.params["date"] == "2024"
        return httpx.Response(200, text=xml)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http_client,
        Gallica(transport=Transport(client=http_client, intervals={})) as g,
    ):
        periodical = g.periodical("cb1")
        assert [(when, doc.ark) for when, doc in periodical.issues(2024)] == [
            (date(2024, 2, 29), "bpt6k1"), (date(2024, 2, 29), "bpt6k2"),
            (date(2024, 3, 1), "bpt6k3"),
        ]
        assert [doc.ark for doc in periodical.issues_on(date(2024, 2, 29))] == [
            "bpt6k1", "bpt6k2"
        ]
        with pytest.raises(GallicaResponseError, match="multiple issues"):
            periodical.issue(date(2024, 2, 29))
        unique = periodical.issue(date(2024, 3, 1))
        assert unique is not None and unique.ark == "bpt6k3"
        assert periodical.issue(date(2024, 3, 2)) is None


@pytest.mark.parametrize(
    "entry",
    [
        '<issue dayOfYear="60"/>',
        '<issue ark="bpt6k1"/>',
        '<issue ark="bpt6k1" dayOfYear="0"/>',
        '<issue ark="bpt6k1" dayOfYear="366"/>',
        '<issue ark="bpt6k1" dayOfYear="bad"/>',
        '<issue ark="bpt6k1/f2" dayOfYear="60"/>',
    ],
)
def test_malformed_issue_is_not_confirmed_absence(entry: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=f"<issues>{entry}</issues>")

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http_client,
        Gallica(transport=Transport(client=http_client, intervals={})) as g,
        pytest.raises(GallicaResponseError, match="Issues entry"),
    ):
        g.periodical("cb1").issue(date(2023, 3, 1))
