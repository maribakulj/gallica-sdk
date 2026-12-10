"""Identity: the response must be about the document and view requested.

The 1.0 exposes the evidence (``identity``) and refuses contradictions; the cases
below state the refusal through :class:`~gallica.GallicaResponseError`.
"""

from __future__ import annotations

import json

import pytest

from gallica import GallicaResponseError

from ._support import DOC, VIEW, client, fixture, respond

OAI = fixture("oairecord.xml")
PAGINATION = fixture("pagination.xml")
INFO = fixture("iiif_info.json")
MANIFEST = fixture("iiif_manifest.json")
MANIFEST_DOC = "btv1b8427279v"
ISSUES = fixture("issues_1840.xml")
PERIODICAL = "cb344551004"


def test_control_real_record_pagination_info_manifest_issues_are_accepted() -> None:
    notice = client(respond(OAI, "text/xml")).document(DOC).metadata()
    pagination = client(respond(PAGINATION, "text/xml")).document(DOC).pagination()
    info = client(respond(INFO, "application/json")).document(DOC).page(VIEW).iiif_info()
    assert notice.ark == pagination.digital_id == DOC
    manifest = client(respond(MANIFEST, "application/json")).document(MANIFEST_DOC).iiif_manifest()
    assert manifest.canvas_count == 36
    for answer in (notice, pagination, info, manifest):
        assert answer.identity is not None and answer.identity.verified
    assert client(respond(ISSUES, "text/xml")).periodical(PERIODICAL).issues(1840)


def test_record_without_ark_is_not_attributed_the_requested_ark() -> None:
    body = OAI.replace(f"ark:/12148/{DOC}".encode(), b"").replace(DOC.encode(), b"")
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml"), strict=True).document(DOC).metadata()


def test_pagination_of_another_document_is_rejected() -> None:
    body = PAGINATION.replace(f"<idUPN>{DOC}</idUPN>".encode(), b"<idUPN>bpt6k1234567x</idUPN>")
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).document(DOC).pagination()


def test_info_json_of_another_view_is_rejected() -> None:
    body = INFO.replace(f"{DOC}/f{VIEW}".encode(), f"{DOC}/f{VIEW + 1}".encode())
    with pytest.raises(GallicaResponseError):
        client(respond(body, "application/json")).document(DOC).page(VIEW).iiif_info()


def test_manifest_of_another_document_is_rejected() -> None:
    with pytest.raises(GallicaResponseError):
        client(respond(MANIFEST, "application/json")).document(DOC).iiif_manifest()


def test_issues_of_another_periodical_are_rejected() -> None:
    body = ISSUES.replace(
        f'parentArk="{PERIODICAL}/date"'.encode(), b'parentArk="cb12345678x/date"'
    )
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).periodical(PERIODICAL).issues(1840)


def test_issues_of_another_year_are_rejected() -> None:
    body = ISSUES.replace(b'date="1840"', b'date="1841"', 1)
    with pytest.raises(GallicaResponseError):
        client(respond(body, "text/xml")).periodical(PERIODICAL).issues(1840)


def _manifest_with(**changes: object) -> bytes:
    data = json.loads(MANIFEST)
    data.update(changes)
    return json.dumps(data).encode()


def test_manifest_with_invalid_canvases_is_rejected() -> None:
    body = _manifest_with(items=[None, 42, "texte"])
    with pytest.raises(GallicaResponseError):
        client(respond(body, "application/json")).document(MANIFEST_DOC).iiif_manifest()


def test_manifest_canvas_without_dimensions_is_rejected() -> None:
    data = json.loads(MANIFEST)
    del data["items"][0]["width"]
    body = json.dumps(data).encode()
    with pytest.raises(GallicaResponseError):
        client(respond(body, "application/json")).document(MANIFEST_DOC).iiif_manifest()
