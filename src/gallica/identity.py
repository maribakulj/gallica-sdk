"""Identity: is a response about the document and the view that were requested?

The gateway's responses carry their own identifiers (OAI header, ``idUPN`` of the
pagination, ``id`` of ``info.json`` and of the manifest, ``fileName`` and
``Page/@ID`` of the ALTO, ``p_id`` of ContentSearch, ``parentArk`` of Issues).
Each check below compares them with what was asked and returns the evidence:

- ``VERIFIED``: the response names the requested resource;
- ``UNVERIFIABLE``: the response names nothing that can be compared;
- ``CONTRADICTED``: the response names another resource.

``CONTRADICTED`` is always an error. ``UNVERIFIABLE`` is accepted and reported,
and refused in strict mode (``Gallica(strict=True)``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_NAAN = "ark:/12148/"


class IdentityStatus(StrEnum):
    VERIFIED = "verified"
    UNVERIFIABLE = "unverifiable"
    CONTRADICTED = "contradicted"


@dataclass(frozen=True, slots=True)
class IdentityEvidence:
    """Outcome of an identity check, with the signals it relied on."""

    status: IdentityStatus
    #: Human-readable signals, e.g. ``"idUPN=bpt6k5738219s"``.
    signals: tuple[str, ...] = ()

    @property
    def verified(self) -> bool:
        return self.status is IdentityStatus.VERIFIED


def _evidence(found: list[tuple[str, bool]]) -> IdentityEvidence:
    """Combine (signal, matches) pairs: any mismatch contradicts, any match verifies."""
    signals = tuple(signal for signal, _ in found)
    if any(not matches for _, matches in found):
        return IdentityEvidence(IdentityStatus.CONTRADICTED, signals)
    if found:
        return IdentityEvidence(IdentityStatus.VERIFIED, signals)
    return IdentityEvidence(IdentityStatus.UNVERIFIABLE, signals)  # pragma: no mutate


def _arks_in(text: str) -> list[str]:
    return re.findall(r"ark:/12148/([a-z0-9]+)", text)


def record_identity(
    header_identifier: str | None, dc_arks: tuple[str, ...], ark: str
) -> IdentityEvidence:
    """OAIRecord: the OAI header identifier and the Dublin Core identifiers."""
    found: list[tuple[str, bool]] = []
    for value in _arks_in(header_identifier or ""):  # pragma: no mutate
        found.append((f"header/identifier={value}", value == ark))
    if dc_arks:
        found.append((f"dc:identifier={','.join(dc_arks)}", ark in dc_arks))
    return _evidence(found)


def pagination_identity(id_upn: str | None, ark: str) -> IdentityEvidence:
    """Pagination: ``structure/idUPN`` is the ARK name of the document."""
    if not id_upn:
        return _evidence([])
    legacy = re.fullmatch(r"NUMM-(\d+)", id_upn)
    if legacy:
        # Older form: the numeric part of the ARK name.
        number = ark_number(ark)
        if number is None:
            return _evidence([])
        return _evidence([(f"idUPN={id_upn}", legacy[1] == number)])
    return _evidence([(f"idUPN={id_upn}", id_upn == ark)])


def image_info_identity(identifier: str | None, ark: str, view: int) -> IdentityEvidence:
    """``info.json``: its ``id`` ends with ``ark:/12148/<ark>/f<view>``."""
    if not identifier:
        return _evidence([])
    match = re.search(r"ark:/12148/([a-z0-9]+)/f(\d+)/?$", identifier)
    if match is None:
        return _evidence([])
    return _evidence(
        [(f"id={_NAAN}{match[1]}/f{match[2]}", match[1] == ark and int(match[2]) == view)]
    )


def manifest_identity(
    identifier: str | None, canvas_ids: tuple[str, ...], ark: str
) -> IdentityEvidence:
    """Manifest: its ``id`` and the ``id`` of each canvas contain the document's ARK."""
    found: list[tuple[str, bool]] = []
    for value in _arks_in(identifier or "")[:1]:  # pragma: no mutate
        found.append((f"id={_NAAN}{value}", value == ark))
    others = sorted({value for canvas in canvas_ids for value in _arks_in(canvas)} - {ark})
    if others:
        found.append((f"canvas={','.join(others)}", False))
    return _evidence(found)


def issues_identity(
    parent_ark: str | None, year_attr: str | None, ark: str, year: int | None
) -> IdentityEvidence:
    """Issues: ``@parentArk`` is ``<ark>/date``; ``@date`` is the requested year."""
    found: list[tuple[str, bool]] = []
    if parent_ark:
        periodical = parent_ark.split("/", 1)[0]  # pragma: no mutate
        found.append((f"parentArk={parent_ark}", periodical == ark))
    if year is not None and year_attr:
        found.append((f"date={year_attr}", year_attr.strip() == str(year)))
    return _evidence(found)


def ark_number(ark: str) -> str | None:
    """Return the numeric part of a Gallica ARK name, without its check character.

    ``bpt6k5738219s`` → ``5738219``; ``btv1b8427279v`` → ``8427279``. ``None`` when
    the name does not follow the ``<letters><digit><letters><digits><check>`` form.
    """
    match = re.fullmatch(r"[a-z]+\d[a-z]+(\d+)[0-9a-z]", ark)
    return match[1] if match else None


def alto_identity(
    alto_id: str | None, file_name: str | None, page_id: str | None, ark: str, view: int
) -> IdentityEvidence:
    """ALTO: ``alto/@ID`` (``alto.<number>``), ``fileName`` (``000000NN.tif``) and
    ``Page/@ID`` (``PAG_000000NN``). ``Page/@PHYSICAL_IMG_NR`` is not the view number
    and is never used."""
    found: list[tuple[str, bool]] = []
    number = ark_number(ark)
    match = re.fullmatch(r"alto\.(\d+)", alto_id or "")  # pragma: no mutate
    if match and number is not None:
        found.append((f"@ID={alto_id}", match[1] == number))
    match = re.fullmatch(r"0*(\d+)\.[A-Za-z0-9]+", (file_name or "").strip())  # pragma: no mutate
    if match:
        found.append((f"fileName={file_name}", int(match[1]) == view))
    match = re.fullmatch(r"PAG_0*(\d+)", page_id or "")  # pragma: no mutate
    if match:
        found.append((f"Page/@ID={page_id}", int(match[1]) == view))
    return _evidence(found)


def toc_identity(
    document_number: str | None, target_numbers: tuple[str, ...], ark: str
) -> IdentityEvidence:
    """TEI table of contents: ``text/@id`` (``tdm.<number>``) and the document part
    of the link targets (``<number>/000014.TIF``), compared with the ARK number."""
    number = ark_number(ark)
    if number is None:
        return _evidence([])
    found: list[tuple[str, bool]] = []
    if document_number is not None:
        # Sometimes padded with zeros: tdm.0127780 for bpt6k127780h (observed).
        same = document_number.lstrip("0") == number.lstrip("0")
        found.append((f"text/@id=tdm.{document_number}", same))
    others = sorted({target.lstrip("0") for target in target_numbers} - {number.lstrip("0")})
    if target_numbers:
        found.append((f"xref={','.join(others) or number}", not others))
    return _evidence(found)


def content_search_identity(page_ids: tuple[str | None, ...], view: int) -> IdentityEvidence:
    """ContentSearch positions: every hit's ``p_id`` (``PAG_<n>``) is the requested view."""
    found: list[tuple[str, bool]] = []
    for page_id in page_ids:
        match = re.fullmatch(r"PAG_0*(\d+)", page_id or "")  # pragma: no mutate
        if match:
            found.append((f"p_id={page_id}", int(match[1]) == view))
    return _evidence(found)
