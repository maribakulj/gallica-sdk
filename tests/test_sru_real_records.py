"""SRU records the first selection of documentary bench A3 met on the public gateway
(December 2026): press issues and partners' records. Both made the whole page fail."""

from __future__ import annotations

from gateway_replay import FIXTURES

from gallica.parsing import parse_sru


def test_press_issues_cite_their_title_and_keep_their_own_ark() -> None:
    results = parse_sru((FIXTURES / "sru_fascicules.xml").read_bytes(), fallback_query="q")
    first = results.records[0]
    assert first.ark == "bpt6k6361334q"
    # SRU gives the title's list of issues as the only Gallica identifier.
    assert first.dublin_core.periodical_arks == ("cb34428663h",)
    assert first.dublin_core.document_arks == ()
    assert first.dublin_core.ark is None
    assert first.periodical_ark == "cb34428663h"
    # The documented way from a search to a corpus keeps every issue.
    assert results.arks == ("bpt6k6361334q", "bpt6k57499955", "bpt6k6430075q")
    assert [record.ark for record in results] == list(results.arks)
    assert results.without_ark == ()


def test_partner_records_have_no_ark_but_keep_their_link() -> None:
    results = parse_sru((FIXTURES / "sru_partenaires.xml").read_bytes(), fallback_query="q")
    assert [item.ark for item in results.records] == [None, None, None]
    first = results.records[0]
    assert results.arks == () and results.without_ark == results.records
    assert first.link == first.extra["link"] and first.provenance == "e-rara.ch"
    assert first.extra["uri"] == "oai:www.e-rara.ch:6726740"
    assert first.extra["provenance"] == "e-rara.ch"
    assert first.extra["link"].startswith("https://www.e-rara.ch/")
    assert first.dublin_core.ark is None
