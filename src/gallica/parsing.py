from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .ark import normalize_ark
from .exceptions import GallicaIdentityError, GallicaQueryError, GallicaResponseError
from .formats._json import load_json
from .formats.iiif import IIIFFormatError, read_canvas, read_rights
from .identity import IdentityEvidence, IdentityStatus, manifest_identity, record_identity
from .models import (
    ContentSearchItem,
    ContentSearchMatch,
    ContentSearchResults,
    DocumentMetadata,
    DublinCoreRecord,
    IIIFPresentationManifest,
    Pagination,
    PaginationPage,
    SearchRecord,
    SearchResults,
    _served_date,
)

_DC_NS = "http://purl.org/dc/elements/1.1/"
_LATIN1_DECLARATION_RE = re.compile(
    rb"""^((?:\xef\xbb\xbf)?\s*<\?xml[^>]*?encoding\s*=\s*["'])(iso-8859-1|latin-?1)(["'])""",
    re.IGNORECASE,
)
_LINE_BREAK_RE = re.compile(r"[ \t]*<br\s*/?>[ \t]*\n?", re.IGNORECASE)
_PAGE_BREAK_RE = re.compile(r"\s*</br>\s*", re.IGNORECASE)


def _local_name(tag: str) -> str:
    # A Clark name ("{namespace}local") holds at most one "}".
    return tag.rsplit("}", 1)[-1]  # pragma: no mutate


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
        content.decode("utf-8")  # pragma: no mutate (codec names ignore case)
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
    except (ET.ParseError, LookupError, ValueError) as exc:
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
        return fixed.decode("utf-8")  # pragma: no mutate (codec names ignore case)
    except UnicodeDecodeError:
        return fixed.decode("latin-1")  # pragma: no mutate


_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def _dc_record(element: ET.Element) -> DublinCoreRecord:
    values: dict[str, list[str]] = defaultdict(list)
    languages: dict[str, list[str | None]] = defaultdict(list)
    for child in element:
        if child.tag.startswith(f"{{{_DC_NS}}}") and child.text:
            text = child.text.strip()
            if text:
                values[_local_name(child.tag)].append(text)
                languages[_local_name(child.tag)].append(child.get(_XML_LANG) or None)
    return DublinCoreRecord(
        {name: tuple(items) for name, items in values.items()},
        {name: tuple(items) for name, items in languages.items()},
    )


def _parse_nonnegative_count(raw: str, *, field: str) -> int:
    try:
        count = int(raw.strip())
    except ValueError as exc:
        raise GallicaResponseError(f"{field} is not an integer") from exc
    if count < 0:
        raise GallicaResponseError(f"{field} must be non-negative")
    return count


_DECOLLAPSER_RE = re.compile(
    r"<numberOfRecordsDecollapser>\s*(\d+)\s*</numberOfRecordsDecollapser>"
)


def _sru_record(element: ET.Element, *, start_record: int, rank: int) -> SearchRecord:
    """Read one ``record``: Dublin Core, rank in the page and ``extraRecordData``."""
    dc = next(
        (child for child in element.iter() if child.tag.endswith("}dc")),
        None,
    )
    if dc is None:
        raise GallicaResponseError(f"SRU record {rank} has no Dublin Core data")
    record = _dc_record(dc)
    extra: dict[str, str] = {}
    served_rank: int | None = None
    for child in element:
        name = _local_name(child.tag)
        if name == "recordPosition":
            served_rank = _parse_nonnegative_count(child.text or "", field="SRU recordPosition")
        elif name == "extraRecordData":
            for item in child:
                extra[_local_name(item.tag)] = (item.text or "").strip()
    # The gateway numbers records from 0 within each page, unlike SRU 1.2 (absolute).
    if served_rank is not None and served_rank != rank:
        raise GallicaResponseError(
            f"SRU recordPosition {served_rank} where {rank} was expected: records out of order"
        )
    uri = extra.get("uri")
    ark = None if uri else record.ark
    problem: str | None = None
    if uri and uri.startswith("oai:") and "ark:/" not in uri:
        # A partner's record (provenance other than Gallica): its uri is the OAI
        # identifier of the partner's repository and ``link`` the document there; it
        # has no Gallica ARK (observed on the gateway, December 2026).
        uri = None
    if uri:
        try:
            ark = normalize_ark(uri)
        except ValueError:
            problem = f"uri is not an ARK: {uri!r}"
        # A press issue cites its title's list of issues (``cb…/date``) besides, or
        # instead of, its own ARK: only identifiers naming a document can contradict.
        own = record.document_arks
        if ark is not None and own and ark not in own:
            problem = f"uri {ark} and dc:identifier {', '.join(own)} disagree"
            ark = None  # neither can be trusted
    return SearchRecord(
        position=start_record + rank, ark=ark, dublin_core=record, extra=extra, problem=problem
    )


def parse_sru(xml: str | bytes, *, fallback_query: str, start_record: int = 1) -> SearchResults:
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
    items: list[SearchRecord] = []
    next_position: int | None = None
    uncollapsed: int | None = None

    for element in root.iter():
        name = _local_name(element.tag)
        if name == "query" and element.text and query == fallback_query:
            query = element.text.strip()
        elif name == "record" and element.tag.endswith("}record"):
            items.append(_sru_record(element, start_record=start_record, rank=len(items)))
        elif name == "nextRecordPosition" and element.text and element.text.strip():
            next_position = _parse_nonnegative_count(element.text, field="SRU nextRecordPosition")
        elif name == "extraResponseData" and element.text:
            # Served as escaped markup: <numberOfRecordsDecollapser>377</…>.
            match = _DECOLLAPSER_RE.search(element.text)
            if match:
                uncollapsed = int(match[1])

    if len(items) > total:
        raise GallicaResponseError("SRU returned more records than numberOfRecords")
    if next_position is not None and next_position != start_record + len(items):
        raise GallicaResponseError(
            f"SRU nextRecordPosition is {next_position}, but startRecord {start_record} "
            f"plus {len(items)} records gives {start_record + len(items)}"
        )
    return SearchResults(
        query=query,
        total=total,
        records=tuple(items),
        raw_xml=_xml_text(xml),
        start_record=start_record,
        next_record_position=next_position,
        total_uncollapsed=uncollapsed,
    )


IIIF_PRESENTATION_3 = "://iiif.io/api/presentation/3/context.json"
IIIF_IMAGE_3 = "://iiif.io/api/image/3/context.json"
IIIF_MANIFEST = "IIIF Presentation manifest"


def iiif_object(content: str | bytes, *, service: str, context: str) -> dict[str, Any]:
    """The JSON object of an IIIF 3 response, whose ``@context`` must say so."""
    try:
        payload = load_json(content)
    except ValueError as exc:
        raise GallicaResponseError(f"{service} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GallicaResponseError(f"{service} is not a JSON object")
    if not any(value.endswith(context) for value in iiif_contexts(payload)):
        raise GallicaResponseError(f"{service} does not declare the context http{context}")
    if not isinstance(payload.get("id"), str) or not payload["id"]:
        raise GallicaResponseError(f"{service} lacks a valid id")
    return payload


def iiif_contexts(payload: Mapping[str, object]) -> tuple[str, ...]:
    """``@context``: one URL, or several (IIIF gives its own last)."""
    raw = payload.get("@context")
    values = raw if isinstance(raw, list) else [raw]
    return tuple(value for value in values if isinstance(value, str))


def read_iiif_manifest(
    content: str | bytes, *, ark: str
) -> tuple[IIIFPresentationManifest, IdentityEvidence]:
    """The manifest, and what its ``id`` and canvases say of its identity.

    The same validation on receipt and when a corpus is resumed.
    """
    manifest = iiif_object(content, service=IIIF_MANIFEST, context=IIIF_PRESENTATION_3)
    items = manifest.get("items")
    if manifest.get("type") != "Manifest" or not isinstance(items, list):
        raise GallicaResponseError(f"{IIIF_MANIFEST} lacks its type or its items array")
    try:
        canvases = tuple(read_canvas(index, item) for index, item in enumerate(items))
        rights = read_rights(manifest)
    except IIIFFormatError as exc:
        raise GallicaResponseError(f"{IIIF_MANIFEST}: {exc}") from exc
    views = [canvas.view for canvas in canvases]
    if all(view is not None for view in views) and views != list(range(1, len(views) + 1)):
        raise GallicaResponseError(f"{IIIF_MANIFEST}: canvases are not views 1, 2, 3… in order")
    raw = content if isinstance(content, str) else content.decode(json.detect_encoding(content))
    value = IIIFPresentationManifest(
        identifier=manifest["id"],
        context=iiif_contexts(manifest),
        raw_json=raw,
        canvases=canvases,
        rights=rights,
    )
    canvas_ids = tuple(canvas.id for canvas in canvases)
    return value, manifest_identity(value.identifier, canvas_ids, ark)


def read_oai_record(xml: str | bytes, *, ark: str) -> tuple[DocumentMetadata, IdentityEvidence]:
    """The notice, and what its header and Dublin Core identifiers say of its identity.

    One reading of the response, the same on receipt and when a corpus is resumed.
    """
    metadata, header_identifier = _oai_record(xml, ark=ark)
    return metadata, record_identity(header_identifier, metadata.record.gallica_arks, ark)


def parse_oai_record(xml: str | bytes, *, ark: str) -> DocumentMetadata:
    return _oai_record(xml, ark=ark)[0]


def _oai_record(xml: str | bytes, *, ark: str) -> tuple[DocumentMetadata, str | None]:
    """The notice, and the first ``header/identifier`` (``oai:bnf.fr:gallica/ark:/…``)."""
    root = _parse_xml(xml, expected_root="results")
    dc_element: ET.Element | None = None
    ocr_quality: float | None = None
    # Elements directly under <results> (typedoc, provenance…), first occurrence.
    top: dict[str, str] = {}
    for child in root:
        name = _local_name(child.tag)
        if name not in top:
            top[name] = (child.text or "").strip()
    datestamp: str | None = None
    header_identifier: str | None = None
    set_specs: list[str] = []

    for element in root.iter():
        name = _local_name(element.tag)
        if name == "dc" and element.tag.endswith("}dc") and dc_element is None:
            dc_element = element
        elif name == "header":
            for child in element:
                text = (child.text or "").strip()
                if _local_name(child.tag) == "datestamp" and text and datestamp is None:
                    datestamp = text
                elif _local_name(child.tag) == "identifier" and text and header_identifier is None:
                    header_identifier = text
                elif _local_name(child.tag) == "setSpec" and text:
                    set_specs.append(text)

    quality = top.get("nqamoyen")
    if quality:
        try:
            ocr_quality = float(quality)
        except ValueError as exc:
            raise GallicaResponseError(f"OAIRecord nqamoyen is not a number: {quality!r}") from exc
        if not (math.isfinite(ocr_quality) and 0 <= ocr_quality <= 100):
            raise GallicaResponseError(f"OAIRecord nqamoyen is not a percentage: {quality!r}")

    if dc_element is None:
        raise GallicaResponseError("OAIRecord response does not contain a Dublin Core record")
    record = _dc_record(dc_element)
    if record.gallica_arks and ark not in record.gallica_arks:
        # The service may answer an unknown identifier with an unrelated record.
        evidence = IdentityEvidence(
            IdentityStatus.CONTRADICTED, (f"dc:identifier={','.join(record.gallica_arks)}",)
        )
        raise GallicaIdentityError(
            f"OAIRecord returned the record of {record.gallica_arks[0]!r}, not {ark!r}",
            evidence=evidence,
        )
    metadata = DocumentMetadata(
        ark=ark,
        record=record,
        indexing_mode=top.get("mode_indexation") or None,
        ocr_quality=ocr_quality,
        raw_xml=_xml_text(xml),
        datestamp=datestamp,
        set_specs=tuple(set_specs),
        document_type=top.get("typedoc") or None,
        provenance=top.get("provenance") or None,
        first_indexation_date=_served_date(top.get("first_indexation_date")),
        announced_views=_announced_views(record),
        catalogue_ark=_catalogue_ark(record),
        visibility_rights=top.get("visibility_rights") or None,
    )
    return metadata, header_identifier


_VIEWS_RE = re.compile(r"Nombre total de vues\s*:\s*(\d+)", re.IGNORECASE)
_CATALOGUE_RE = re.compile(
    r"Notice du catalogue\s*:\s*https?://catalogue\.bnf\.fr/ark:/12148/(cb[0-9a-z]+)",
    re.IGNORECASE,
)


def _announced_views(record: DublinCoreRecord) -> int | None:
    """« Nombre total de vues : n » in ``dc:format``; two different values say nothing."""
    found = {int(m[1]) for value in record.values("format") if (m := _VIEWS_RE.search(value))}
    return found.pop() if len(found) == 1 else None


def _catalogue_ark(record: DublinCoreRecord) -> str | None:
    for value in record.values("relation"):
        match = _CATALOGUE_RE.search(value)
        if match:
            return match[1]
    return None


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
        raise GallicaResponseError(f"ContentSearch altoidstring {name} is not an integer") from exc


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


def _parse_content_search_json(
    content: str | bytes, *, fallback_query: str
) -> ContentSearchResults:
    try:
        payload = load_json(content)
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
                content_html=content_html
                if isinstance(content_html, str) and content_html
                else None,
                alto_id=None,
                score=None,
            )
        )
    query = payload.get("query")
    # json.loads accepted the bytes, so they decode without error in the encoding it detected.
    raw_text = (
        content if isinstance(content, str) else content.decode(json.detect_encoding(content))
    )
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


def _positive_dimension(page: ET.Element, name: str, order: int) -> int | None:
    value = _pagination_optional_int(page, name)
    if value == -1:
        # "Unknown": the same document answers its sizes one day and -1 the next (observed).
        return None
    if value is not None and value < 1:
        raise GallicaResponseError(f"Pagination view {order} has {name} {value}")
    return value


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
    audio_views = _pagination_optional_int(structure, "nbVueAudio")
    if image_views is None or image_views < 0 or (audio_views is not None and audio_views < 0):
        raise GallicaResponseError("Pagination response does not contain a valid nbVueImages")
    anomalies: list[str] = []
    if image_views == 0 and not audio_views:
        anomalies.append("no image or sound view is announced")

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
                view=order,
                pagination_type=_pagination_optional_text(element, "pagination_type"),
                legend=_pagination_optional_text(element, "legend"),
                width=_positive_dimension(element, "image_width", order),
                height=_positive_dimension(element, "image_height", order),
            )
        )

    # A page is attached to its view only when the ranks and the counts agree.
    orders = sorted(page.order for page in pages)
    if len(set(orders)) != len(orders):
        anomalies.append("the same rank is given to several pages")
    elif audio_views:
        # The ranks count the sound views, which are not listed: a record and its sleeve
        # answer ranks 3 and 4 for the images, which are requested as f1 and f2 (the
        # gateway refuses f3: "the document has 2 view(s)").
        last = image_views + audio_views
        if orders and (len(orders) != image_views or orders[-1] > last):
            anomalies.append(
                f"image ranks {orders} do not fit {image_views} images and {audio_views} sound views"
            )
        views = {order: view for view, order in enumerate(orders, start=1)}
        pages = [replace(page, view=views[page.order]) for page in pages]
    elif pages and len(pages) != image_views:
        anomalies.append(f"{len(pages)} pages are listed but {image_views} views announced")
    elif orders != list(range(1, len(orders) + 1)):
        anomalies.append("the ranks are not the sequence 1, 2, 3…")

    return Pagination(
        first_displayed_page=_pagination_optional_int(structure, "firstDisplayedPage"),
        has_toc=_pagination_optional_bool(structure, "hasToc"),
        toc_location=_pagination_optional_int(structure, "TocLocation"),
        has_content=_pagination_optional_bool(structure, "hasContent"),
        digital_id=_pagination_optional_text(structure, "idUPN"),
        image_views=image_views,
        audio_views=audio_views,
        pages=() if anomalies else tuple(pages),
        raw_xml=_xml_text(xml),
        raw_content=xml if isinstance(xml, bytes) else xml.encode("utf-8"),  # pragma: no mutate
        anomalies=tuple(anomalies),
    )
