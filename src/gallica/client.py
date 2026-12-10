from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Self, cast

import httpx

from ._cache import ExpiringCache
from ._checks import check_date, check_int, check_optional_int, check_text
from .agent import CapabilitySpec
from .agent import capabilities as capability_contracts
from .ark import normalize_ark
from .corpus import Corpus
from .document import Document
from .exceptions import (
    GallicaAmbiguousIssueError,
    GallicaError,
    GallicaHTTPError,
    GallicaIdentityError,
    GallicaNoOcrError,
    GallicaResponseError,
    GallicaServerError,
)
from .formats._json import load_json
from .formats.alto import AltoFormatError, AltoPage, read_alto
from .formats.iiif import IIIFCanvas, IIIFFormatError, Rights, read_canvas, read_rights
from .formats.image import IIIF_FORMATS, ImageFormat, ImageFormatError, read_image_header
from .formats.text import DecodedText, TextFormatError, decode_text
from .formats.toc import TeiToc, TocFormatError, read_tei_toc
from .geometry import (
    CoordinateSpace,
    Evidence,
    GeometryError,
    Region,
    tiles,
)
from .identity import (
    IdentityEvidence,
    IdentityStatus,
    alto_identity,
    content_search_identity,
    image_info_identity,
    issues_identity,
    manifest_identity,
    pagination_identity,
    record_identity,
    toc_identity,
    weakest,
)
from .models import (
    Categories,
    CategoryValue,
    ContentSearchResults,
    DocumentMetadata,
    IIIFImageInfo,
    IIIFPresentationManifest,
    Pagination,
    SearchRecord,
    SearchResults,
    TocDocument,
)
from .parsing import (
    fix_declared_encoding,
    oai_header_identifier,
    parse_content_search,
    parse_oai_record,
    parse_pagination,
    parse_sru,
    plain_text,
)
from .periodical import Issue, Periodical, date_precision
from .quotas import IIIF_MAX_SIDE
from .received import Fetched, fetched, now
from .routes import GATEWAY_URL, PRECOMPUTED_SIZES, PrecomputedSize, Routes, permalink
from .search import SearchWalk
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
        payload = load_json(response.content)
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


def _validate_alto(response: httpx.Response) -> AltoPage:
    _reject_html(response, service="ALTO")
    try:
        return read_alto(fix_declared_encoding(response.content))
    except AltoFormatError as exc:
        message = str(exc)
        if message.startswith("unexpected root"):
            message = f"has {message}"
        elif message == "not valid XML":
            message = "is not valid XML"
        raise GallicaResponseError(f"ALTO response {message}") from exc


def _canvas_ids(manifest: IIIFPresentationManifest) -> tuple[str, ...]:
    """Return the ``id`` of every canvas (``@id`` for v2)."""
    if manifest.version == "3":
        return tuple(canvas.id for canvas in manifest.canvases)
    if manifest.version != "2":
        return ()
    payload = json.loads(manifest.raw_json)
    canvases = [c for s in payload.get("sequences", []) for c in s.get("canvases", [])]
    return tuple(str(c.get("@id", "")) for c in canvases if isinstance(c, dict))


def _check_content_search_geometry(results: ContentSearchResults) -> None:
    """Scores must be finite and boxes inside their page when its size is given."""
    for item in results.items:
        if item.score is not None and not math.isfinite(item.score):
            raise GallicaResponseError("ContentSearch score is not a finite number")
        for match in item.matches:
            if min(match.hpos, match.vpos, match.width, match.height) < 0:
                raise GallicaResponseError(f"ContentSearch box {match.alto_id} has negative values")
            if item.page_width is not None and match.hpos + match.width > item.page_width:
                raise GallicaResponseError(f"ContentSearch box {match.alto_id} lies outside the page")
            if item.page_height is not None and match.vpos + match.height > item.page_height:
                raise GallicaResponseError(f"ContentSearch box {match.alto_id} lies outside the page")


def _validate_image(
    response: httpx.Response,
    *,
    service: str,
    expected_format: ImageFormat | None = None,
    requested_width: int | None = None,
    requested_height: int | None = None,
) -> bytes:
    """Return the image bytes once their own headers prove they are what was asked.

    The content type is not trusted: the signature, the header carrying the
    dimensions and the end of the stream are read (without decoding the image).
    For an IIIF ``w,`` or ``,h`` request, that side must be the one requested, unless
    the gateway scaled the image down to its published 1500 px per side.
    """
    content = response.content
    if not content:
        raise GallicaResponseError(f"{service} response is empty")
    _reject_html(response, service=service)
    try:
        header = read_image_header(content)
    except ImageFormatError as exc:
        content_type = response.headers.get("Content-Type", "") or "<missing>"
        raise GallicaResponseError(
            f"{service} response is not an image ({exc}; content type {content_type!r})"
        ) from exc
    if not header.complete:
        raise GallicaResponseError(f"{service} response is a truncated {header.format.upper()}")
    if expected_format is not None and header.format != expected_format:
        raise GallicaResponseError(
            f"{service} returned {header.format.upper()} instead of {expected_format.upper()}"
        )
    longest = max(header.width, header.height)
    for requested, obtained, side in (
        (requested_width, header.width, "wide"),
        (requested_height, header.height, "high"),
    ):
        if requested is None or abs(obtained - requested) <= 1:
            continue
        if obtained > requested or abs(longest - IIIF_MAX_SIDE) > 1:
            raise GallicaResponseError(
                f"{service} returned an image {obtained} px {side} instead of {requested}"
            )
    return content


def _validate_text(response: httpx.Response) -> DecodedText | None:
    """Decode a plain text body; ``None`` when it is empty (no OCR text)."""
    if not response.content:
        return None
    try:
        return decode_text(response.content, response.headers.get("Content-Type"))
    except TextFormatError as exc:
        raise GallicaResponseError(f"plain OCR text request did not return text: {exc}") from exc


def _looks_like_tei(content: bytes) -> bool:
    prefix = content.lstrip()[:4096]
    return re.search(br"<(?:[A-Za-z0-9_.-]+:)?TEI(?:\.2)?(?:\s|>)", prefix, re.IGNORECASE) is not None


def _decoded_xml(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def _validate_toc(response: httpx.Response) -> tuple[TocDocument, TeiToc | None]:
    if not response.content.strip():
        raise GallicaResponseError("Toc response is empty")
    if _looks_like_html(response.content):
        return TocDocument(format="html", raw=response.text, well_formed=None), None

    content = fix_declared_encoding(response.content)
    looks_tei = _looks_like_tei(content)
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, LookupError, ValueError) as exc:
        if looks_tei:
            return TocDocument(format="tei", raw=_decoded_xml(content), well_formed=False), None
        raise GallicaResponseError("Toc response is neither recognizable HTML nor TEI") from exc

    try:
        toc = read_tei_toc(root)
    except TocFormatError as exc:
        raise GallicaResponseError(f"Toc response: {exc}") from exc
    return TocDocument(
        format="tei",
        raw=_decoded_xml(content),
        well_formed=True,
        entries=toc.entries,
        unread_links=toc.unread_links,
    ), toc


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
        payload = load_json(response.content)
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
    canvases: tuple[IIIFCanvas, ...] = ()
    rights: Rights | None = None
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
            v2_canvases = sequence.get("canvases")
            if not isinstance(v2_canvases, list):
                raise GallicaResponseError(f"IIIF Presentation v2 sequence {index} lacks canvases")
            canvas_count += len(v2_canvases)
    elif version == "3":
        raw_identifier = manifest.get("id")
        if not isinstance(raw_identifier, str) or not raw_identifier:
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks a valid id")
        identifier = raw_identifier
        items = manifest.get("items")
        if not isinstance(items, list):
            raise GallicaResponseError("IIIF Presentation v3 manifest lacks an items array")
        try:
            canvases = tuple(read_canvas(index, item) for index, item in enumerate(items))
            rights = read_rights(manifest)
        except IIIFFormatError as exc:
            raise GallicaResponseError(f"IIIF Presentation v3 {exc}") from exc
        views = [canvas.view for canvas in canvases]
        if all(view is not None for view in views) and views != list(range(1, len(views) + 1)):
            raise GallicaResponseError("IIIF Presentation v3 canvases are not views 1, 2, 3… in order")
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
        canvases=canvases,
        rights=rights,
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
        payload = load_json(response.content)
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
_IMAGE_SPACES_CACHE_SIZE = 1024
#: How long the issues of a year and the size of an image are kept, in seconds.
_CACHE_LIFETIME = 600.0
#: Width of a whole view when none is given, in pixels.
DEFAULT_IMAGE_WIDTH = 1000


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
        strict: bool = False,
        application: str | None = None,
    ) -> None:
        if not isinstance(strict, bool):
            raise TypeError("strict must be a boolean")
        if transport is not None and application is not None:
            raise ValueError("pass application to the Transport you give, not to Gallica")
        self._routes = Routes(base_url)
        #: In strict mode, a response that should say which resource it describes and
        #: does not is refused (:class:`~gallica.GallicaIdentityError`).
        self.strict = strict
        self._transport = transport or Transport(application=application)
        self._issues_cache: ExpiringCache[tuple[str, int], tuple[Issue, ...]]
        self._issues_cache = ExpiringCache(_ISSUES_CACHE_SIZE, _CACHE_LIFETIME)
        self._image_spaces: ExpiringCache[tuple[str, int], CoordinateSpace]
        self._image_spaces = ExpiringCache(_IMAGE_SPACES_CACHE_SIZE, _CACHE_LIFETIME)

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

    def corpus(self, arks: Iterable[str | SearchRecord | Issue] | SearchResults) -> Corpus:
        """A resumable corpus of documents.

        ``arks`` is a list of ARKs, the issues of a periodical (:meth:`Periodical.issues`),
        a page of results (:meth:`search`) or a walk (:meth:`search_all`, which is
        consumed here). From a search, the query, its
        report and the records without a document on Gallica are kept with the corpus.
        """
        return Corpus(self, arks)

    def _policy(self) -> dict[str, object]:
        """How requests are sent, recorded with each run of a corpus."""
        # Not the User-Agent: it may name a person, and a corpus is made to be shared.
        return {"intervals": dict(self._transport.limiter.intervals)}

    def search(
        self,
        query: str,
        *,
        start_record: int = 1,
        maximum_records: int = 50,
        collapsing: bool = True,
    ) -> SearchResults:
        """One page of SRU results.

        ``collapsing`` groups some results under one record (the volumes of a set, the
        issues of a periodical), as Gallica does: ``total`` then counts groups, not
        documents, and ``total_uncollapsed`` the records without grouping. ``False``
        lists every record: choose it to count documents or to build a corpus.

        The query is sent as it is: sort with ``… sortby dc.date/sort.ascending``, and
        write values that come from elsewhere with :func:`gallica.cql_quote`.
        """
        check_text("query", query)
        start_record = check_int("start_record", start_record)
        maximum_records = check_int("maximum_records", maximum_records, maximum=50)
        if not isinstance(collapsing, bool):
            raise TypeError("collapsing must be a boolean")
        params = {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": query,
            "startRecord": str(start_record),
            "maximumRecords": str(maximum_records),
            "collapsing": "true" if collapsing else "false",
        }
        response = self._transport.get(self._routes.sru, params=params, bucket="search")
        results = parse_sru(response.content, fallback_query=query, start_record=start_record)
        if self.strict:
            for record in results:
                if record.problem:
                    raise GallicaIdentityError(
                        f"SRU record {record.position}: {record.problem} (strict mode)",
                        evidence=IdentityEvidence(IdentityStatus.CONTRADICTED, (record.problem,)),
                    )
        return results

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
        collapsing: bool = True,
        start_record: int = 1,
    ) -> SearchWalk:
        """Iterate over every record of an SRU query, page by page, lazily.

        The walk checks that the service keeps its word (same total, contiguous
        pages, no record twice, no early end) and raises
        :class:`GallicaIncompleteResultsError` otherwise. After the last page of an
        exhaustive walk the total is asked again; ``walk.report`` gives the outcome.

        After a failed request, going on with the same walk sends the page again.
        ``start_record`` takes up, in another process for instance, a walk whose report
        gave ``next_record``; the records before it are not checked against the new ones.
        """
        check_text("query", query)
        limit = check_optional_int("limit", limit)
        page_size = check_int("page_size", page_size, maximum=50)
        start_record = check_int("start_record", start_record)
        if not isinstance(collapsing, bool):
            raise TypeError("collapsing must be a boolean")

        def fetch(start_record: int, maximum_records: int) -> SearchResults:
            return self.search(
                query,
                start_record=start_record,
                maximum_records=maximum_records,
                collapsing=collapsing,
            )

        return SearchWalk(
            fetch,
            query=query,
            collapsing=collapsing,
            limit=limit,
            page_size=page_size,
            start_record=start_record,
        )

    @staticmethod
    def _ark_param(ark: str) -> str:
        return f"ark:/12148/{normalize_ark(ark)}"

    def _metadata(self, ark: str) -> DocumentMetadata:
        return self._fetch_metadata(ark).value

    def _fetch_metadata(self, ark: str) -> Fetched[DocumentMetadata]:
        normalized = normalize_ark(ark)
        response = self._transport.get(
            self._routes.oai_record, params={"ark": self._ark_param(normalized)}, bucket="document"
        )
        at = now()
        metadata = parse_oai_record(response.content, ark=normalized)
        evidence = record_identity(
            oai_header_identifier(response.content), metadata.record.gallica_arks, normalized
        )
        metadata = replace(metadata, identity=self._accept(evidence, f"OAIRecord of {normalized}"))
        return fetched(
            metadata, response, at=at, identity=metadata.identity, transformation="oai-record"
        )

    def _pagination(self, ark: str) -> Pagination:
        return self._fetch_pagination(ark).value

    def _fetch_pagination(self, ark: str) -> Fetched[Pagination]:
        response = self._transport.get(
            self._routes.pagination, params={"ark": self._ark_param(ark)}, bucket="document"
        )
        at = now()
        if _looks_like_html(response.content):
            raise GallicaResponseError("Pagination returned HTML instead of XML")
        pagination = parse_pagination(response.content)
        normalized = normalize_ark(ark)
        evidence = pagination_identity(pagination.digital_id, normalized)
        pagination = replace(
            pagination, identity=self._accept(evidence, f"Pagination of {normalized}")
        )
        return fetched(
            pagination, response, at=at, identity=pagination.identity, transformation="pagination"
        )

    def _page_count(self, ark: str) -> int:
        return self._pagination(ark).image_views

    def _toc(self, ark: str) -> TocDocument:
        response = self._transport.get(
            self._routes.toc, params={"ark": self._ark_param(ark)}, bucket="document"
        )
        document, toc = _validate_toc(response)
        if toc is None:
            return document
        normalized = normalize_ark(ark)
        evidence = toc_identity(toc.document_number, toc.target_numbers, normalized)
        return replace(document, identity=self._accept(evidence, f"Toc of {normalized}"))

    def _iiif_manifest(self, ark: str) -> IIIFPresentationManifest:
        return self._fetch_iiif_manifest(ark).value

    def _fetch_iiif_manifest(self, ark: str) -> Fetched[IIIFPresentationManifest]:
        response = self._transport.get(
            f"{self._routes.iiif_presentation(normalize_ark(ark))}/manifest.json",
            bucket="iiif_manifest",
        )
        at = now()
        manifest = _validate_iiif_manifest(response)
        normalized = normalize_ark(ark)
        evidence = manifest_identity(manifest.identifier, _canvas_ids(manifest), normalized)
        manifest = replace(manifest, identity=self._accept(evidence, f"manifest of {normalized}"))
        return fetched(
            manifest, response, at=at, identity=manifest.identity, transformation="iiif-manifest"
        )

    def _text(self, ark: str, *, view: int | None = None) -> str:
        return self._fetch_text(ark, view=view).value

    def _fetch_text(self, ark: str, *, view: int | None = None) -> Fetched[str]:
        normalized = normalize_ark(ark)
        if view is None:
            url = self._routes.text_document(normalized)
            bucket = "text_document"
        else:
            if view < 1:
                raise ValueError("view must be >= 1")
            url = self._routes.text_view(normalized, view)
            bucket = "text_view"
        response = self._transport.get(url, bucket=bucket)
        at = now()
        decoded = _validate_text(response)
        if decoded is None:
            return fetched("", response, at=at)
        return fetched(
            plain_text(decoded.text),
            response,
            at=at,
            transformation="plain-text",
            encoding=decoded.encoding,
            encoding_declared=decoded.declared,
        )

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
        results = parse_content_search(response.content, fallback_query=query)
        _check_content_search_geometry(results)
        if page is None or not results.items:
            return results  # nothing found: nothing to identify
        evidence = content_search_identity(tuple(item.page_id for item in results.items), page)
        what = f"ContentSearch of {normalize_ark(ark)} view {page}"
        return replace(results, identity=self._accept(evidence, what))

    def _alto(self, ark: str, view: int) -> AltoPage:
        return self._fetch_alto(ark, view).value

    def _fetch_alto(self, ark: str, view: int) -> Fetched[AltoPage]:
        if view < 1:
            raise ValueError("view must be >= 1")
        ark = normalize_ark(ark)
        try:
            response = self._transport.get(
                self._routes.alto,
                params={"O": ark, "E": "ALTO", "Deb": str(view)},
                bucket="alto",
            )
        except GallicaServerError as exc:
            # HTTP 500 is also how the service says that a document has no OCR
            # (observed, December 2026): the pagination tells the two apart.
            if exc.status_code == 500 and self._has_no_ocr(ark):
                raise GallicaNoOcrError(
                    f"{ark} has no OCR (Pagination: hasContent=false)",
                    status_code=500,
                    url=exc.url,
                    reference=exc.reference,
                    detail=exc.detail,
                ) from exc
            raise
        return self._checked_alto(response, ark, view)

    def _has_no_ocr(self, ark: str) -> bool:
        try:
            return self._pagination(ark).has_content is False
        except GallicaError:
            return False

    def _iiif_alto(self, ark: str, view: int) -> AltoPage:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(
            f"{self._routes.iiif_presentation(normalize_ark(ark))}/f{view}/alto.xml",
            bucket="iiif_alto",
        )
        return self._checked_alto(response, normalize_ark(ark), view).value

    def _checked_alto(self, response: httpx.Response, ark: str, view: int) -> Fetched[AltoPage]:
        at = now()
        page = _validate_alto(response)
        evidence = alto_identity(page.alto_id, page.file_name, page.page_id, ark, view)
        return fetched(
            page,
            response,
            at=at,
            identity=self._accept(evidence, f"ALTO of {ark} view {view}"),
            transformation=None if page.xml == response.content else "xml-declaration-utf-8",
        )

    def _issues_root(self, ark: str, year: int | None) -> ET.Element:
        params = {"ark": f"{self._ark_param(ark)}/date"}
        if year is not None:
            params["date"] = str(year)
        response = self._transport.get(self._routes.issues, params=params, bucket="document")
        try:
            root = ET.fromstring(response.content)
        except (ET.ParseError, LookupError, ValueError) as exc:
            raise GallicaResponseError("Issues response is not valid XML") from exc
        if _local_name(root.tag) not in {"issues", "results"}:
            raise GallicaResponseError(
                f"Issues response has unexpected root {_local_name(root.tag)!r}"
            )
        normalized = normalize_ark(ark)
        evidence = issues_identity(
            root.attrib.get("parentArk"), root.attrib.get("date"), normalized, year
        )
        self._accept(evidence, f"Issues of {normalized}" + ("" if year is None else f" for {year}"))
        return root

    def _issue_years(self, ark: str) -> tuple[tuple[int, ...], int | None]:
        """The years that have issues, and the total number of issues announced."""
        root = self._issues_root(ark, None)
        years: list[int] = []
        for element in root.iter():
            if _local_name(element.tag) != "year":
                continue
            try:
                years.append(int((element.text or "").strip()))
            except ValueError as exc:
                raise GallicaResponseError("Issues year is not an integer") from exc
        announced = root.attrib.get("totalIssues", "").strip()
        if announced and not announced.isdecimal():
            raise GallicaResponseError(f"Issues totalIssues is not a count: {announced!r}")
        return tuple(sorted(set(years))), int(announced) if announced else None

    def _issues_for_year(self, ark: str, year: int) -> tuple[Issue, ...]:
        year = check_int("year", year, maximum=9999)
        key = (normalize_ark(ark), year)
        cached = self._issues_cache.get(key)
        if cached is not None:
            return cached
        issues: dict[tuple[str, str], Issue] = {}
        for element in self._issues_root(ark, year).iter():
            if _local_name(element.tag) != "issue":
                continue
            issue = self._issue(element, year)
            issues.setdefault((issue.ark, issue.label), issue)
        result = tuple(issues.values())
        self._issues_cache.set(key, result)
        return result

    def _issue(self, element: ET.Element, year: int) -> Issue:
        try:
            ark = normalize_ark(element.attrib.get("ark", ""))
        except ValueError as exc:
            raise GallicaResponseError("Issues entry lacks a valid ark") from exc
        label = " ".join((element.text or "").split())
        raw_day = element.attrib.get("dayOfYear", "").strip()
        # Without a label, the day is all there is.
        precision = date_precision(label) if label else "day" if raw_day else "unknown"
        when: date | None = None
        if precision == "day":
            try:
                when = date(year, 1, 1) + timedelta(days=int(raw_day) - 1)
            except (ValueError, OverflowError) as exc:
                raise GallicaResponseError(f"Issues entry {ark} has an invalid dayOfYear") from exc
            if when.year != year:
                raise GallicaResponseError(f"Issues entry {ark}: dayOfYear outside {year}")
        return Issue(
            document=self.document(ark),
            ark=ark,
            label=label,
            year=year,
            date=when,
            precision=precision,
        )

    def _issue_for_date(self, ark: str, when: date) -> Issue | None:
        when = check_date("when", when)
        matches = [issue for issue in self._issues_for_year(ark, when.year) if issue.date == when]
        if len(matches) > 1:
            raise GallicaAmbiguousIssueError(
                f"{len(matches)} issues were published on {when.isoformat()}; "
                "use Periodical.issues_on() to get all of them",
                arks=tuple(issue.ark for issue in matches),
            )
        return matches[0] if matches else None

    def _iiif_info(self, ark: str, view: int) -> IIIFImageInfo:
        if view < 1:
            raise ValueError("view must be >= 1")
        response = self._transport.get(
            f"{self._routes.iiif_image(normalize_ark(ark), view)}/info.json",
            bucket="iiif_info",
        )
        info = _validate_iiif_info(response)
        normalized = normalize_ark(ark)
        evidence = image_info_identity(info.identifier, normalized, view)
        return replace(info, identity=self._accept(evidence, f"info.json of {normalized} view {view}"))

    def _evidence(self, ark: str, view: int, query: str) -> tuple[Evidence, ...]:
        """Locate ``query`` on one view: ContentSearch positions, then ``info.json``."""
        normalized = normalize_ark(ark)
        results = self._content_search(normalized, query, page=view)
        boxes = [(item, match) for item in results.items for match in item.matches]
        if not boxes:
            return ()
        info = self._iiif_info(normalized, view)
        image = CoordinateSpace(info.width, info.height)
        self._image_spaces.set((normalized, view), image)  # for Page.image(region=…)
        status = weakest(
            IdentityStatus.UNVERIFIABLE if evidence is None else evidence.status
            for evidence in (results.identity, info.identity)
        )
        retrieved_at = datetime.now(UTC).isoformat(timespec="seconds")
        found: list[Evidence] = []
        for item, match in boxes:
            if item.page_width is None or item.page_height is None:
                raise GallicaResponseError("ContentSearch gives boxes without the page size")
            try:
                page = CoordinateSpace(item.page_width, item.page_height)
                box = Region(match.hpos, match.vpos, match.width, match.height, page)
                region = box.scaled_to(image)
            except GeometryError as exc:
                raise GallicaResponseError(f"ContentSearch box {match.alto_id}: {exc}") from exc
            found.append(
                Evidence(
                    ark=normalized,
                    view=view,
                    region=region,
                    alto_id=match.alto_id,
                    query=query,
                    permalink=permalink(normalized, view),
                    image_url=(
                        f"{self._routes.iiif_image(normalized, view)}/{region.iiif_region}/"
                        f"{region.iiif_size}/0/default.jpg"
                    ),
                    canvas_target=(
                        f"{self._routes.iiif_presentation(normalized)}/f{view}/canvas"
                        f"#{region.fragment}"
                    ),
                    identity=status,
                    retrieved_at=retrieved_at,
                )
            )
        return tuple(found)

    def _accept(self, evidence: IdentityEvidence, what: str) -> IdentityEvidence:
        """Refuse a contradicted identity, and an unverifiable one in strict mode."""
        signals = ", ".join(evidence.signals) or "no identifier"
        if evidence.status is IdentityStatus.CONTRADICTED:
            raise GallicaIdentityError(
                f"{what}: the response is about another resource ({signals})", evidence=evidence
            )
        if evidence.status is IdentityStatus.UNVERIFIABLE and self.strict:
            raise GallicaIdentityError(
                f"{what}: the response does not say which resource it describes (strict mode)",
                evidence=evidence,
            )
        return evidence

    def _image_space(self, ark: str, view: int) -> CoordinateSpace:
        """Size of the view's full image. Kept a few minutes: cutting a page into regions
        would otherwise ask for it before each one."""
        key = (ark, view)
        space = self._image_spaces.get(key)
        if space is None:
            info = self._iiif_info(ark, view)
            space = CoordinateSpace(info.width, info.height)
            self._image_spaces.set(key, space)
        return space

    def _tiles(self, ark: str, view: int) -> tuple[Region, ...]:
        return tiles(self._image_space(normalize_ark(ark), check_int("view", view)))

    def _fetch_image(
        self,
        ark: str,
        view: int,
        *,
        region: Region | None = None,
        width: int | None = None,
        height: int | None = None,
        fmt: str = "jpg",
    ) -> Fetched[bytes]:
        ark, view = normalize_ark(ark), check_int("view", view)
        width, height = check_optional_int("width", width), check_optional_int("height", height)
        if width is not None and height is not None:
            raise ValueError("give width or height, not both: the image would be distorted")
        if not isinstance(fmt, str):
            raise TypeError(f"fmt must be a string, not {type(fmt).__name__}")
        if fmt not in IIIF_FORMATS:
            raise ValueError(f"fmt must be one of {', '.join(IIIF_FORMATS)}")
        area = "full"
        if region is not None:
            if not isinstance(region, Region):
                raise TypeError(f"region must be a Region, not {type(region).__name__}")
            region = region.scaled_to(self._image_space(ark, view))
            area = region.iiif_region
            _, _, native_width, native_height = region.pixel_box()
            if width is not None:
                width = min(width, native_width)
            elif height is not None:
                height = min(height, native_height)
            else:
                width = int(region.iiif_size.rstrip(","))
        elif width is None and height is None:
            width = DEFAULT_IMAGE_WIDTH

        def get() -> httpx.Response:
            size = f"{width}," if width is not None else f",{height}"
            url = f"{self._routes.iiif_image(ark, view)}/{area}/{size}/0/default.{fmt}"
            return self._transport.get(url, bucket="iiif_image")

        try:
            response = get()
        except GallicaHTTPError as exc:
            # The gateway never enlarges: HTTP 400, "w must not be greater than the width
            # of the extracted region" (observed, December 2026).
            if exc.status_code != 400 or region is not None:
                raise
            native = self._iiif_info(ark, view)
            if width is not None and native.width < width:
                width = native.width
            elif height is not None and native.height < height:
                height = native.height
            else:
                raise
            response = get()
        at = now()
        content = _validate_image(
            response,
            service="IIIF image",
            expected_format=IIIF_FORMATS[fmt],
            requested_width=width,
            requested_height=height,
        )
        return fetched(content, response, at=at)

    def _precomputed_image(self, ark: str, view: int, size: PrecomputedSize) -> bytes:
        if view < 1:
            raise ValueError("view must be >= 1")
        if size not in PRECOMPUTED_SIZES:
            raise ValueError(f"size must be one of {', '.join(PRECOMPUTED_SIZES)}")
        response = self._transport.get(
            self._routes.precomputed_image(normalize_ark(ark), view, size),
            bucket="image_precomputed",
        )
        return _validate_image(response, service="precomputed image")
