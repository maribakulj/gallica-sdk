"""Regression tests for the distinction between absence and invalid responses."""
from __future__ import annotations

import pytest

from gallica import GallicaResponseError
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


@pytest.mark.parametrize("counter", ["", "invalid", "-1"])
def test_sru_rejects_invalid_counter(counter: str) -> None:
    xml = (
        "<searchRetrieveResponse>"
        f"<numberOfRecords>{counter}</numberOfRecords>"
        "</searchRetrieveResponse>"
    )
    with pytest.raises(GallicaResponseError, match="numberOfRecords"):
        parse_sru(xml, fallback_query="test")


def test_sru_rejects_duplicate_counters() -> None:
    xml = (
        "<searchRetrieveResponse><numberOfRecords>0</numberOfRecords>"
        "<numberOfRecords>1</numberOfRecords></searchRetrieveResponse>"
    )
    with pytest.raises(GallicaResponseError, match="numberOfRecords"):
        parse_sru(xml, fallback_query="test")


def test_sru_diagnostic_preserves_protocol_message() -> None:
    xml = (
        "<searchRetrieveResponse><numberOfRecords>0</numberOfRecords>"
        "<diagnostics><diagnostic><uri>info:srw/diagnostic/1/10</uri>"
        "<message>Query syntax error</message></diagnostic></diagnostics>"
        "</searchRetrieveResponse>"
    )
    with pytest.raises(GallicaResponseError, match="Query syntax error"):
        parse_sru(xml, fallback_query="test")


@pytest.mark.parametrize("counter", ["", "invalid", "-1"])
def test_content_search_rejects_invalid_counter(counter: str) -> None:
    with pytest.raises(GallicaResponseError, match="countResults"):
        parse_content_search(f'<results countResults="{counter}"/>', fallback_query="test")


def test_content_search_rejects_inconsistent_count() -> None:
    with pytest.raises(GallicaResponseError, match="more items"):
        parse_content_search(
            '<results countResults="0"><item/></results>', fallback_query="test"
        )


def test_sru_rejects_inconsistent_count() -> None:
    xml = (
        '<searchRetrieveResponse xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
        "<numberOfRecords>0</numberOfRecords><records><record><recordData>"
        "<oai_dc:dc/></recordData></record></records></searchRetrieveResponse>"
    )
    with pytest.raises(GallicaResponseError, match="more records"):
        parse_sru(xml, fallback_query="test")
