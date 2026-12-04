from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict

from .exceptions import GallicaQueryError, GallicaResponseError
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
_LATIN1_DECLARATION_RE = re.compile(
    rb"""^((?:\xef\xbb\xbf)?\s*<\?xml[^>]*?encoding\s*=\s*["'])(iso-8859-1|latin-?1)(["'])""",
    re.IGNORECASE,
)
_LINE_BREAK_RE = re.compile(r"[ \t]*<br\s*/?>[ \t]*\n?", re.IGNORECASE)
_PAGE_BREAK_RE = re.compile(r"\s*</br>\s*", re.IGNORECASE)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def fix_declared_encoding(content: bytes) -> bytes:
    """Correct an XML declaration that announces ISO-8859-1 for UTF-8 content.

    Some Gallica services label UTF-8 documents as ISO-8859-1, which turns every
    accented character into mojibake when the declaration is trusted. Only the
    declaration is rewritten, and only when the body is valid UTF-8 containing
    non-ASCII bytes (genuine ISO-8859-1 French text is not valid UTF-8).
    """
    match = _LATIN1_DECLARATION_RE.match(content)
    if match is None or content.isascii():
        return content
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return content
    return match.group(1) + b"UTF-8" + match.group(3) + content[match.end() :]


def plain_text(raw: str) -> str:
    """Convert Gallica ``texteBrut`` markup into plain text.

    Lines end with ``<br/>`` and pages are separated by ``</BR>``. Lines become
    ``\n`` and pages are separated by a form feed (``\f``). Other characters are
    kept as they are, since OCR text may itself contain ``<``.
    """
    pages = []
    for page in _PAGE_BREAK_RE.split(raw.replace("\r\n", "\n").replace("\r", "\n")):
        text = _LINE_BREAK_RE.sub("\n", page)
        text = "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
        pages.append(text)
    while pages and not pages[-1]:
        pages.pop()
    return "\f".join(pages)


def _parse_xml(xml: str | bytes, *, expected_root: str) -> ET.Element:
    payload = fix_declared_encoding(xml) if isinstance(xml, bytes) else xml
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise GallicaResponseError(f"invalid XML response for {expected_root}") from exc
    if _local_name(root.tag) != expected_root:
        raise GallicaResponseError(
            f"unexpected XML root {_local_name(root.tag)!r}; expected {expected_root!r}"
        )
    return root


def _xml_text(xml: str | bytes) -> str:
    if isinstance(xml, str):
        return xml
    fixed = fix_declared_encoding(xml)
    try:
        return fixed.decode("utf-8")
    except UnicodeDecodeError:
        return fixed.decode("latin-1")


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
        count = int(raw.strip())
    except ValueError as exc:
        raise GallicaResponseError(f"{field} is not an integer") from exc
    if count < 0:
        raise GallicaResponseError(f"{field} must be non-negative")
    return count


def parse_sru(xml: str | bytes, *, fallback_query: str) -> SearchResults:
    root = _parse_xml(xml, expected_root="searchRetrieveResponse")
    # SRU reports invalid queries as diagnostics, possibly with HTTP 200 and no
    # records: never turn them into an empty success.
    for element in root.iter():
        if _local_name(element.tag) == "diagnostic":
            details = " ".join(
                (child.text or "").strip()
                for child in element
                if _local_name(child.tag) in {"uri", "message", "details"}
            ).strip()
            raise GallicaQueryError(f"SRU diagnostic: {details or 'unspecified'}")

    counters = [child for child in root if _local_name(child.tag) == "numberOfRecords"]
    if len(counters) != 1 or not (counters[0].text or "").strip():
        raise GallicaResponseError("SRU response must contain exactly one numberOfRecords")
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
    return SearchResults(query=query, total=total, records=tuple(records), raw_xml=_xml_text(xml))


def parse_oai_record(xml: str | bytes, *, ark: str) -> DocumentMetadata:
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
    if record.gallica_arks and ark not in record.gallica_arks:
        # The service may answer an unknown identifier with an unrelated record.
        raise GallicaResponseError(
            f"OAIRecord returned the record of {record.gallica_arks[0]!r}, not {ark!r}"
        )
    return DocumentMetadata(
        ark=ark,
        record=record,
        indexing_mode=indexing_mode,
        ocr_quality=ocr_quality,
        raw_xml=_xml_text(xml),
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


def _parse_content_search_json(content: str | bytes, *, fallback_query: str) -> ContentSearchResults:
    try:
        payload: object = json.loads(content)
    except ValueError as exc:
        raise GallicaResponseError("ContentSearch response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GallicaResponseError("ContentSearch JSON response is not an object")
    total = payload.get("countResults")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise GallicaResponseError("ContentSearch countResults is not a non-negative integer")
    raw_items = payload.get("items")
    if raw_items is None and total == 0:
        raw_items = []
    if not isinstance(raw_items, list):
        raise GallicaResponseError("ContentSearch items is not an array")
    items: list[ContentSearchItem] = []
    for index, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise GallicaResponseError(f"ContentSearch item {index} is not an object")
        page_id = raw.get("id")
        content_html = raw.get("content")
        items.append(
            ContentSearchItem(
                page_id=page_id if isinstance(page_id, str) and page_id else None,
                content_html=content_html if isinstance(content_html, str) and content_html else None,
                alto_id=None,
                score=None,
            )
        )
    query = payload.get("query")
    raw_text = content if isinstance(content, str) else content.decode("utf-8", errors="replace")
    return ContentSearchResults(
        query=query.strip() if isinstance(query, str) and query.strip() else fallback_query,
        total=total,
        items=tuple(items),
        raw_xml=raw_text,
    )


def parse_content_search(xml: str | bytes, *, fallback_query: str) -> ContentSearchResults:
    """Parse a ContentSearch response, served either as XML or as JSON."""
    head = xml.lstrip()[:1]
    if head in ("{", b"{"):
        return _parse_content_search_json(xml, fallback_query=fallback_query)
    root = _parse_xml(xml, expected_root="results")
    total_raw = root.attrib.get("countResults")
    if total_raw is None or not total_raw.strip():
        raise GallicaResponseError("ContentSearch response lacks countResults")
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

    return ContentSearchResults(
        query=query, total=total, items=tuple(items), raw_xml=_xml_text(xml)
    )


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


def parse_pagination(xml: str | bytes) -> Pagination:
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
    for element in root.iter():
        if _local_name(element.tag) != "page":
            continue
        order = _pagination_optional_int(element, "ordre")
        if order is None or order < 1:
            raise GallicaResponseError("Pagination page does not contain a valid ordre")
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
        raw_xml=_xml_text(xml),
    )
