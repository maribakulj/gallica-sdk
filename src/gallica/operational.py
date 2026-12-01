from __future__ import annotations

from typing import TypedDict

from .agent import CapabilitySpec, capabilities
from .evidence import (
    EvidenceAttestation,
    EvidenceFreshness,
    EvidenceSpec,
    capability_evidence,
    evidence,
    evidence_freshness,
)
from .reference import SERVICES, ServiceSpec


class OperationalSemantics(TypedDict):
    source_media_type: str | None
    output_semantics: str
    errors: tuple[str, ...]


class OperationalContract(TypedDict):
    id: str
    call: str
    description: str
    parameters: tuple[dict[str, object], ...]
    returns: str
    constraints: tuple[str, ...]
    source_media_type: str | None
    output_semantics: str
    errors: tuple[str, ...]
    services: tuple[ServiceSpec, ...]
    evidence: tuple[EvidenceSpec, ...]
    freshness: tuple[EvidenceFreshness, ...]
    example: EvidenceSpec | None


_SEMANTICS: dict[str, OperationalSemantics] = {
    "document": {"source_media_type": None, "output_semantics": "Local normalized Document handle; no network request is made.", "errors": ("Invalid, empty or qualified ARK input raises ValueError during normalization.",)},
    "periodical": {"source_media_type": None, "output_semantics": "Local Periodical handle; network access occurs only on issue resolution.", "errors": ("Invalid or empty ARK input raises ValueError during normalization.",)},
    "corpus": {"source_media_type": None, "output_semantics": "Ordered, normalized and deduplicated Corpus handle; no network request is made.", "errors": ("Invalid or qualified ARK input raises ValueError during corpus construction.",)},
    "search": {"source_media_type": "application/xml", "output_semantics": "One SRU page parsed into SearchResults while preserving raw_xml.", "errors": ("maximum_records outside 1..50 raises ValueError before the request.", "Unrecoverable HTTP responses propagate as httpx HTTP errors after bounded retries.")},
    "categories": {"source_media_type": "application/json", "output_semantics": "Typed Categories aggregation for an SRU/CQL query. CategoryValue preserves the service category, clean refinement value, optional display label and approximate howMany count; raw_json preserves the upstream response.", "errors": ("Empty queries raise ValueError before the request.", "HTML, malformed JSON, non-array payloads or malformed category entries raise GallicaResponseError.", "Counts are not promoted to exact result totals because Gallica documents howMany as approximate.")},
    "search_all": {"source_media_type": "application/xml", "output_semantics": "Lazy iterator of DublinCoreRecord values fetched one SRU page at a time.", "errors": ("page_size outside 1..50 or a non-positive limit raises ValueError.", "Network failures may occur during iteration because pages are fetched lazily.")},
    "document_metadata": {"source_media_type": "application/xml", "output_semantics": "DocumentMetadata with repeatable Dublin Core fields, Gallica technical fields and raw_xml.", "errors": ("Unrecoverable HTTP or malformed XML failures propagate to the caller.",)},
    "document_pagination": {"source_media_type": "application/xml", "output_semantics": "Complete Pagination model with navigation flags, image/audio counts, logical page labels, optional legends and raw_xml.", "errors": ("Malformed XML, invalid booleans or integer fields, missing structure, invalid nbVueImages or invalid page orders raise GallicaResponseError.",)},
    "document_page_count": {"source_media_type": "application/xml", "output_semantics": "Integer image-view count projected from Pagination.image_views.", "errors": ("Pagination parsing failures propagate rather than returning a guessed count.",)},
    "document_view": {"source_media_type": None, "output_semantics": "Local Page handle for a 1-based digital view; no request is made.", "errors": ("Non-positive or non-integer view orders raise ValueError.",)},
    "document_views": {"source_media_type": "application/xml", "output_semantics": "Handles for explicit Pagination view orders, in response order. The service evidence concerns Pagination, not completeness of enumeration.", "errors": ("Malformed or duplicate view orders raise GallicaResponseError.",)},
    "document_toc": {"source_media_type": "text/html or application/xml", "output_semantics": "TocDocument preserving the upstream representation as legacy HTML or TEI. well_formed is None for HTML, True for parseable TEI and False for recognizable TEI that the public service returns malformed.", "errors": ("Empty payloads, unrecognized malformed payloads or well-formed XML with an unexpected root raise GallicaResponseError.",)},
    "document_iiif_manifest": {"source_media_type": "application/json", "output_semantics": "IIIFPresentationManifest with explicit Presentation version, identifier, contexts, canvas count and raw_json. Version 2 and version 3 structures are validated separately and are not normalized into one another.", "errors": ("HTML, malformed JSON or non-object payloads raise GallicaResponseError.", "Conflicting v2/v3 contexts or structures raise GallicaResponseError.", "Unrecognizable manifests, incompatible declared types and canvases without valid identifiers/types raise GallicaResponseError.", "Unrecoverable HTTP errors propagate after bounded retries.")},
    "document_text": {"source_media_type": "text/html or text", "output_semantics": "OCR text representation for the document; legitimate texteBrut HTML is preserved while anti-bot challenge responses are rejected.", "errors": ("Unrecoverable HTTP errors propagate after throttling and bounded retries.", "Anti-bot challenge responses raise GallicaResponseError instead of being returned as OCR.")},
    "content_search": {"source_media_type": "application/xml", "output_semantics": "One typed ContentSearchResults page. Without page it exposes highlighted page excerpts; with page it also exposes master-image dimensions and every OCR word rectangle returned in altoidstring elements. raw_xml is preserved.", "errors": ("page and start_result must be positive when supplied.", "Invalid countResults, dimensions or OCR rectangle coordinates raise GallicaResponseError.", "Unrecoverable HTTP or malformed XML failures propagate to the caller.")},
    "content_search_all": {"source_media_type": "application/xml", "output_semantics": "Lazy iterator over ContentSearchItem values, advancing startResult across the service's fixed 10-item response pages and stopping at the optional limit.", "errors": ("page and limit must be positive when supplied.", "Network or parsing failures can occur during iteration because result pages are fetched lazily.")},
    "page_text": {"source_media_type": "text/html or text", "output_semantics": "OCR text representation for exactly one 1-based view.", "errors": ("Invalid page/view values are rejected; HTTP failures propagate after retries.", "Anti-bot challenge responses raise GallicaResponseError.")},
    "page_alto": {"source_media_type": "application/xml", "output_semantics": "Raw ALTO XML bytes for one 1-based view; the SDK does not impose an incomplete ALTO object model.", "errors": ("Invalid view values are rejected; HTTP failures propagate after retries.", "HTML, malformed XML, a non-ALTO root or missing Layout/Page raises GallicaResponseError.")},
    "page_iiif_info": {"source_media_type": "application/json", "output_semantics": "IIIFImageInfo with explicit Image API version, identifier, contexts, protocol, advertised profile URIs, positive dimensions and raw_json.", "errors": ("HTTP failures, HTML, invalid JSON or non-object payloads raise instead of producing a partial model.", "Non-positive dimensions, invalid protocol/profile structures or conflicting v2/v3 indicators raise GallicaResponseError.", "When a version is advertised, the corresponding v2 @id or v3 id is required.")},
    "page_image": {"source_media_type": "image/*", "output_semantics": "Raw image bytes for one IIIF Image request using the requested width and format; signature-level checks do not guarantee complete image decoding.", "errors": ("Width below 1 or unsupported format (recognized formats: JPEG, PNG, GIF, TIFF, WebP, JP2, BMP) raises ValueError before the request.", "Unrecoverable HTTP errors propagate after the appropriate standard or HD rate bucket.", "HTML, empty payloads, unrecognized image signatures or disagreement between signature, requested format and declared image media type raise GallicaResponseError.")},
    "periodical_issue": {"source_media_type": "application/xml", "output_semantics": "Document handle for a unique exact dated issue, or None when Issues resolves no matching issue.", "errors": ("Network or malformed entry failures propagate; multiple distinct matching issues raise GallicaResponseError rather than selecting one silently.",)},
    "periodical_issues": {"source_media_type": "application/xml", "output_semantics": "Distinct reported date and Document pairs. Live evidence covers the underlying dated Issues service, not exhaustive yearly holdings.", "errors": ("Invalid year raises ValueError; malformed entries or HTTP failures propagate.",)},
    "periodical_issues_on": {"source_media_type": "application/xml", "output_semantics": "All distinct matching Document handles reported in the year response; empty tuple for no match. Live evidence covers the underlying dated Issues service.", "errors": ("Malformed entries or HTTP failures propagate.",)},
    "corpus_fetch": {"source_media_type": "multiple", "output_semantics": "CorpusReport plus atomic files, width-specific image paths, per-artifact journal events and per-document manifest summaries with request fingerprints, checksums, source request URLs, recording timestamps, representation/transformation metadata and structured failures. Metadata JSON preserves decoded source XML; historical provenance can remain unknown.", "errors": ("At least one artifact must be requested.", "ALTO/images require explicit positive views and image_width must be positive.", "Ordinary per-artifact failures are captured in CorpusReport and do not stop independent artifacts or later ARKs.", "System-level interruptions, local storage errors and journal/lock failures propagate.")},
}


def _parameter_dicts(spec: CapabilitySpec) -> tuple[dict[str, object], ...]:
    return tuple(dict(parameter) for parameter in spec["parameters"])


def operational_contracts(*, attestation: EvidenceAttestation | None = None) -> tuple[OperationalContract, ...]:
    services_by_id = {service["id"]: service for service in SERVICES}
    evidence_by_id = {item["id"]: item for item in evidence()}
    freshness_by_id = {item["id"]: item for item in evidence_freshness(attestation=attestation)}
    links_by_capability = {item["capability"]: item for item in capability_evidence()}
    result: list[OperationalContract] = []
    for spec in capabilities():
        capability_id = spec["id"]
        semantics = _SEMANTICS[capability_id]
        links = links_by_capability[capability_id]
        linked_evidence = tuple(evidence_by_id[item_id] for item_id in links["evidence"])
        linked_freshness = tuple(freshness_by_id[item_id] for item_id in links["evidence"] if item_id in freshness_by_id)
        example_id = links["example"]
        example = evidence_by_id[example_id] if example_id is not None else None
        result.append({"id": capability_id, "call": spec["call"], "description": spec["description"], "parameters": _parameter_dicts(spec), "returns": spec["returns"], "constraints": spec["constraints"], "source_media_type": semantics["source_media_type"], "output_semantics": semantics["output_semantics"], "errors": semantics["errors"], "services": tuple(services_by_id[item_id] for item_id in links["services"]), "evidence": linked_evidence, "freshness": linked_freshness, "example": example})
    return tuple(result)


def operational_contract(capability_id: str, *, attestation: EvidenceAttestation | None = None) -> OperationalContract:
    for contract in operational_contracts(attestation=attestation):
        if contract["id"] == capability_id:
            return contract
    raise KeyError(f"unknown capability: {capability_id}")
