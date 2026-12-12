"""Edge cases of response validation (gallica.parsing): every refusal is a typed
error with a precise message, every tolerated variant is read as served."""

from __future__ import annotations

import pytest

from gallica import GallicaResponseError
from gallica.parsing import (
    _parse_content_search_json,
    _xml_text,
    parse_content_search,
    parse_oai_record,
    parse_pagination,
    parse_sru,
    read_oai_record,
)

SRW = 'xmlns:srw="http://www.loc.gov/zing/srw/"'
DC = 'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'


def _sru(body: str, total: str = "1") -> str:
    return f"<srw:searchRetrieveResponse {SRW} {DC}><srw:numberOfRecords>{total}</srw:numberOfRecords>{body}</srw:searchRetrieveResponse>"


def _record(dc: str) -> str:
    return (
        f"<srw:records><srw:record><srw:recordData>{dc}</srw:recordData></srw:record></srw:records>"
    )


def test_raw_text_falls_back_to_latin1() -> None:
    assert _xml_text(b"<a>\xe9</a>") == "<a>é</a>"
    assert _xml_text("déjà") == "déjà"


def test_sru_refusals_and_tolerances() -> None:
    with pytest.raises(GallicaResponseError, match="^SRU numberOfRecords must be non-negative$"):
        parse_sru(_sru("", total="-1"), fallback_query="q")
    with pytest.raises(GallicaResponseError, match="^SRU record 0 has no Dublin Core data$"):
        parse_sru(_sru(_record("<x/>")), fallback_query="q")
    dc = "<oai_dc:dc><dc:title>  </dc:title><dc:title>Titre</dc:title><dc:identifier>https://gallica.bnf.fr/ark:/12148/bpt6k1</dc:identifier></oai_dc:dc>"
    body = "<srw:extraResponseData>autre chose</srw:extraResponseData>" + _record(dc)
    results = parse_sru(_sru(body), fallback_query="q")
    assert results.total_uncollapsed is None
    assert results.records[0].values("title") == ("Titre",)


def _oai(results: str) -> str:
    return f"<results {DC}>{results}</results>"


def test_oai_header_identifier() -> None:
    def signals(header: str) -> tuple[str, ...]:
        dc = "<oai_dc:dc><dc:title>t</dc:title></oai_dc:dc>"
        return read_oai_record(_oai(header + dc), ark="bpt6k1")[1].signals

    assert signals("<header><datestamp>x</datestamp></header>") == ()
    assert signals("<header><identifier> </identifier></header>") == ()
    first = "<header><identifier> oai:bnf.fr:gallica/ark:/12148/bpt6k1 </identifier></header>"
    second = "<header><identifier>oai:bnf.fr:gallica/ark:/12148/bpt6k2</identifier></header>"
    assert signals("<x/>" + first + second) == ("header/identifier=bpt6k1",)


def test_oai_record_reads_first_top_level_value_and_ignores_other_relations() -> None:
    dc = (
        "<oai_dc:dc><dc:identifier>https://gallica.bnf.fr/ark:/12148/bpt6k1</dc:identifier>"
        "<dc:relation>Voir aussi : autre chose</dc:relation></oai_dc:dc>"
    )
    metadata = parse_oai_record(
        _oai(f"<typedoc>monographie</typedoc><typedoc>autre</typedoc>{dc}"), ark="bpt6k1"
    )
    assert (metadata.document_type, metadata.catalogue_ark) == ("monographie", None)


def _content(items: str, total: str = "1") -> str:
    return f'<results countResults="{total}"><items>{items}</items></results>'


def test_content_search_xml_refusals() -> None:
    with pytest.raises(GallicaResponseError, match="^ContentSearch p_width is not an integer$"):
        parse_content_search(_content("<item><p_width>large</p_width></item>"), fallback_query="q")
    with pytest.raises(
        GallicaResponseError, match="^ContentSearch altoidstring lacks an OCR identifier$"
    ):
        parse_content_search(
            _content(
                '<item><altoid><altoidstring hpos="1" vpos="1" width="1" height="1"> </altoidstring></altoid></item>'
            ),
            fallback_query="q",
        )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{not json", "^ContentSearch response is not valid JSON$"),
        ("{} ", "^ContentSearch countResults is not a non-negative integer$"),
        ('{"countResults": true}', "^ContentSearch countResults is not a non-negative integer$"),
        ('{"countResults": 1}', "^ContentSearch items is not an array$"),
        ('{"countResults": 1, "items": ["x"]}', "^ContentSearch item 0 is not an object$"),
    ],
)
def test_content_search_json_refusals(payload: str, message: str) -> None:
    with pytest.raises(GallicaResponseError, match=message):
        parse_content_search(payload, fallback_query="q")


def test_content_search_json_without_items() -> None:
    assert parse_content_search('{"countResults": 0}', fallback_query="q").items == ()


def test_json_that_is_not_an_object_is_refused() -> None:
    # parse_content_search only routes bodies starting with "{" to the JSON reader;
    # the reader still refuses anything else on its own.
    with pytest.raises(
        GallicaResponseError, match="^ContentSearch JSON response is not an object$"
    ):
        _parse_content_search_json("[1]", fallback_query="q")


def _pagination(structure: str, pages: str = "") -> str:
    return f"<livre><structure>{structure}</structure><pages>{pages}</pages></livre>"


def _page(order: str) -> str:
    return f"<page><ordre>{order}</ordre></page>"


@pytest.mark.parametrize(
    ("views", "orders", "anomaly"),
    [
        ("0", (), "no image or sound view is announced"),
        ("2", (1, 1), "the same rank is given to several pages"),
        ("2", (1, 3), "the ranks are not the sequence 1, 2, 3…"),
        ("3", (1, 2), "2 pages are listed but 3 views announced"),
    ],
)
def test_an_irregular_pagination_keeps_its_counts(
    views: str, orders: tuple[int, ...], anomaly: str
) -> None:
    """No page number is attached to a view that may not be its own."""
    body = _pagination(f"<nbVueImages>{views}</nbVueImages>", "".join(_page(str(o)) for o in orders))
    pagination = parse_pagination(body)
    assert pagination.anomalies == (anomaly,)
    assert pagination.image_views == int(views) and pagination.pages == ()


def test_pagination_refusals() -> None:
    with pytest.raises(
        GallicaResponseError, match="^Pagination response does not contain structure$"
    ):
        parse_pagination("<livre><pages/></livre>")
    with pytest.raises(
        GallicaResponseError, match="^Pagination page does not contain a valid ordre$"
    ):
        parse_pagination(_pagination("<nbVueImages>1</nbVueImages>", _page("0")))
    with pytest.raises(GallicaResponseError, match="^Pagination hasToc is not a boolean$"):
        parse_pagination(
            _pagination("<nbVueImages>1</nbVueImages><hasToc>oui</hasToc>", _page("1"))
        )
    assert (
        parse_pagination(
            _pagination("<nbVueImages>1</nbVueImages><hasToc>False</hasToc>", _page("1"))
        ).has_toc
        is False
    )
