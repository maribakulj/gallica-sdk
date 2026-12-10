from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from .ark import normalize_ark
from .formats.iiif import IIIFCanvas, Rights
from .formats.toc import TocEntry
from .identity import IdentityEvidence
from .routes import ARK_NAAN, CATALOGUE_BASE

CATEGORY_CQL_FIELDS: dict[str, str] = {
    "provenance": "provenance",
    "language": "dc.language",
    "sdewey": "sdewey",
    "century": "century",
    "typedoc": "dc.type",
    "date": "dc.date",
    "free_access": "access",
    "creator": "dc.creator",
    "nqamoyen": "ocr.quality",
}


@dataclass(frozen=True, slots=True)
class DublinCoreRecord:
    """A Dublin Core record preserving repeated values."""

    fields: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        # Copy into a read-only mapping of tuples: the record must not change when
        # the mapping it was built from does.
        frozen = {str(name): tuple(values) for name, values in self.fields.items()}
        object.__setattr__(self, "fields", MappingProxyType(frozen))

    def values(self, name: str) -> tuple[str, ...]:
        return self.fields.get(name, ())

    def first(self, name: str) -> str | None:
        values = self.values(name)
        return values[0] if values else None

    @property
    def title(self) -> str | None:
        return self.first("title")

    @property
    def identifiers(self) -> tuple[str, ...]:
        return self.values("identifier")

    @property
    def ark(self) -> str | None:
        """The first ARK of a document among the record's identifiers, if any.

        An identifier qualified by ``/date`` is a periodical's list of issues, not
        the record's own document: SRU gives one to every press issue (observed on
        the gateway, December 2026). See :attr:`periodical_arks`.
        """
        arks = self.document_arks
        return arks[0] if arks else None

    @property
    def document_arks(self) -> tuple[str, ...]:
        """The Gallica ARKs of the identifiers that name a document (no ``/date``)."""
        periodical = set(self._date_qualified())
        return tuple(ark for ark in self.gallica_arks if ark not in periodical)

    @property
    def periodical_arks(self) -> tuple[str, ...]:
        """The periodical titles whose list of issues (``…/date``) the record cites:
        for a press issue in SRU results, the title it belongs to."""
        return tuple(dict.fromkeys(self._date_qualified()))

    def _date_qualified(self) -> Iterator[str]:
        for identifier in self.identifiers:
            if "ark:/12148/" in identifier and _DATE_QUALIFIER.search(identifier):
                try:
                    yield normalize_ark(identifier)
                except ValueError:
                    continue

    @property
    def gallica_arks(self) -> tuple[str, ...]:
        """Every Gallica ARK found in the record's identifiers, in order."""
        found: list[str] = []
        for identifier in self.identifiers:
            if "ark:/12148/" not in identifier:
                continue
            try:
                ark = normalize_ark(identifier)
            except ValueError:
                continue
            if ark not in found:
                found.append(ark)
        return tuple(found)

    def as_dict(self) -> dict[str, object]:
        return {
            "ark": self.ark,
            "fields": {name: list(values) for name, values in self.fields.items()},
        }


_DATE_QUALIFIER = re.compile(r"ark:/12148/[^/?#\s]+/date(?:\d{4}(?:\d{4})?)?(?:[/.?#]|$)")


@dataclass(frozen=True, slots=True)
class SearchRecord:
    """One SRU result: the document it names, its notice and what the service adds."""

    #: Absolute position in the result set, from 1 (``startRecord`` + rank in the page).
    position: int
    #: ARK name of the document: ``extraRecordData/uri``, otherwise the notice's own ARK.
    #: ``None`` for a partner's record, whose document is not on Gallica (:attr:`link`).
    ark: str | None
    dublin_core: DublinCoreRecord
    #: ``extraRecordData`` as served (``typedoc``, ``provenance``, ``nqamoyen``,
    #: ``firstIndexationDate``…); empty elements give ``""``.
    extra: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "extra", MappingProxyType(dict(self.extra)))

    @property
    def title(self) -> str | None:
        """The first ``dc:title``."""
        return self.dublin_core.title

    def values(self, name: str) -> tuple[str, ...]:
        """Every value of a Dublin Core field (``"creator"``, ``"date"``…)."""
        return self.dublin_core.values(name)

    def first(self, name: str) -> str | None:
        """The first value of a Dublin Core field."""
        return self.dublin_core.first(name)

    @property
    def periodical_ark(self) -> str | None:
        """For a press issue, the periodical it belongs to."""
        arks = self.dublin_core.periodical_arks
        return arks[0] if arks else None

    @property
    def link(self) -> str | None:
        """``link``: address of the document, on Gallica or at the partner's."""
        return self.extra.get("link") or None

    @property
    def provenance(self) -> str | None:
        """``provenance``: ``Gallica``, or the partner that holds the document."""
        return self.extra.get("provenance") or None

    def as_dict(self) -> dict[str, object]:
        return {
            "position": self.position,
            "ark": self.ark,
            "fields": {name: list(items) for name, items in self.dublin_core.fields.items()},
            "extra": dict(self.extra),
        }

    @property
    def document_type(self) -> str | None:
        """``typedoc`` (``monographie``, ``periodique``, ``cartes``, ``image``…)."""
        return self.extra.get("typedoc") or None

    @property
    def ocr_quality(self) -> float | None:
        """``nqamoyen``: mean OCR quality estimated by the BnF, 0 to 100."""
        raw = self.extra.get("nqamoyen")
        return float(raw) if raw else None

    @property
    def first_indexation_date(self) -> str | None:
        """``firstIndexationDate`` as served (``YYYY/MM/DD``): when it went online."""
        return self.extra.get("firstIndexationDate") or None


@dataclass(frozen=True, slots=True)
class SearchResults:
    query: str
    total: int
    records: tuple[SearchRecord, ...]
    raw_xml: str
    #: ``startRecord`` of the request.
    start_record: int = 1
    #: ``nextRecordPosition``: ``None`` on the last page.
    next_record_position: int | None = None
    #: ``numberOfRecordsDecollapser``: the total before grouping (see ``collapsing``).
    total_uncollapsed: int | None = None

    def __iter__(self) -> Iterator[SearchRecord]:
        return iter(self.records)

    def __len__(self) -> int:
        return len(self.records)

    @property
    def arks(self) -> tuple[str, ...]:
        """The documents of the page, ready for :meth:`Gallica.corpus`.

        Partners' records have none: see :attr:`without_ark`.
        """
        return tuple(record.ark for record in self.records if record.ark is not None)

    @property
    def without_ark(self) -> tuple[SearchRecord, ...]:
        """The records whose document is not on Gallica (partners' records)."""
        return tuple(record for record in self.records if record.ark is None)

    def write_jsonl(self, path: str | Path) -> Path:
        """Write one JSON object per record: position, ARK, Dublin Core ``fields`` and
        ``extra``. The file appears complete or not at all."""
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        partial = output.with_name(f".{output.name}.partial")
        try:
            with partial.open("w", encoding="utf-8") as stream:
                for record in self.records:
                    stream.write(json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True))
                    stream.write("\n")
            partial.replace(output)
        finally:
            partial.unlink(missing_ok=True)
        return output


@dataclass(frozen=True, slots=True)
class CategoryValue:
    """One value returned by Gallica's Categories search-refinement service."""

    category: str
    clean_value: str
    approximate_count: int
    label: str | None

    @property
    def display_value(self) -> str:
        return self.label or self.clean_value

    @property
    def cql_field(self) -> str | None:
        return CATEGORY_CQL_FIELDS.get(self.category)


@dataclass(frozen=True, slots=True)
class Categories:
    """Typed Categories response preserving the original JSON payload."""

    query: str
    values: tuple[CategoryValue, ...]
    raw_json: str

    def __iter__(self) -> Iterator[CategoryValue]:
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)

    def for_category(self, category: str) -> tuple[CategoryValue, ...]:
        return tuple(item for item in self.values if item.category == category)

    @property
    def categories(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item.category for item in self.values))


@dataclass(frozen=True, slots=True)
class DocumentMetadata:
    ark: str
    record: DublinCoreRecord
    indexing_mode: str | None
    ocr_quality: float | None
    raw_xml: str
    #: Whether the response names the requested resource (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None
    #: ``header/datestamp``: last change of the record (``YYYY-MM-DD``).
    datestamp: str | None = None
    #: ``header/setSpec`` values (``gallica:typedoc:monographies``, themes…).
    set_specs: tuple[str, ...] = ()
    #: ``typedoc``: ``monographie``, ``periodique``, ``image``, ``carte``…
    document_type: str | None = None
    #: ``provenance``: ``bnf.fr`` or the partner library.
    provenance: str | None = None
    #: ``first_indexation_date`` as served (observed ``DD/MM/YYYY``): when it went online.
    first_indexation_date: str | None = None
    #: Number of views announced by ``dc:format`` (« Nombre total de vues : n »).
    announced_views: int | None = None
    #: ARK of the catalogue record (``dc:relation`` « Notice du catalogue »), e.g. ``cb33539190h``.
    catalogue_ark: str | None = None
    #: ``visibility_rights`` (``all`` for documents open to everyone).
    visibility_rights: str | None = None

    @property
    def catalogue_url(self) -> str | None:
        """The record in the BnF catalogue, when the metadata name it."""
        if self.catalogue_ark is None:
            return None
        return f"{CATALOGUE_BASE}/ark:/{ARK_NAAN}/{self.catalogue_ark}"


@dataclass(frozen=True, slots=True)
class PaginationPage:
    """One image view of a document, as the Pagination service describes it."""

    number: str | None
    #: Rank announced by the service (``ordre``). In a document with sound it counts the
    #: sound views too: request the image by :attr:`view`, not by this rank.
    order: int
    #: Number of the image view, from 1: the ``n`` of ``f<n>`` in every view URL.
    view: int
    pagination_type: str | None
    legend: str | None = None
    #: Size of the view's image in pixels (``image_width``, ``image_height``); ``None``
    #: when the service does not give it (it then sometimes answers ``-1``).
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class Pagination:
    """Typed Gallica Pagination response with the original XML preserved."""

    first_displayed_page: int | None
    has_toc: bool | None
    toc_location: int | None
    has_content: bool | None
    digital_id: str | None
    image_views: int
    audio_views: int | None
    pages: tuple[PaginationPage, ...]
    raw_xml: str
    #: Whether the response names the requested resource (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None
    #: The response body exactly as received (``raw_xml`` is its decoded text).
    raw_content: bytes = b""


@dataclass(frozen=True, slots=True)
class TocDocument:
    """Gallica TOC payload preserving the upstream HTML or TEI representation."""

    format: Literal["html", "tei"]
    raw: str
    well_formed: bool | None
    #: Entries of a well-formed TEI table, in order (empty for HTML).
    entries: tuple[TocEntry, ...] = ()
    #: Whether the table names the requested document (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None


@dataclass(frozen=True, slots=True)
class IIIFPresentationManifest:
    """Minimal typed IIIF Presentation manifest with the upstream JSON preserved."""

    version: Literal["2", "3", "unknown"]
    identifier: str | None
    context: tuple[str, ...]
    canvas_count: int | None
    raw_json: str
    #: Whether the response names the requested resource (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None
    #: Canvases of a v3 manifest, in order (empty for v2).
    canvases: tuple[IIIFCanvas, ...] = ()
    #: ``rights``, ``requiredStatement`` and ``provider`` of a v3 manifest.
    rights: Rights | None = None


@dataclass(frozen=True, slots=True)
class IIIFImageInfo:
    """Minimal typed IIIF Image info.json with the upstream JSON preserved."""

    version: Literal["2", "3", "unknown"]
    identifier: str | None
    context: tuple[str, ...]
    protocol: str | None
    profiles: tuple[str, ...]
    width: int
    height: int
    raw_json: str
    #: Whether the response names the requested resource (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None


@dataclass(frozen=True, slots=True)
class ContentSearchMatch:
    """One OCR word rectangle returned by ContentSearch with ``page``."""

    alto_id: str
    hpos: int
    vpos: int
    width: int
    height: int


_VIEW_PAGE_ID = re.compile(r"PAG_0*([1-9][0-9]*)")


@dataclass(frozen=True, slots=True)
class ContentSearchItem:
    """One page of ContentSearch hits.

    ``page_id`` is the service's page identifier (``"PAG_64"``); :attr:`view` gives
    the view number it designates. ``alto_id`` and ``matches`` are only filled when
    the search was made with ``page=``.
    """

    page_id: str | None
    content_html: str | None
    alto_id: str | None
    score: float | None
    page_width: int | None = None
    page_height: int | None = None
    matches: tuple[ContentSearchMatch, ...] = ()

    @property
    def view(self) -> int | None:
        """The view number of ``page_id`` (``"PAG_64"`` or ``"PAG_00000064"`` → 64).

        ``None`` when ``page_id`` is missing or has another form.
        """
        if self.page_id is None:
            return None
        match = _VIEW_PAGE_ID.fullmatch(self.page_id)
        return int(match.group(1)) if match else None


@dataclass(frozen=True, slots=True)
class ContentSearchResults:
    query: str
    total: int
    items: tuple[ContentSearchItem, ...]
    raw_xml: str
    #: Whether the response names the requested resource (see :mod:`gallica.identity`).
    identity: IdentityEvidence | None = None

    def __iter__(self) -> Iterator[ContentSearchItem]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)
