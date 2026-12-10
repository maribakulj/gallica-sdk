"""OAIRecord: everything the record says about the document (roadmap E4, D5)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from gallica import DublinCoreRecord, GallicaIdentityError, GallicaResponseError
from gallica.parsing import parse_oai_record

OAI = (Path(__file__).resolve().parent / "fixtures" / "gateway" / "oairecord.xml").read_bytes()


def test_real_record() -> None:
    metadata = parse_oai_record(OAI, ark="bpt6k5738219s")
    assert metadata.datestamp == "2018-04-26"
    assert metadata.set_specs == ("gallica:theme:8:84", "gallica:typedoc:monographies")
    assert (metadata.document_type, metadata.provenance) == ("monographie", "bnf.fr")
    assert metadata.first_indexation_date == date(2010, 5, 3)
    assert metadata.announced_views == 374
    assert metadata.catalogue_ark == "cb33539190h"
    assert metadata.catalogue_url == "https://catalogue.bnf.fr/ark:/12148/cb33539190h"
    assert (metadata.visibility_rights, metadata.indexing_mode, metadata.ocr_quality) == (
        "all",
        "text",
        92.57,
    )
    # Distinct dates: publication (Dublin Core), online since, last change of the record.
    assert metadata.record.first("date") == "1868"


def test_absent_fields_are_none() -> None:
    body = re.sub(
        rb"<(typedoc|provenance|first_indexation_date|visibility_rights)>[^<]*</\1>", b"", OAI
    )
    body = re.sub(rb"<datestamp>[^<]*</datestamp>|<setSpec>[^<]*</setSpec>", b"", body)
    body = re.sub(
        rb"<dc:relation>[^<]*</dc:relation>|<dc:format>Nombre[^<]*</dc:format>", b"", body
    )
    metadata = parse_oai_record(body, ark="bpt6k5738219s")
    assert (
        metadata.datestamp,
        metadata.set_specs,
        metadata.document_type,
        metadata.provenance,
    ) == (
        None,
        (),
        None,
        None,
    )
    assert (metadata.first_indexation_date, metadata.announced_views, metadata.catalogue_ark) == (
        None,
        None,
        None,
    )
    assert (metadata.catalogue_url, metadata.visibility_rights) == (None, None)


def test_two_view_counts_say_nothing() -> None:
    """A slightly inconsistent notice stays readable."""
    body = OAI.replace(
        b"<dc:format>In-18</dc:format>", b"<dc:format>Nombre total de vues : 12</dc:format>"
    )
    assert parse_oai_record(body, ark="bpt6k5738219s").announced_views is None


def test_values_keep_their_language() -> None:
    record = parse_oai_record(OAI, ark="bpt6k5738219s").record
    assert record.values("rights") == ("domaine public", "public domain")
    assert record.values("rights", lang="fre") == ("domaine public",)
    assert record.first("type", lang="eng") == "text"
    assert record.languages["type"] == ("eng", "fre", "eng")
    assert "title" not in record.languages and record.values("title", lang="fre") == ()
    with pytest.raises(ValueError, match="one language per value"):
        DublinCoreRecord({"title": ("a", "b")}, {"title": ("fre",)})


@pytest.mark.parametrize(
    ("dates", "years"),
    [
        (("1868",), (1868, 1868)),
        (("1840-01-02",), (1840, 1840)),
        (("1839-1840",), (1839, 1840)),
        (("1915-191.",), (1915, 1919)),
        (("19..",), (1900, 1999)),
        (("1912-19..",), (1912, 1999)),
        (("1868", "1900"), (1868, 1900)),
        (("[ca 1900]",), None),
        (("1900-1850",), None),
        ((), None),
    ],
)
def test_publication_years(dates: tuple[str, ...], years: tuple[int, int] | None) -> None:
    assert DublinCoreRecord({"date": dates}).publication_years == years


def test_the_periodical_of_an_issue() -> None:
    """``dc:relation`` of bpt6k269235v, as observed."""
    body = OAI.replace(
        b"<dc:format>In-18</dc:format>",
        b"<dc:relation>http://gallica.bnf.fr/ark:/12148/cb344551004/date</dc:relation>",
    )
    metadata = parse_oai_record(body, ark="bpt6k5738219s")
    assert metadata.periodical_ark == "cb344551004"
    assert parse_oai_record(OAI, ark="bpt6k5738219s").periodical_ark is None


def test_ocr_quality_must_be_a_number() -> None:
    body = re.sub(rb"<nqamoyen>[^<]*</nqamoyen>", b"<nqamoyen>n/a</nqamoyen>", OAI)
    with pytest.raises(GallicaResponseError, match="nqamoyen is not a number"):
        parse_oai_record(body, ark="bpt6k5738219s")


def test_record_of_another_document() -> None:
    with pytest.raises(GallicaIdentityError, match="not 'bpt6k1234567x'"):
        parse_oai_record(OAI, ark="bpt6k1234567x")


# --- Pagination (roadmap D3, E5) -------------------------------------------

PAGINATION = (
    Path(__file__).resolve().parent / "fixtures" / "gateway" / "pagination.xml"
).read_bytes()


def test_view_sizes() -> None:
    from gallica.parsing import parse_pagination

    pagination = parse_pagination(PAGINATION)
    assert (pagination.pages[0].width, pagination.pages[0].height) == (1330, 2111)
    assert all(page.width and page.height for page in pagination.pages)


@pytest.mark.parametrize("value", [b"0", b"-3"])
def test_view_size_must_be_positive(value: bytes) -> None:
    from gallica.parsing import parse_pagination

    body = PAGINATION.replace(b"<image_width>1330<", b"<image_width>" + value + b"<", 1)
    with pytest.raises(GallicaResponseError, match="view 1 has image_width"):
        parse_pagination(body)


def test_listed_views_that_do_not_match_the_announced_count() -> None:
    from gallica.parsing import parse_pagination

    body = PAGINATION.replace(b"<nbVueImages>374<", b"<nbVueImages>375<")
    pagination = parse_pagination(body)
    assert pagination.anomalies == ("374 pages are listed but 375 views announced",)
    assert pagination.pages == () and pagination.image_views == 375
