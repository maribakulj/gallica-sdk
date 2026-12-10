"""Exact behaviour of response validation (gallica.parsing), written against the
mutants that survived the first mutation run: messages, bounds, which element wins."""

from __future__ import annotations

import pytest

from gallica import GallicaIdentityError, GallicaQueryError, GallicaResponseError
from gallica.identity import IdentityStatus
from gallica.parsing import (
    oai_header_identifier,
    parse_content_search,
    parse_oai_record,
    parse_pagination,
    parse_sru,
    plain_text,
)

NS = (
    'xmlns:srw="http://www.loc.gov/zing/srw/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'
)
LATIN1 = b'<?xml version="1.0" encoding="iso-8859-1"?>'


def _dc(*arks: str) -> str:
    ids = "".join(
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>" for ark in arks
    )
    return f"<oai_dc:dc>{ids}</oai_dc:dc>"


def _record(dc: str, extra: str = "") -> str:
    return f"<srw:record><srw:recordData>{dc}</srw:recordData><srw:extraRecordData>{extra}</srw:extraRecordData></srw:record>"


def _sru(body: str, *, total: str = "1") -> str:
    return f"<srw:searchRetrieveResponse {NS}><srw:numberOfRecords>{total}</srw:numberOfRecords>{body}</srw:searchRetrieveResponse>"


# SRU ------------------------------------------------------------------------


def test_sru_fields_and_echoed_query() -> None:
    body = (
        "<srw:echoedSearchRetrieveRequest><srw:query> dc.title all x </srw:query>"
        "<srw:query>second</srw:query></srw:echoedSearchRetrieveRequest>"
        "<srw:other>text</srw:other>"
        f"<srw:records>{_record(_dc('bpt6k1'))}</srw:records>"
        "<srw:nextRecordPosition>12</srw:nextRecordPosition>"
    )
    xml = _sru(body, total="20")
    results = parse_sru(xml, fallback_query="fallback", start_record=11)
    assert (results.query, results.start_record, results.next_record_position) == (
        "dc.title all x",
        11,
        12,
    )
    assert results.raw_xml == xml
    assert parse_sru(_sru(""), fallback_query="fallback").query == "fallback"


def test_sru_only_namespaced_records_count() -> None:
    body = f"<srw:records>{_record(_dc('bpt6k1'))}</srw:records><record>not a record</record>"
    assert len(parse_sru(_sru(body), fallback_query="q").records) == 1


def test_sru_decollapser_is_read_from_extra_response_data_only() -> None:
    escaped = "&lt;numberOfRecordsDecollapser&gt;5&lt;/numberOfRecordsDecollapser&gt;"
    elsewhere = _sru(
        f"<srw:records>{_record(_dc('bpt6k1'))}</srw:records><srw:echo>{escaped}</srw:echo>"
    )
    assert parse_sru(elsewhere, fallback_query="q").total_uncollapsed is None
    there = _sru(f"<srw:extraResponseData>{escaped}</srw:extraResponseData>")
    assert parse_sru(there, fallback_query="q").total_uncollapsed == 5


def test_sru_extra_record_data() -> None:
    extra = "<uri>https://gallica.bnf.fr/ark:/12148/bpt6k1</uri><nqamoyen>100</nqamoyen><typedoc/>"
    (item,) = parse_sru(
        _sru(f"<srw:records>{_record(_dc('bpt6k1'), extra)}</srw:records>"), fallback_query="q"
    ).records
    assert item.extra == {
        "uri": "https://gallica.bnf.fr/ark:/12148/bpt6k1",
        "nqamoyen": "100",
        "typedoc": "",
    }
    assert item.ocr_quality == 100.0
    zero = _record(_dc("bpt6k1"), "<nqamoyen>0</nqamoyen>")
    assert (
        parse_sru(_sru(f"<srw:records>{zero}</srw:records>"), fallback_query="q")
        .records[0]
        .ocr_quality
        == 0.0
    )


@pytest.mark.parametrize("value", ["100.5", "-0.1", "inf", "nan"])
def test_sru_quality_outside_0_100(value: str) -> None:
    body = f"<srw:records>{_record(_dc('bpt6k1'), f'<nqamoyen>{value}</nqamoyen>')}</srw:records>"
    with pytest.raises(GallicaResponseError, match="nqamoyen is not a percentage"):
        parse_sru(_sru(body), fallback_query="q")


def test_sru_exact_messages() -> None:
    with pytest.raises(
        GallicaResponseError, match="^SRU response must contain exactly one numberOfRecords$"
    ):
        parse_sru(_sru("", total=""), fallback_query="q")
    with pytest.raises(
        GallicaResponseError, match="^SRU returned more records than numberOfRecords$"
    ):
        parse_sru(
            _sru(f"<srw:records>{_record(_dc('bpt6k1'))}</srw:records>", total="0"),
            fallback_query="q",
        )
    with pytest.raises(
        GallicaResponseError,
        match="^SRU nextRecordPosition is 9, but startRecord 3 plus 1 records gives 4$",
    ):
        body = f"<srw:records>{_record(_dc('bpt6k1'))}</srw:records><srw:nextRecordPosition>9</srw:nextRecordPosition>"
        parse_sru(_sru(body, total="9"), fallback_query="q", start_record=3)
    with pytest.raises(GallicaResponseError, match="^SRU nextRecordPosition is not an integer$"):
        parse_sru(_sru("<srw:nextRecordPosition>x</srw:nextRecordPosition>"), fallback_query="q")
    with pytest.raises(GallicaResponseError, match="^SRU recordPosition is not an integer$"):
        record = (
            "<srw:record><srw:recordPosition>x</srw:recordPosition><srw:recordData>"
            + _dc("bpt6k1")
            + "</srw:recordData></srw:record>"
        )
        parse_sru(_sru(f"<srw:records>{record}</srw:records>"), fallback_query="q")
    with pytest.raises(GallicaResponseError, match="^SRU recordPosition is not an integer$"):
        record = (
            "<srw:record><srw:recordPosition/><srw:recordData>"
            + _dc("bpt6k1")
            + "</srw:recordData></srw:record>"
        )
        parse_sru(_sru(f"<srw:records>{record}</srw:records>"), fallback_query="q")


def test_sru_diagnostics() -> None:
    diagnostic = (
        "<srw:diagnostics><diag:diagnostic xmlns:diag='http://www.loc.gov/zing/srw/diagnostic/'>"
        "<diag:uri>info:srw/diagnostic/1/10</diag:uri><diag:message>Syntax</diag:message>"
        "<diag:details>near x</diag:details><diag:other>ignored</diag:other></diag:diagnostic></srw:diagnostics>"
    )
    with pytest.raises(
        GallicaQueryError, match="^SRU diagnostic: info:srw/diagnostic/1/10 Syntax near x$"
    ):
        parse_sru(_sru(diagnostic), fallback_query="q")
    empty = "<srw:diagnostics><diagnostic><message/></diagnostic></srw:diagnostics>"
    with pytest.raises(GallicaQueryError, match="^SRU diagnostic: unspecified$"):
        parse_sru(_sru(empty), fallback_query="q")


def test_sru_identity_contradiction() -> None:
    extra = "<uri>https://gallica.bnf.fr/ark:/12148/bpt6k2</uri>"
    body = f"<srw:records>{_record(_dc('bpt6k1', 'bpt6k3'), extra)}</srw:records>"
    with pytest.raises(
        GallicaIdentityError, match="^SRU record 5: uri bpt6k2 and dc:identifier disagree$"
    ) as caught:
        parse_sru(_sru(body, total="9"), fallback_query="q", start_record=5)
    assert caught.value.evidence.status is IdentityStatus.CONTRADICTED  # type: ignore[attr-defined]
    assert caught.value.evidence.signals == ("uri=bpt6k2", "dc:identifier=bpt6k1,bpt6k3")  # type: ignore[attr-defined]


# OAIRecord -------------------------------------------------------------------


def _oai(inner: str) -> str:
    return f"<results {NS}>{inner}</results>"


def test_oai_first_dublin_core_and_empty_values() -> None:
    xml = _oai(
        "<header><datestamp/><setSpec>a</setSpec><setSpec> </setSpec></header>"
        f"<typedoc/>{_dc('bpt6k1')}{_dc('bpt6k9')}"
    )
    metadata = parse_oai_record(xml, ark="bpt6k1")
    assert metadata.record.gallica_arks == ("bpt6k1",)
    assert (
        metadata.datestamp,
        metadata.set_specs,
        metadata.document_type,
        metadata.ocr_quality,
    ) == (
        None,
        ("a",),
        None,
        None,
    )
    assert metadata.raw_xml == xml


@pytest.mark.parametrize(
    ("value", "accepted"),
    [("0", True), ("100", True), ("100.5", False), ("-0.1", False), ("inf", False)],
)
def test_oai_quality_bounds(value: str, accepted: bool) -> None:
    xml = _oai(f"<nqamoyen>{value}</nqamoyen>{_dc('bpt6k1')}")
    if accepted:
        assert parse_oai_record(xml, ark="bpt6k1").ocr_quality == float(value)
    else:
        with pytest.raises(GallicaResponseError, match="^OAIRecord nqamoyen is not a percentage"):
            parse_oai_record(xml, ark="bpt6k1")


def test_oai_exact_errors() -> None:
    with pytest.raises(
        GallicaResponseError, match="^OAIRecord response does not contain a Dublin Core record$"
    ):
        parse_oai_record(_oai(""), ark="bpt6k1")
    with pytest.raises(GallicaIdentityError) as caught:
        parse_oai_record(_oai(_dc("bpt6k2", "bpt6k3")), ark="bpt6k1")
    assert caught.value.evidence.status is IdentityStatus.CONTRADICTED  # type: ignore[attr-defined]
    assert caught.value.evidence.signals == ("dc:identifier=bpt6k2,bpt6k3",)  # type: ignore[attr-defined]


def test_header_identifier_of_mislabelled_bytes() -> None:
    xml = LATIN1 + "<r><header><identifier>oai:é</identifier></header></r>".encode()
    assert oai_header_identifier(xml) == "oai:é"


# ContentSearch ----------------------------------------------------------------


def test_content_search_xml_exact() -> None:
    xml = (
        '<results countResults="1"><query> Etretat </query><items><item score="1.5"><query>no</query>'
        "<p_width>10</p_width><p_height>20</p_height></item></items></results>"
    )
    results = parse_content_search(xml, fallback_query="q")
    assert (results.query, results.items[0].page_height, results.raw_xml) == ("Etretat", 20, xml)
    assert (
        parse_content_search(
            '<results countResults="0"><x>text</x></results>', fallback_query="q"
        ).query
        == "q"
    )
    with pytest.raises(GallicaResponseError, match="^ContentSearch response lacks countResults$"):
        parse_content_search("<results/>", fallback_query="q")
    with pytest.raises(
        GallicaResponseError, match="^ContentSearch countResults is not an integer$"
    ):
        parse_content_search('<results countResults="x"/>', fallback_query="q")
    with pytest.raises(GallicaResponseError, match="^ContentSearch score is not numeric$"):
        parse_content_search(
            '<results countResults="1"><item score="x"/></results>', fallback_query="q"
        )
    with pytest.raises(GallicaResponseError, match="^ContentSearch p_height is not an integer$"):
        parse_content_search(
            '<results countResults="1"><item><p_height>x</p_height></item></results>',
            fallback_query="q",
        )
    with pytest.raises(GallicaResponseError, match="^ContentSearch altoidstring lacks hpos$"):
        parse_content_search(
            '<results countResults="1"><item><altoidstring>A</altoidstring></item></results>',
            fallback_query="q",
        )
    with pytest.raises(
        GallicaResponseError, match="^ContentSearch altoidstring lacks an OCR identifier$"
    ):
        parse_content_search(
            '<results countResults="1"><item><altoidstring hpos="1" vpos="1" width="1" height="1"/></item></results>',
            fallback_query="q",
        )


def test_content_search_json_exact() -> None:
    payload = '  {"countResults": 2, "query": " Etretat ", "items": [{"id": "", "content": ""}, {"id": "PAG_1", "content": "<p>x</p>"}]}'
    results = parse_content_search(payload, fallback_query="q")
    assert results.query == "Etretat" and results.raw_xml == payload
    assert [(i.page_id, i.content_html) for i in results.items] == [
        (None, None),
        ("PAG_1", "<p>x</p>"),
    ]
    assert (
        parse_content_search(b'{"countResults": 0, "query": " "}', fallback_query="q").query == "q"
    )
    assert (
        parse_content_search(b'{"countResults": 0, "query": 3}', fallback_query="q").raw_xml
        == '{"countResults": 0, "query": 3}'
    )
    other = parse_content_search(
        '{"countResults": 1, "items": [{"id": 5, "content": 6}]}', fallback_query="q"
    )
    assert (other.items[0].page_id, other.items[0].content_html) == (None, None)


# Pagination -------------------------------------------------------------------


def _pagination(structure: str, pages: str = "") -> str:
    return f"<livre><structure>{structure}</structure><pages>{pages}</pages></livre>"


def test_sound_documents() -> None:
    sound = parse_pagination(_pagination("<nbVueImages>0</nbVueImages><nbVueAudio>3</nbVueAudio>"))
    assert (sound.image_views, sound.audio_views) == (0, 3)
    with pytest.raises(
        GallicaResponseError, match="^Pagination response does not contain a valid nbVueImages$"
    ):
        parse_pagination(_pagination("<nbVueImages>1</nbVueImages><nbVueAudio>-1</nbVueAudio>"))
    mixed = parse_pagination(
        _pagination(
            "<nbVueImages>2</nbVueImages><nbVueAudio>0</nbVueAudio>",
            "<page><ordre>1</ordre></page><page><ordre>2</ordre></page>",
        )
    )
    assert mixed.audio_views == 0
    with pytest.raises(
        GallicaResponseError, match="^Pagination response does not contain a valid nbVueImages$"
    ):
        parse_pagination(_pagination("<nbVueImages>-1</nbVueImages>"))


def test_pagination_exact() -> None:
    page = "<page><ordre>1</ordre><numero/><image_width>1</image_width></page>"
    xml = _pagination("<nbVueImages>1</nbVueImages>", page)
    pagination = parse_pagination(xml)
    assert (pagination.pages[0].number, pagination.pages[0].width) == (None, 1)
    assert pagination.raw_content == xml.encode("utf-8") and pagination.raw_xml == xml
    with pytest.raises(GallicaResponseError, match="^Pagination view 2 has image_height 0$"):
        pages = "<page><ordre>1</ordre></page><page><ordre>2</ordre><image_height>0</image_height></page>"
        parse_pagination(_pagination("<nbVueImages>2</nbVueImages>", pages))
    mislabelled = (
        LATIN1
        + _pagination(
            "<nbVueImages>1</nbVueImages><idUPN>é</idUPN>", "<page><ordre>1</ordre></page>"
        ).encode()
    )
    assert parse_pagination(mislabelled).digital_id == "é"


# Plain text -------------------------------------------------------------------


def test_plain_text_exact() -> None:
    assert (
        plain_text("  un <br/>deux\rtrois\r\nquatre  <br/></BR>  page 2 ")
        == "  un\ndeux\ntrois\nquatre\fpage 2"
    )
    assert plain_text("\n\nligne\n\n") == "ligne"
    assert plain_text("a  \nb  ") == "a\nb"
    assert plain_text("XaX\n") == "XaX"


def test_content_search_json_raw_text_is_decoded() -> None:
    payload = '{"countResults": 0, "query": "Étretat"}'
    results = parse_content_search(payload.encode("utf-8"), fallback_query="q")
    assert (results.raw_xml, results.query) == (payload, "Étretat")
