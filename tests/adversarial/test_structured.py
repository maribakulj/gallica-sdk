"""Structured data: numbers must be finite and in range, sequences consistent."""

from __future__ import annotations

import re

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, known_defect, respond

POSITIONS = fixture("content_search_positions.xml")
PAGINATION = fixture("pagination.xml")
OAI = fixture("oairecord.xml")


def test_control_real_positions_are_accepted() -> None:
    results = client(respond(POSITIONS, "text/xml")).document(DOC).search_text("Etretat", page=VIEW)
    assert results.items[0].view == VIEW


@known_defect("C5: negative coordinates are accepted")
def test_negative_coordinates_are_rejected() -> None:
    body = POSITIONS.replace(b'hpos="447"', b'hpos="-5"').replace(b'width="471"', b'width="-200"')
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).search_text("Etretat", page=VIEW)


@known_defect("C5: a box outside the page is accepted")
def test_box_outside_the_page_is_rejected() -> None:
    body = POSITIONS.replace(b'hpos="447"', b'hpos="5000"')
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).search_text("Etretat", page=VIEW)


@known_defect("C1: a hit on another view than the one requested is accepted")
def test_hit_on_another_view_is_rejected() -> None:
    body = POSITIONS.replace(b"<p_id>PAG_10</p_id>", b"<p_id>PAG_11</p_id>")
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).search_text("Etretat", page=VIEW)


@known_defect("C5: a non-finite score is accepted")
def test_nan_score_is_rejected() -> None:
    body = POSITIONS.replace(b"<item>", b'<item score="NaN">', 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).search_text("Etretat", page=VIEW)


@known_defect("C5: a non-finite OCR quality is accepted")
def test_infinite_ocr_quality_is_rejected() -> None:
    body = re.sub(rb"<nqamoyen>[^<]*</nqamoyen>", b"<nqamoyen>inf</nqamoyen>", OAI)
    assert body != OAI
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).metadata()


@known_defect("C5: duplicate view orders are accepted")
def test_duplicate_view_order_is_rejected() -> None:
    body = PAGINATION.replace(b"<ordre>2</ordre>", b"<ordre>1</ordre>", 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).pagination()


@known_defect("C5: a gap in the view sequence is accepted")
def test_gap_in_view_sequence_is_rejected() -> None:
    pages = re.findall(rb"<page>.*?</page>", PAGINATION, flags=re.DOTALL)
    body = PAGINATION.replace(pages[1], b"", 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).pagination()


@known_defect("D3: a sound-only document is rejected", raises=(GallicaResponseError,))
def test_sound_only_document_is_accepted() -> None:
    body = (
        b'<?xml version="1.0" encoding="UTF-8"?><livre><structure>'
        b"<idUPN>" + DOC.encode() + b"</idUPN><nbVueImages>0</nbVueImages><nbVueAudio>2</nbVueAudio>"
        b"</structure><pages/></livre>"
    )
    pagination = client(respond(body, "text/xml")).document(DOC).pagination()
    assert pagination.audio_views == 2
