"""SRU: an exhaustive walk must say whether it is complete."""

from __future__ import annotations

import httpx
import pytest

from gallica import GallicaError

from ._support import client, known_defect


def _sru(arks: list[str], total: int) -> bytes:
    records = "".join(
        '<srw:record><srw:recordData><oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>"
        "</oai_dc:dc></srw:recordData></srw:record>"
        for ark in arks
    )
    return (
        '<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/">'
        f"<srw:numberOfRecords>{total}</srw:numberOfRecords><srw:records>{records}</srw:records>"
        "</srw:searchRetrieveResponse>"
    ).encode()


def _pages(pages: dict[str, list[str]], total: int) -> client.__class__:  # type: ignore[name-defined]
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sru(pages[request.url.params["startRecord"]], total))

    return handler


def test_control_distinct_pages_are_all_returned() -> None:
    handler = _pages({"1": ["bpt6k1a", "bpt6k1b"], "3": ["bpt6k1c", "bpt6k1d"]}, 4)
    arks = [record.ark for record in client(handler).search_all("x", page_size=2)]
    assert arks == ["bpt6k1a", "bpt6k1b", "bpt6k1c", "bpt6k1d"]


@known_defect("E2: duplicates are only compared with the previous page")
def test_non_adjacent_repetition_is_detected() -> None:
    handler = _pages(
        {"1": ["bpt6k1a", "bpt6k1b"], "3": ["bpt6k1c", "bpt6k1d"], "5": ["bpt6k1a", "bpt6k1b"]}, 6
    )
    with pytest.raises(GallicaError):
        list(client(handler).search_all("x", page_size=2))
