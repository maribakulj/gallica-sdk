from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .ark import normalize_ark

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
        """The first Gallica ARK among the record's identifiers, if any."""
        arks = self.gallica_arks
        return arks[0] if arks else None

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


@dataclass(frozen=True, slots=True)
class SearchResults:
    query: str
    total: int
    records: tuple[DublinCoreRecord, ...]
    raw_xml: str

    def __iter__(self) -> Iterator[DublinCoreRecord]:
        return iter(self.records)

    def __len__(self) -> int:
        return len(self.records)

    @property
    def arks(self) -> tuple[str, ...]:
        return tuple(record.ark for record in self.records if record.ark is not None)

    def write_jsonl(self, path: str | Path) -> Path:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8") as stream:
            for record in self.records:
                stream.write(json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True))
                stream.write("\n")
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


@dataclass(frozen=True, slots=True)
class PaginationPage:
    """One physical Gallica view as described by the Pagination service."""

    number: str | None
    order: int
    pagination_type: str | None
    legend: str | None = None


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


@dataclass(frozen=True, slots=True)
class TocDocument:
    """Gallica TOC payload preserving the upstream HTML or TEI representation."""

    format: Literal["html", "tei"]
    raw: str
    well_formed: bool | None


@dataclass(frozen=True, slots=True)
class IIIFPresentationManifest:
    """Minimal typed IIIF Presentation manifest with the upstream JSON preserved."""

    version: Literal["2", "3", "unknown"]
    identifier: str | None
    context: tuple[str, ...]
    canvas_count: int | None
    raw_json: str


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

    def __iter__(self) -> Iterator[ContentSearchItem]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)
