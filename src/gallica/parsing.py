from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict

from ._pagination import validate_page
from .exceptions import GallicaResponseError
from .models import (
    ContentSearchItem,
    ContentSearchMatch,
    ContentSearchResults,
    DocumentMetadata,
    DublinCoreRecord,
    Pagination,
    PaginationPage,
    SearchResults,
)

_DC_NS = "http://purl.org/dc/elements/1.1/"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_xml(xml: str, *, expected_root: str) -> ET.Element:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise GallicaResponseError(f"invalid XML response for {expected_root}") from exc
    if _local_name(root.tag) != expected_root:
        raise GallicaResponseError(
            f"unexpected XML root {_local_name(root.tag)!r}; expected {expected_root!r}"
        )
    return root


def _dc_record(element: ET.Element) -> DublinCoreRecord:
    values: dict[str, list[str]] = defaultdict(list)
    for child in element:
        if child.tag.startswith(f"{{{_DC_NS}}}") and child.text:
            text = child.text.strip()
            if text:
                values[_local_name(child.tag)].append(text)
    return DublinCoreRecord({name: tuple(items) for name, items in values.items()})


def _parse_nonnegative_count(raw: str, *, field: str) -> int:
    try:
        count = int(raw)
    except ValueError as exc:
        raise GallicaResponseError(f"{field} is not an integer") from exc
    if count < 0:
        raise GallicaResponseError(f"{field} must be nonnegative")
    return count


def parse_sru(
    xml: str, *, fallback_query: str, start_record: int | None = None,
    maximum_records: int | None = None,
) -> SearchResults:
    root = _parse_xml(xml, expected_root="searchRetrieveResponse")
    # SRU may return protocol diagnostics even with HTTP 200 and zero records.
    # Do not silently drop either request-level or record-level diagnostics.
    for element in root.iter():
        if _local_name(element.tag) == "diagnostic":
            details = " ".join(
                (child.text or "").strip()
                for child in element
                if _local_name(child.tag) in {"uri", "message", "details"}
            ).strip()
            raise GallicaResponseError(f"SRU diagnostic: {details or 'unspecified'}")

    counters = [child for child in root if _local_name(child.tag) == "numberOfRecords"]
    if len(counters) != 1 or not (counters[0].text or "").strip():
        raise GallicaResponseError("SRU requires exactly one nonempty numberOfRecords")
    total = _parse_nonnegative_count(counters[0].text or "", field="SRU numberOfRecords")
    query = fallback_query
    records: list[DublinCoreRecord] = []

    for element in root.iter():
        name = _local_name(element.tag)
        if name == "query" and element.text and query == fallback_query:
            query = element.text.strip()
        elif name == "dc" and element.tag.endswith("}dc"):
            records.append(_dc_record(element))

    if len(records) > total:
        raise GallicaResponseError("SRU returned more records than numberOfRecords")
    if start_record is not None:
        validate_page(
            service="SRU", start=start_record, total=total,
            count=len(records), maximum=maximum_records if maximum_records is not None else 50,
        )
        wrappers = [
            record
            for container in root if _local_name(container.tag) == "records"
            for record in container if _local_name(record.tag) == "record"
        ]
        if wrappers and len(wrappers) != len(records):
            raise GallicaResponseError("SRU record wrappers and parsed records disagree")
        for index, record in enumerate(wrappers):
            positions = [child for child in record if _local_name(child.tag) == "recordPosition"]
            if positions and (
                len(positions) != 1
                or _parse_nonnegative_count(
                    positions[0].text or "", field="SRU recordPosition"
                ) != start_record + index
            ):
                raise GallicaResponseError("SRU recordPosition disagrees with requested offset")
    next_positions = [child for child in root if _local_name(child.tag) == "nextRecordPosition"]
    if next_positions:
        if len(next_positions) != 1:
            raise GallicaResponseError("SRU has duplicate nextRecordPosition")
        next_position = _parse_nonnegative_count(
            next_positions[0].text or "", field="SRU nextRecordPosition"
        )
        if next_position < 1 or next_position > total or not records or (
            start_record is not None and next_position != start_record + len(records)
        ):
            raise GallicaResponseError("SRU nextRecordPosition disagrees with returned page")
    return SearchResults(query=query, total=total, records=tuple(records), raw_xml=xml)


def parse_oai_record(xml: str, *, ark: str) -> DocumentMetadata:
    root = _parse_xml(xml, expected_root="results")
    dc_element: ET.Element | None = None
    indexing_mode: str | None = None
    ocr_quality: float | None = None

    for element in root.iter():
        name = _local_name(element.tag)
        if name == "dc" and element.tag.endswith("}dc") and dc_element is None:
            dc_element = element
        elif name == "mode_indexation" and element.text:
            indexing_mode = element.text.strip() or None
        elif name == "nqamoyen" and element.text:
            try:
                ocr_quality = float(element.text.strip())
            except ValueError:
                ocr_quality = None

    if dc_element is None:
        raise GallicaResponseError("OAIRecord response does not contain a Dublin Core record")
    record = _dc_record(dc_element)
    return DocumentMetadata(
        ark=ark,
        record=record,
        indexing_mode=indexing_mode,
        ocr_quality=ocr_quality,
        raw_xml=xml,
    )


def _optional_int_text(element: ET.Element | None, *, field: str) -> int | None:
    if element is None or element.text is None or not element.text.strip():
        return None
    try:
        return int(element.text.strip())
    except ValueError as exc:
        raise GallicaResponseError(f"ContentSearch {field} is not an integer") from exc


def _required_int_attr(element: ET.Element, name: str) -> int:
    raw = element.attrib.get(name)
    if raw is None:
        raise GallicaResponseError(f"ContentSearch altoidstring lacks {name}")
    try:
        return int(raw)
    except ValueError as exc:
        raise GallicaResponseError(
            f"ContentSearch altoidstring {name} is not an integer"
        ) from exc


def _content_search_matches(item: ET.Element) -> tuple[ContentSearchMatch, ...]:
    matches: list[ContentSearchMatch] = []
    for element in item.iter():
        if _local_name(element.tag) != "altoidstring":
            continue
        alto_id = (element.text or "").strip()
        if not alto_id:
            raise GallicaResponseError("ContentSearch altoidstring lacks an OCR identifier")
        matches.append(
            ContentSearchMatch(
                alto_id=alto_id,
                hpos=_required_int_attr(element, "hpos"),
                vpos=_required_int_attr(element, "vpos"),
                width=_required_int_attr(element, "width"),
                height=_required_int_attr(element, "height"),
            )
        )
    return tuple(matches)


def _legacy_alto_id(element: ET.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def parse_content_search(
    xml: str, *, fallback_query: str, start_result: int | None = None,
) -> ContentSearchResults:
    root = _parse_xml(xml, expected_root="results")
    total_raw = root.attrib.get("countResults")
    if total_raw is None:
        raise GallicaResponseError("ContentSearch response does not contain countResults")
    total = _parse_nonnegative_count(total_raw, field="ContentSearch countResults")

    query = fallback_query
    items: list[ContentSearchItem] = []
    for child in root:
        if _local_name(child.tag) == "query" and child.text:
            query = child.text.strip()

    for element in root.iter():
        if _local_name(element.tag) != "item":
            continue
        direct_children = {_local_name(child.tag): child for child in element}
        matches = _content_search_matches(element)
        score: float | None = None
        raw_score = element.attrib.get("score")
        if raw_score:
            try:
                score = float(raw_score)
            except ValueError as exc:
                raise GallicaResponseError("ContentSearch score is not numeric") from exc
        page_id_element = direct_children.get("p_id")
        content_element = direct_children.get("content")
        legacy_alto_id = _legacy_alto_id(direct_children.get("altoid"))
        items.append(
            ContentSearchItem(
                page_id=(
                    page_id_element.text.strip()
                    if page_id_element is not None and page_id_element.text
                    else None
                ),
                content_html=(
                    content_element.text
                    if content_element is not None and content_element.text
                    else None
                ),
                alto_id=matches[0].alto_id if matches else legacy_alto_id,
                score=score,
                page_width=_optional_int_text(direct_children.get("p_width"), field="p_width"),
                page_height=_optional_int_text(direct_children.get("p_height"), field="p_height"),
                matches=matches,
            )
        )

    if len(items) > total:
        raise GallicaResponseError("ContentSearch returned more items than countResults")
    if start_result is not None:
        validate_page(
            service="ContentSearch", start=start_result, total=total,
            count=len(items), maximum=10,
        )
    return ContentSearchResults(query=query, total=total, items=tuple(items), raw_xml=xml)


def _pagination_optional_text(parent: ET.Element, name: str) -> str | None:
    for child in parent:
        if _local_name(child.tag) == name:
            value = (child.text or "").strip()
            return value or None
    return None


def _pagination_optional_int(parent: ET.Element, name: str) -> int | None:
    value = _pagination_optional_text(parent, name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise GallicaResponseError(f"Pagination {name} is not an integer") from exc


def _pagination_optional_bool(parent: ET.Element, name: str) -> bool | None:
    value = _pagination_optional_text(parent, name)
    if value is None:
        return None
    normalized = value.lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise GallicaResponseError(f"Pagination {name} is not a boolean")


def parse_pagination(xml: str) -> Pagination:
    root = _parse_xml(xml, expected_root="livre")
    structure = next(
        (element for element in root if _local_name(element.tag) == "structure"),
        None,
    )
    if structure is None:
        raise GallicaResponseError("Pagination response does not contain structure")

    image_views = _pagination_optional_int(structure, "nbVueImages")
    if image_views is None or image_views < 1:
        raise GallicaResponseError("Pagination response does not contain a valid nbVueImages")

    pages: list[PaginationPage] = []
    seen_orders: set[int] = set()
    for element in root.iter():
        if _local_name(element.tag) != "page":
            continue
        order = _pagination_optional_int(element, "ordre")
        if order is None or order < 1:
            raise GallicaResponseError("Pagination page does not contain a valid ordre")
        if order in seen_orders:
            raise GallicaResponseError("Pagination contains duplicate view ordre")
        seen_orders.add(order)
        pages.append(
            PaginationPage(
                number=_pagination_optional_text(element, "numero"),
                order=order,
                pagination_type=_pagination_optional_text(element, "pagination_type"),
                legend=_pagination_optional_text(element, "legend"),
            )
        )

    return Pagination(
        first_displayed_page=_pagination_optional_int(structure, "firstDisplayedPage"),
        has_toc=_pagination_optional_bool(structure, "hasToc"),
        toc_location=_pagination_optional_int(structure, "TocLocation"),
        has_content=_pagination_optional_bool(structure, "hasContent"),
        digital_id=_pagination_optional_text(structure, "idUPN"),
        image_views=image_views,
        audio_views=_pagination_optional_int(structure, "nbVueAudio"),
        pages=tuple(pages),
        raw_xml=xml,
    )
