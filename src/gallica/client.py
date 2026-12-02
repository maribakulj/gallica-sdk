from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from typing import Literal, Self, cast

import httpx

from ._artifact_sources import BASE_URL, alto_request, image_url, metadata_request, text_url
from ._pagination import TraversalGuard
from .agent import CapabilitySpec
from .agent import capabilities as capability_contracts
from .ark import ark_uri, normalize_ark
from .corpus import Corpus
from .document import Document
from .exceptions import GallicaResponseError
from .models import (
    Categories,
    CategoryValue,
    ContentSearchResults,
    DocumentMetadata,
    DublinCoreRecord,
    IIIFImageInfo,
    IIIFPresentationManifest,
    Pagination,
    SearchResults,
    TocDocument,
)
from .parsing import parse_content_search, parse_oai_record, parse_pagination, parse_sru
from .periodical import Periodical
from .transport import Transport


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _looks_like_html(content: bytes) -> bool:
    prefix = content.lstrip()[:64].lower()
    return prefix.startswith((b"<!doctype html", b"<html"))


def _reject_html(response: httpx.Response, *, service: str) -> None:
    content_type = response.headers.get("Content-Type", "").lower()
    if "text/html" in content_type or _looks_like_html(response.content):
        raise GallicaResponseError(f"{service} returned HTML instead of the expected payload")


def _validate_categories(response: httpx.Response, *, query: str) -> Categories:
    _reject_html(response, service="Categories")
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise GallicaResponseError("Categories response is not valid JSON") from exc
    if not isinstance(payload, list):
        raise GallicaResponseError("Categories response is not a JSON array")

    values: list[CategoryValue] = []
    for index, raw_item in enumerate(payload):
        if not isinstance(raw_item, dict):
            raise GallicaResponseError(f"Categories item {index} is not a JSON object")
        category = raw_item.get("value")
        clean_value = raw_item.get("cleanValue")
        count = raw_item.get("howMany")
        raw_label = raw_item.get("libelleValue")
        if not isinstance(category, str) or not category:
            raise GallicaResponseError(f"Categories item {index} has invalid value")
        if not isinstance(clean_value, str):
            raise GallicaResponseError(f"Categories item {index} has invalid cleanValue")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise GallicaResponseError(f"Categories item {index} has invalid howMany")
        if raw_label is not None and not isinstance(raw_label, str):
            raise GallicaResponseError(f"Categories item {index} has invalid libelleValue")
        values.append(
            CategoryValue(
                category=category,
                clean_value=clean_value,
                approximate_count=count,
                label=raw_label or None,
            )
        )
    return Categories(query=query, values=tuple(values), raw_json=response.text)


def _validate_alto(response: httpx.Response) -> bytes:
    _reject_html(response, service="ALTO")
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        raise GallicaResponseError("ALTO response is not valid XML") from exc
    if _local_name(root.tag).lower() != "alto":
        raise GallicaResponseError(
            f"ALTO response has unexpected root {_local_name(root.tag)!r}"
        )
    if not any(
        _local_name(layout.tag) == "Layout"
        and any(_local_name(page.tag) == "Page" for page in layout)
        for layout in root
    ):
        raise GallicaResponseError("ALTO response lacks a Layout/Page structure")
    return response.content


_IMAGE_FORMATS = {
    "jpg": "jpg",
    "jpeg": "jpg",
    "png": "png",
    "gif": "gif",
    "tif": "tif",
    "tiff": "tif",
    "webp": "webp",
    "jp2": "jp2",
    "bmp": "bmp",
}
_IMAGE_MEDIA_TYPES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/tiff": "tif",
    "image/webp": "webp",
    "image/jp2": "jp2",
    "image/bmp": "bmp",
    "image/x-ms-bmp": "bmp",
}


def _image_signature(content: bytes) -> str | None:
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if content.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return "tif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "webp"
    if content.startswith(b"\x00\x00\x00\x0cjP  \r\n\x87\n"):
        return "jp2"
    if content.startswith(b"BM") and len(content) >= 14:
        return "bmp"
    return None


def _validate_image(response: httpx.Response, *, fmt: str | None = None) -> bytes:
    content = response.content
    if not content:
        raise GallicaResponseError("IIIF image response is empty")
    _reject_html(response, service="IIIF image")
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    detected = _image_signature(content)
    if detected is None:
        raise GallicaResponseError(
            f"IIIF image response has unexpected content type {content_type or '<missing>'!r}"
            " or unrecognized image signature"
        )
    declared = _IMAGE_MEDIA_TYPES.get(content_type)
    if content_type.startswith("image/") and declared != detected:
        raise GallicaResponseError("IIIF image media type conflicts with its signature")
    if fmt is not None and _IMAGE_FORMATS.get(fmt.lower()) != detected:
        raise GallicaResponseError("IIIF image signature does not match the requested format")
    # This is signature-level validation, not full decoding or corruption detection.
    return content


def _validate_text(response: httpx.Response) -> str:
    if not response.content.strip():
        raise GallicaResponseError("plain OCR text response is empty")
    final_path = response.url.path.lower()
    prefix = response.content[:16384].lower()
    if "/altcha" in final_path or b"altcha-widget" in prefix or b"/search/altcha" in prefix:
        raise GallicaResponseError("plain OCR text request was redirected to an anti-bot challenge")
    return response.text


def _looks_like_tei(content: bytes) -> bool:
    prefix = content.lstrip()[:4096]
    return re.search(br"<(?:[A-Za-z0-9_.-]+:)?TEI(?:\.2)?(?:\s|>)", prefix, re.IGNORECASE) is not None


def _validate_toc(response: httpx.Response) -> TocDocument:
    if not response.content.strip():
        raise GallicaResponseError("Toc response is empty")
    if _looks_like_html(response.content):
        return TocDocument(format="html", raw=response.text, well_formed=None)

    looks_tei = _looks_like_tei(response.content)
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        if looks_tei:
            return TocDocument(format="tei", raw=response.text, well_formed=False)
        raise GallicaResponseError("Toc response is neither recognizable HTML nor TEI") from exc

    if _local_name(root.tag) not in {"TEI.2", "TEI"}:
        raise GallicaResponseError(
            f"Toc response has unexpected XML root {_local_name(root.tag)!r}"
        )
    return TocDocument(format="tei", raw=response.text, well_formed=True)


def _iiif_contexts(raw_context: object) -> tuple[str, ...]:
    if raw_context is None:
        return ()
    if isinstance(raw_context, str):
        return (raw_context,)
    if isinstance(raw_context, list) and all(isinstance(item, str) for item in raw_context):
        return tuple(raw_context)
    raise GallicaResponseError("IIIF Presentation manifest has invalid @context")


def _iiif_version_from_context(
    contexts: tuple[str, ...],
) -> Literal["2", "3"] | None:
    versions: set[Literal["2", "3"]] = set()
    for context in contexts:
        lowered = context.lower()
        if "/presentation/2/" in lowered:
            versions.add("2")
        if "/presentation/3/" in lowered:
            versions.add("3")
    if len(versions) > 1:
        raise GallicaResponseError("IIIF Presentation manifest mixes v2 and v3 contexts")
    return next(iter(versions), None)


def _iiif_version_from_structure(
    payload: dict[str, object],
) -> Literal["2", "3"] | None:
    is_v2 = payload.get("@type") == "sc:Manifest" or "sequences" in payload
    is_v3 = payload.get("type") == "Manifest" or "items" in payload
    if is_v2 and is_v3:
        raise GallicaResponseError("IIIF Presentation manifest mixes v2 and v3 structure")
    if is_v2:
        return "2"
    if is_v3:
        return "3"
    return None


def _validate_canvas(
    canvas: object, *, identifier_key: str, type_key: str, canvas_type: str
) -> None:
    if not isinstance(canvas, dict):
        raise GallicaResponseError("IIIF Presentation canvas is not an object")
    identifier = canvas.get(identifier_key)
    if not isinstance(identifier, str) or not identifier.strip():
        raise GallicaResponseError("IIIF Presentation canvas lacks a valid identifier")
    if canvas.get(type_key) != canvas_type:
        raise GallicaResponseError("IIIF Presentation item is not a Canvas")


def _validate_iiif_manifest(response: httpx.Response) -> IIIFPresentationManifest:
    _reject_html(response, service="IIIF Presentation manifest")
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise GallicaResponseError("IIIF Presentation manifest is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GallicaResponseError("IIIF Presentation manifest is not a JSON object")

    manifest = cast(dict[str, object], payload)
    contexts = _iiif_contexts(manifest.get("@context"))
    context_version = _iiif_version_from_context(contexts)
    structure_version = _iiif_version_from_structure(manifest)
    if context_version is not None and structure_version is not None and context_version != structure_version:
        raise GallicaResponseError("IIIF Presentation manifest context conflicts with its structure")
    version: Literal["2", "3"]
    if context_version is not None:
        version = context_version
    elif structure_version is not None:
        version = structure_version
    else:
        raise GallicaResponseError("JSON payload is not recognizable as an IIIF Presentation manifest")

    identifier: str | None
    canvas_count: int | None
    if version == "2":
        if manifest.get("@type", "sc:Manifest") != "sc:Manifest":
            raise GallicaResponseError("IIIF Presentation v2 payload is not a Manifest")
        raw_identifier = manifest.get("@id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Presentation v2 manifest lacks a valid @id")
        identifier = raw_identifier
        sequences = manifest.get("sequences")
        if not isinstance(sequences, list):
            raise GallicaResponseError("IIIF Presentation v2 manifest lacks a sequences array")
        canvas_count = 0
        for index, sequence in enumerate(sequences):
            if not isinstance(sequence, dict):
                raise GallicaResponseError(f"IIIF Presentation v2 sequence {index} is not an object")
            canvases = sequence.get("canvases")
            if not isinstance(canvases, list):
                raise GallicaResponseError(f"IIIF Presentation v2 sequence {index} lacks canvases")
            for canvas in canvases:
                _validate_canvas(
                    canvas, identifier_key="@id", type_key="@type", canvas_type="sc:Canvas"
                )
            canvas_count += len(canvases)
    else:
        if manifest.get("type", "Manifest") != "Manifest":
            raise GallicaResponseError("IIIF Presentation v3 payload is not a Manifest")
        raw_identifier = manifest.get("id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks a valid id")
        identifier = raw_identifier
        items = manifest.get("items")
        if not isinstance(items, list):
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks an items array")
        for canvas in items:
            _validate_canvas(canvas, identifier_key="id", type_key="type", canvas_type="Canvas")
        canvas_count = len(items)

    return IIIFPresentationManifest(
        version=version,
        identifier=identifier,
        context=contexts,
        canvas_count=canvas_count,
        raw_json=response.text,
    )


def _iiif_image_contexts(raw_context: object) -> tuple[str, ...]:
    if raw_context is None:
        return ()
    if isinstance(raw_context, str):
        return (raw_context,)
    if isinstance(raw_context, list) and all(isinstance(item, str) for item in raw_context):
        return tuple(raw_context)
    raise GallicaResponseError("IIIF Image info response has invalid @context")


def _iiif_image_profiles(raw_profile: object) -> tuple[str, ...]:
    if raw_profile is None:
        return ()
    if isinstance(raw_profile, str):
        return (raw_profile,)
    if not isinstance(raw_profile, list):
        raise GallicaResponseError("IIIF Image info response has invalid profile")
    profiles: list[str] = []
    for item in raw_profile:
        if isinstance(item, str):
            profiles.append(item)
        elif not isinstance(item, dict):
            raise GallicaResponseError("IIIF Image info response has invalid profile entry")
    return tuple(profiles)


def _iiif_image_version(
    contexts: tuple[str, ...], profiles: tuple[str, ...]
) -> Literal["2", "3", "unknown"]:
    versions: set[Literal["2", "3"]] = set()
    for value in (*contexts, *profiles):
        lowered = value.lower()
        if "/image/2/" in lowered:
            versions.add("2")
        if "/image/3/" in lowered:
            versions.add("3")
    if len(versions) > 1:
        raise GallicaResponseError("IIIF Image info response mixes v2 and v3 indicators")
    if not versions:
        return "unknown"
    return next(iter(versions))


def _validate_iiif_info(response: httpx.Response) -> IIIFImageInfo:
    _reject_html(response, service="IIIF info.json")
    try:
        payload: object = response.json()
    except ValueError as exc:
        raise GallicaResponseError("IIIF info response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GallicaResponseError("IIIF info response is not a JSON object")

    info = cast(dict[str, object], payload)
    width = info.get("width")
    height = info.get("height")
    if isinstance(width, bool) or not isinstance(width, int) or width < 1:
        raise GallicaResponseError("IIIF info response lacks positive integer width/height")
    if isinstance(height, bool) or not isinstance(height, int) or height < 1:
        raise GallicaResponseError("IIIF info response lacks positive integer width/height")

    contexts = _iiif_image_contexts(info.get("@context"))
    profiles = _iiif_image_profiles(info.get("profile"))
    version = _iiif_image_version(contexts, profiles)

    protocol = info.get("protocol")
    if protocol is not None and not isinstance(protocol, str):
        raise GallicaResponseError("IIIF info response has invalid protocol")

    raw_identifier: object
    if version == "2":
        raw_identifier = info.get("@id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Image v2 info response lacks a valid @id")
    elif version == "3":
        raw_identifier = info.get("id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Image v3 info response lacks a valid id")
    else:
        raw_identifier = info.get("id", info.get("@id"))
        if raw_identifier is not None and not isinstance(raw_identifier, str):
            raise GallicaResponseError("IIIF info response has an invalid identifier")

    return IIIFImageInfo(
        version=version,
        identifier=raw_identifier,
        context=contexts,
        protocol=protocol,
        profiles=profiles,
        width=width,
        height=height,
        raw_json=response.text,
    )


class Gallica:
    """Entry point for the public Gallica APIs."""

    def __init__(self, transport: Transport | None = None) -> None:
        self._transport = transport or Transport()

    def close(self) -> None:
        self._transport.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    @staticmethod
    def capabilities() -> tuple[CapabilitySpec, ...]:
        return capability_contracts()

    def document(self, ark: str) -> Document:
        return Document(self, normalize_ark(ark))

    def periodical(self, ark: str) -> Periodical:
        return Periodical(self, normalize_ark(ark))

    def corpus(self, arks: Iterable[str]) -> Corpus:
        return Corpus(self, arks)

    def search(
        self,
        query: str,
        *,
        start_record: int = 1,
        maximum_records: int = 50,
    ) -> SearchResults:
        if start_record < 1:
            raise ValueError("start_record must be >= 1")
        if not 1 <= maximum_records <= 50:
            raise ValueError("maximum_records must be between 1 and 50")
        response = self._transport.get(
            f"{BASE_URL}/SRU",
            params={
                "operation": "searchRetrieve",
                "version": "1.2",
                "query": query,
                "startRecord": str(start_record),
                "maximumRecords": str(maximum_records),
            },
        )
        return parse_sru(
            response.text, fallback_query=query,
            start_record=start_record, maximum_records=maximum_records,
        )

    def categories(self, query: str) -> Categories:
        """Return Categories refinements for an SRU/CQL query."""
        if not query.strip():
            raise ValueError("query must not be empty")
        response = self._transport.get(
            f"{BASE_URL}/services/Categories",
            params={"SRU": f"({query})"},
        )
        return _validate_categories(response, query=query)

    def search_all(
        self,
        query: str,
        *,
        limit: int | None = None,
        page_size: int = 50,
    ) -> Iterator[DublinCoreRecord]:
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1 when supplied")
        if not 1 <= page_size <= 50:
            raise ValueError("page_size must be between 1 and 50")
        yielded = 0
        start_record = 1
        guard = TraversalGuard("SRU")
        while True:
            requested = page_size if limit is None else min(page_size, limit - yielded)
            if requested <= 0:
                return
            page = self.search(query, start_record=start_record, maximum_records=requested)
            guard.observe(
                start=start_record, total=page.total,
                records=[record.as_dict() for record in page.records], maximum=requested,
            )
            if not page.records:
                return
            for record in page.records:
                yield record
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            start_record += len(page.records)
            if start_record > page.total:
                return

    def _metadata(self, ark: str) -> DocumentMetadata:
        normalized = normalize_ark(ark)
        url, params = metadata_request(normalized)
        response = self._transport.get(url, params=params)
        return parse_oai_record(response.text, ark=normalized)

    def _pagination(self, ark: str) -> Pagination:
        response = self._transport.get(
            f"{BASE_URL}/services/Pagination", params={"ark": normalize_ark(ark)}
        )
        if _looks_like_html(response.content):
            raise GallicaResponseError("Pagination returned HTML instead of XML")
        return parse_pagination(response.text)

    def _page_count(self, ark: str) -> int:
        return self._pagination(ark).image_views

    def _toc(self, ark: str) -> TocDocument:
        response = self._transport.get(
            f"{BASE_URL}/services/Toc",
            params={"ark": f"ark:/12148/{normalize_ark(ark)}"},
        )
        return _validate_toc(response)

    def _iiif_manifest(self, ark: str) -> IIIFPresentationManifest:
        response = self._transport.get(
            f"{BASE_URL}/iiif/{ark_uri(ark)}/manifest.json"
        )
        return _validate_iiif_manifest(response)

    def _text(self, ark: str, *, start_view: int | None = None, nviews: int | None = None) -> str:
        url = text_url(ark, start_view=start_view, nviews=nviews)
        return _validate_text(self._transport.get(url, bucket="text"))

    def _content_search(
        self,
        ark: str,
        query: str,
        *,
        page: int | None = None,
        start_result: int | None = None,
    ) -> ContentSearchResults:
        params = {"ark": normalize_ark(ark), "query": query}
        if page is not None:
            if page < 1:
                raise ValueError("page must be >= 1")
            params["page"] = str(page)
        if start_result is not None:
            if start_result < 1:
                raise ValueError("start_result must be >= 1")
            params["startResult"] = str(start_result)
        response = self._transport.get(f"{BASE_URL}/services/ContentSearch", params=params)
        return parse_content_search(
            response.text, fallback_query=query, start_result=start_result or 1
        )

    def _alto(self, ark: str, view: int) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        url, params = alto_request(ark, view)
        response = self._transport.get(url, params=params)
        return _validate_alto(response)

    def _issues_for_year(self, ark: str, year: int) -> tuple[tuple[date, str], ...]:
        if isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= 9999:
            raise ValueError("year must be an integer between 1 and 9999")
        response = self._transport.get(
            f"{BASE_URL}/services/Issues",
            params={"ark": f"ark:/12148/{normalize_ark(ark)}/date", "date": str(year)},
        )
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise GallicaResponseError("Issues response is not valid XML") from exc
        if _local_name(root.tag) not in {"issues", "results"}:
            raise GallicaResponseError(
                f"Issues response has unexpected root {_local_name(root.tag)!r}"
            )
        issues: list[tuple[date, str]] = []
        seen: set[tuple[date, str]] = set()
        for element in root.iter():
            if _local_name(element.tag) != "issue":
                continue
            issue_ark = element.attrib.get("ark")
            raw_day = element.attrib.get("dayOfYear")
            if not issue_ark or not raw_day:
                raise GallicaResponseError("Issues entry lacks ark or dayOfYear")
            try:
                issue_date = date(year, 1, 1) + timedelta(days=int(raw_day) - 1)
                if issue_date.year != year:
                    raise ValueError("dayOfYear outside the requested year")
                normalized = normalize_ark(issue_ark)
            except (ValueError, OverflowError) as exc:
                raise GallicaResponseError("Issues entry has invalid ark or dayOfYear") from exc
            entry = (issue_date, normalized)
            if entry not in seen:
                issues.append(entry)
                seen.add(entry)
        return tuple(issues)

    def _issue_for_date(self, ark: str, when: date) -> str | None:
        matches = tuple(
            issue_ark for issue_date, issue_ark in self._issues_for_year(ark, when.year)
            if issue_date == when
        )
        if len(matches) > 1:
            raise GallicaResponseError("multiple issues on this date; use Periodical.issues_on()")
        return matches[0] if matches else None

    def _iiif_info(self, ark: str, view: int) -> IIIFImageInfo:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(f"{BASE_URL}/iiif/{ark_uri(ark)}/f{view}/info.json")
        return _validate_iiif_info(response)

    @staticmethod
    def _iiif_bucket(size: str) -> str:
        if size == "full":
            return "iiif_hd"
        token = size.split(",", 1)[0].lstrip("!^")
        try:
            return "iiif_hd" if int(token) > 1000 else "default"
        except ValueError:
            return "default"

    def _image(
        self,
        ark: str,
        view: int,
        *,
        width: int = 1000,
        fmt: str = "jpg",
    ) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        if width < 1:
            raise ValueError("width must be >= 1")
        if not re.fullmatch(r"[A-Za-z0-9]+", fmt):
            raise ValueError("invalid IIIF image format")
        if fmt.lower() not in _IMAGE_FORMATS:
            raise ValueError("unsupported IIIF image format for signature validation")
        size = f"{width},"
        url = image_url(ark, view, width=width, fmt=fmt)
        response = self._transport.get(url, bucket=self._iiif_bucket(size))
        return _validate_image(response, fmt=fmt)
