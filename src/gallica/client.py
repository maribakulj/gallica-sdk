from __future__ import annotations

import re
import threading
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from typing import Literal, Self, cast

import httpx

from ._checks import check_date, check_int, check_optional_int, check_text
from .agent import CapabilitySpec
from .agent import capabilities as capability_contracts
from .ark import normalize_ark
from .corpus import Corpus
from .document import Document
from .exceptions import GallicaError, GallicaIncompleteResultsError, GallicaResponseError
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
from .parsing import (
    fix_declared_encoding,
    parse_content_search,
    parse_oai_record,
    parse_pagination,
    parse_sru,
    plain_text,
)
from .periodical import Periodical
from .routes import GATEWAY_URL, PRECOMPUTED_SIZES, PrecomputedSize, Routes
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
    content = fix_declared_encoding(response.content)
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise GallicaResponseError("ALTO response is not valid XML") from exc
    if _local_name(root.tag).lower() != "alto":
        raise GallicaResponseError(
            f"ALTO response has unexpected root {_local_name(root.tag)!r}"
        )
    return content


def _validate_image(response: httpx.Response) -> bytes:
    content = response.content
    if not content:
        raise GallicaResponseError("IIIF image response is empty")
    _reject_html(response, service="IIIF image")
    content_type = response.headers.get("Content-Type", "").lower()
    if content_type.startswith("image/"):
        return content
    signatures = (
        b"\xff\xd8\xff",
        b"\x89PNG\r\n\x1a\n",
        b"GIF87a",
        b"GIF89a",
        b"RIFF",
        b"\x00\x00\x00\x0cjP  \r\n\x87\n",
    )
    if any(content.startswith(signature) for signature in signatures):
        return content
    raise GallicaResponseError(
        f"IIIF image response has unexpected content type {content_type or '<missing>'!r}"
    )


def _validate_text(response: httpx.Response) -> str:
    """Return plain text; an empty body means the view has no OCR text."""
    if _looks_like_html(response.content):
        raise GallicaResponseError("plain OCR text request returned an HTML page")
    return plain_text(response.text)


def _looks_like_tei(content: bytes) -> bool:
    prefix = content.lstrip()[:4096]
    return re.search(br"<(?:[A-Za-z0-9_.-]+:)?TEI(?:\.2)?(?:\s|>)", prefix, re.IGNORECASE) is not None


def _decoded_xml(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def _validate_toc(response: httpx.Response) -> TocDocument:
    if not response.content.strip():
        raise GallicaResponseError("Toc response is empty")
    if _looks_like_html(response.content):
        return TocDocument(format="html", raw=response.text, well_formed=None)

    content = fix_declared_encoding(response.content)
    looks_tei = _looks_like_tei(content)
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        if looks_tei:
            return TocDocument(format="tei", raw=_decoded_xml(content), well_formed=False)
        raise GallicaResponseError("Toc response is neither recognizable HTML nor TEI") from exc

    if _local_name(root.tag) not in {"TEI.2", "TEI"}:
        raise GallicaResponseError(
            f"Toc response has unexpected XML root {_local_name(root.tag)!r}"
        )
    return TocDocument(format="tei", raw=_decoded_xml(content), well_formed=True)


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
    version: Literal["2", "3", "unknown"]
    if context_version is not None:
        version = context_version
    elif structure_version is not None:
        version = structure_version
    else:
        version = "unknown"

    identifier: str | None
    canvas_count: int | None
    if version == "2":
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
            canvas_count += len(canvases)
    elif version == "3":
        raw_identifier = manifest.get("id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks a valid id")
        identifier = raw_identifier
        items = manifest.get("items")
        if not isinstance(items, list):
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks an items array")
        canvas_count = len(items)
    else:
        raw_identifier = manifest.get("id", manifest.get("@id"))
        if raw_identifier is not None and not isinstance(raw_identifier, str):
            raise GallicaResponseError("IIIF Presentation manifest has an invalid identifier")
        if not contexts and raw_identifier is None:
            raise GallicaResponseError("JSON payload is not recognizable as an IIIF Presentation manifest")
        identifier = raw_identifier
        canvas_count = None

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


_ISSUES_CACHE_SIZE = 64


class Gallica:
    """Entry point for Gallica services, reached through the BnF API gateway.

    ``base_url`` defaults to the official gateway; override it only for tests or a
    compatible mirror. Every request goes through ``transport``, whose default
    shares one polite rate limiter with every other client of the process.
    """

    def __init__(
        self,
        *,
        transport: Transport | None = None,
        base_url: str = GATEWAY_URL,
    ) -> None:
        self._routes = Routes(base_url)
        self._transport = transport or Transport()
        self._issues_cache: dict[tuple[str, int], tuple[tuple[date, str], ...]] = {}
        self._issues_cache_lock = threading.Lock()

    @property
    def routes(self) -> Routes:
        """URLs of the gateway services this client calls."""
        return self._routes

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
        check_text("query", query)
        start_record = check_int("start_record", start_record)
        maximum_records = check_int("maximum_records", maximum_records, maximum=50)
        response = self._transport.get(
            self._routes.sru,
            params={
                "operation": "searchRetrieve",
                "version": "1.2",
                "query": query,
                "startRecord": str(start_record),
                "maximumRecords": str(maximum_records),
            },
            bucket="search",
        )
        return parse_sru(response.content, fallback_query=query)

    def categories(self, query: str) -> Categories:
        """Return Categories refinements for an SRU/CQL query."""
        check_text("query", query)
        response = self._transport.get(
            self._routes.categories,
            params={"SRU": f"({query})"},
            bucket="categories",
        )
        return _validate_categories(response, query=query)

    def search_all(
        self,
        query: str,
        *,
        limit: int | None = None,
        page_size: int = 50,
    ) -> Iterator[DublinCoreRecord]:
        check_text("query", query)
        limit = check_optional_int("limit", limit)
        page_size = check_int("page_size", page_size, maximum=50)
        return self._search_all(query, limit=limit, page_size=page_size)

    def _search_all(
        self, query: str, *, limit: int | None, page_size: int
    ) -> Iterator[DublinCoreRecord]:
        yielded = 0
        start_record = 1
        announced: int | None = None
        previous: set[str] = set()
        while True:
            requested = page_size if limit is None else min(page_size, limit - yielded)
            if requested <= 0:
                return
            page = self.search(query, start_record=start_record, maximum_records=requested)
            if announced is None:
                announced = page.total
            expected = announced if limit is None else min(limit, announced)
            if page.total != announced:
                raise GallicaIncompleteResultsError(
                    f"SRU total changed from {announced} to {page.total} during the traversal",
                    expected=expected,
                    received=yielded,
                )
            if not page.records:
                if yielded < expected:
                    raise GallicaIncompleteResultsError(
                        f"SRU announced {announced} records but stopped after {yielded}",
                        expected=expected,
                        received=yielded,
                    )
                return
            # A record of the previous page coming back means the pages overlap (or the
            # same page was served twice). Identical records within one page are kept:
            # the service returned them for distinct positions.
            keys = {repr(sorted(record.fields.items())) for record in page.records}
            if keys & previous:
                raise GallicaIncompleteResultsError(
                    f"SRU returned a record of the previous page (startRecord={start_record}); "
                    "pages overlap, so results would be duplicated or missing",
                    expected=expected,
                    received=yielded,
                )
            previous = keys
            for record in page.records:
                yield record
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            start_record += len(page.records)
            if start_record > announced:
                return

    @staticmethod
    def _ark_param(ark: str) -> str:
        return f"ark:/12148/{normalize_ark(ark)}"

    def _metadata(self, ark: str) -> DocumentMetadata:
        normalized = normalize_ark(ark)
        response = self._transport.get(
            self._routes.oai_record, params={"ark": self._ark_param(normalized)}, bucket="document"
        )
        return parse_oai_record(response.content, ark=normalized)

    def _pagination(self, ark: str) -> Pagination:
        response = self._transport.get(
            self._routes.pagination, params={"ark": self._ark_param(ark)}, bucket="document"
        )
        if _looks_like_html(response.content):
            raise GallicaResponseError("Pagination returned HTML instead of XML")
        return parse_pagination(response.content)

    def _page_count(self, ark: str) -> int:
        return self._pagination(ark).image_views

    def _toc(self, ark: str) -> TocDocument:
        response = self._transport.get(
            self._routes.toc, params={"ark": self._ark_param(ark)}, bucket="document"
        )
        return _validate_toc(response)

    def _iiif_manifest(self, ark: str) -> IIIFPresentationManifest:
        response = self._transport.get(
            f"{self._routes.iiif_presentation(normalize_ark(ark))}/manifest.json",
            bucket="iiif_manifest",
        )
        return _validate_iiif_manifest(response)

    def _text(self, ark: str, *, view: int | None = None) -> str:
        normalized = normalize_ark(ark)
        if view is None:
            url = self._routes.text_document(normalized)
            bucket = "text_document"
        else:
            if view < 1:
                raise ValueError("view must be >= 1")
            url = self._routes.text_view(normalized, view)
            bucket = "text_view"
        return _validate_text(self._transport.get(url, bucket=bucket))

    def _content_search(
        self,
        ark: str,
        query: str,
        *,
        page: int | None = None,
        start_result: int | None = None,
    ) -> ContentSearchResults:
        check_text("query", query)
        page = check_optional_int("page", page)
        start_result = check_optional_int("start_result", start_result)
        params = {"ark": self._ark_param(ark), "query": query}
        url = self._routes.content_search_occurrences
        if page is not None:
            params["page"] = str(page)
            url = self._routes.content_search_positions
        if start_result is not None:
            params["startResult"] = str(start_result)
        response = self._transport.get(url, params=params, bucket="document")
        return parse_content_search(response.content, fallback_query=query)

    def _alto(self, ark: str, view: int) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(
            self._routes.alto,
            params={"O": normalize_ark(ark), "E": "ALTO", "Deb": str(view)},
            bucket="alto",
        )
        return _validate_alto(response)

    def _iiif_alto(self, ark: str, view: int) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(
            f"{self._routes.iiif_presentation(normalize_ark(ark))}/f{view}/alto.xml",
            bucket="iiif_alto",
        )
        return _validate_alto(response)

    def _issues_root(self, ark: str, year: int | None) -> ET.Element:
        params = {"ark": f"{self._ark_param(ark)}/date"}
        if year is not None:
            params["date"] = str(year)
        response = self._transport.get(self._routes.issues, params=params, bucket="document")
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            raise GallicaResponseError("Issues response is not valid XML") from exc
        if _local_name(root.tag) not in {"issues", "results"}:
            raise GallicaResponseError(
                f"Issues response has unexpected root {_local_name(root.tag)!r}"
            )
        return root

    def _issue_years(self, ark: str) -> tuple[int, ...]:
        years: list[int] = []
        for element in self._issues_root(ark, None).iter():
            if _local_name(element.tag) != "year":
                continue
            try:
                years.append(int((element.text or "").strip()))
            except ValueError as exc:
                raise GallicaResponseError("Issues year is not an integer") from exc
        return tuple(sorted(set(years)))

    def _issues_for_year(self, ark: str, year: int) -> tuple[tuple[date, str], ...]:
        year = check_int("year", year, maximum=9999)
        key = (normalize_ark(ark), year)
        with self._issues_cache_lock:
            cached = self._issues_cache.get(key)
        if cached is not None:
            return cached
        issues: list[tuple[date, str]] = []
        seen: set[tuple[date, str]] = set()
        for element in self._issues_root(ark, year).iter():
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
                raise GallicaResponseError("Issues entry has an invalid ark or dayOfYear") from exc
            entry = (issue_date, normalized)
            if entry not in seen:
                issues.append(entry)
                seen.add(entry)
        result = tuple(issues)
        with self._issues_cache_lock:
            while len(self._issues_cache) >= _ISSUES_CACHE_SIZE:
                self._issues_cache.pop(next(iter(self._issues_cache)))
            self._issues_cache[key] = result
        return result

    def _issue_for_date(self, ark: str, when: date) -> str | None:
        when = check_date("when", when)
        matches = tuple(
            issue_ark
            for issue_date, issue_ark in self._issues_for_year(ark, when.year)
            if issue_date == when
        )
        if len(matches) > 1:
            raise GallicaError(
                f"{len(matches)} issues were published on {when.isoformat()}; "
                "use Periodical.issues_on() to get all of them"
            )
        return matches[0] if matches else None

    def _iiif_info(self, ark: str, view: int) -> IIIFImageInfo:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(
            f"{self._routes.iiif_image(normalize_ark(ark), view)}/info.json",
            bucket="iiif_info",
        )
        return _validate_iiif_info(response)

    def _image(
        self,
        ark: str,
        view: int,
        *,
        width: int = 1000,
        fmt: str = "jpg",
    ) -> bytes:
        view = check_int("view", view)
        width = check_int("width", width)
        if not isinstance(fmt, str):
            raise TypeError(f"fmt must be a string, not {type(fmt).__name__}")
        if not re.fullmatch(r"[A-Za-z0-9]+", fmt):
            raise ValueError("invalid IIIF image format")
        url = f"{self._routes.iiif_image(normalize_ark(ark), view)}/full/{width},/0/default.{fmt}"
        response = self._transport.get(url, bucket="iiif_image")
        return _validate_image(response)

    def _precomputed_image(self, ark: str, view: int, size: PrecomputedSize) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        if size not in PRECOMPUTED_SIZES:
            raise ValueError(f"size must be one of {', '.join(PRECOMPUTED_SIZES)}")
        response = self._transport.get(
            self._routes.precomputed_image(normalize_ark(ark), view, size),
            bucket="image_precomputed",
        )
        return _validate_image(response)
