from __future__ import annotations

from typing import TypedDict

from .agent import capabilities
from .evidence import CapabilityEvidence, EvidenceSpec, capability_evidence, evidence

REFERENCE_SCHEMA_VERSION = "2.0"
REFERENCE_ID = "gallica-sdk-reference"


class ServiceSpec(TypedDict):
    id: str
    name: str
    kind: str
    status: str
    base_url: str
    documentation: tuple[str, ...]
    notes: tuple[str, ...]


class CapabilityIndexSpec(TypedDict):
    id: str
    call: str


class ReferenceSpec(TypedDict):
    id: str
    schema_version: str
    purpose: str
    implementation: str
    authority: str
    capabilities_export: str
    operational_contracts_export: str
    services: tuple[ServiceSpec, ...]
    capability_index: tuple[CapabilityIndexSpec, ...]
    evidence: tuple[EvidenceSpec, ...]
    capability_evidence: tuple[CapabilityEvidence, ...]
    invariants: tuple[str, ...]


SERVICES: tuple[ServiceSpec, ...] = (
    {"id": "sru", "name": "Gallica SRU 1.2", "kind": "search", "status": "live-validated", "base_url": "https://openapi.bnf.fr/recherche/sru/gallica/1.0.0/sru", "documentation": ("https://api.bnf.fr/",), "notes": ("maximumRecords is capped at 50 by the SDK",)},
    {"id": "categories", "name": "Gallica Categories", "kind": "search-refinement", "status": "environment-limited", "base_url": "https://openapi.bnf.fr/recherche/sru/gallica/1.0.0/categories", "documentation": ("https://api.bnf.fr/fr/api-gallica-de-recherche",), "notes": ("accepts an SRU/CQL query through the SRU parameter", "returns JSON category values with approximate howMany counts when machine access is allowed", "at most 20 values are returned per category and some categories are not exhaustive", "API category names do not always match their CQL refinement fields", "public cold runners and external fetches returned HTML/403 on 2026-09-06; the SDK rejects that response instead of treating it as Categories JSON")},
    {"id": "oai-record", "name": "Gallica OAIRecord", "kind": "metadata", "status": "live-validated", "base_url": "https://openapi.bnf.fr/document/oaidc/gallica/1.0.0/OAIRecord", "documentation": ("https://api.bnf.fr/",), "notes": ("Dublin Core values may repeat",)},
    {"id": "pagination", "name": "Gallica Pagination", "kind": "structure", "status": "live-validated", "base_url": "https://openapi.bnf.fr/document/pagination/gallica/1.0.0/Pagination", "documentation": ("https://api.bnf.fr/fr/api-document-de-gallica",), "notes": ("returns navigation metadata plus per-view logical page labels", "nbVueImages is exposed as Pagination.image_views")},
    {"id": "toc", "name": "Gallica Toc", "kind": "structure", "status": "live-validated", "base_url": "https://openapi.bnf.fr/document/tdm/gallica/1.0.0/Toc", "documentation": ("https://api.bnf.fr/fr/api-document-de-gallica",), "notes": ("legacy digitizations may return HTML", "newer digitizations return TEI XML", "the SDK preserves the upstream representation instead of forcing a lossy common model")},
    {"id": "issues", "name": "Gallica Issues", "kind": "periodicals", "status": "live-validated", "base_url": "https://openapi.bnf.fr/date/periodique/gallica/1.0.0/Issues", "documentation": ("https://api.bnf.fr/",), "notes": ("dated issue resolution uses dayOfYear",)},
    {"id": "content-search", "name": "Gallica ContentSearch", "kind": "ocr-search", "status": "live-validated", "base_url": "https://openapi.bnf.fr/occurence/texte/gallica/1.0.0/ContentSearch", "documentation": ("https://api.bnf.fr/fr/api-document-de-gallica",), "notes": ("the service returns at most 10 items per response and startResult paginates further results", "with page supplied, p_width/p_height and altoidstring rectangles locate OCR matches in master-image coordinates")},
    {"id": "text", "name": "Gallica plain OCR text", "kind": "ocr", "status": "environment-limited", "base_url": "https://openapi.bnf.fr/texte/brut/gallica/1.0.0/ark:/12148/", "documentation": ("https://api.bnf.fr/fr/node/232", "https://api.bnf.fr/fr/api-document-de-gallica"), "notes": ("public quota documented as 5 requests/minute", "texteBrut legitimately returns an HTML representation containing OCR text", "public cold CI runners were redirected to Gallica's anti-bot challenge on 2026-09-05; the SDK detects and rejects that challenge")},
    {"id": "alto", "name": "Gallica ALTO", "kind": "ocr", "status": "live-validated", "base_url": "https://openapi.bnf.fr/texte/ocr/gallica/1.0.0/RequestDigitalElement", "documentation": ("https://api.bnf.fr/",), "notes": ("views are 1-based",)},
    {"id": "iiif-image", "name": "Gallica IIIF Image", "kind": "image", "status": "live-validated", "base_url": "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/", "documentation": ("https://api.bnf.fr/", "https://api.bnf.fr/fr/node/232"), "notes": ("1000px is the conservative SDK default", "width above 1000px is handled as high definition")},
    {"id": "iiif-presentation", "name": "Gallica IIIF Presentation", "kind": "structure", "status": "environment-limited", "base_url": "https://openapi.bnf.fr/presentation/iiif/gallica/1.0.0/presentation/v3/", "documentation": ("https://api.bnf.fr/fr/api-iiif-de-recuperation-des-images-de-gallica",), "notes": ("BnF technical documentation currently advertises IIIF Presentation version 2", "document manifests use /iiif/ark:/12148/{id}/manifest.json", "the SDK detects Presentation protocol version explicitly and preserves raw JSON", "public cold external access returned HTTP 403 on 2026-09-07; live evidence records that limitation instead of claiming operability")},
    {"id": "pdf", "name": "Gallica PDF representation", "kind": "document", "status": "not-supported", "base_url": "https://gallica.bnf.fr/ark:/12148/", "documentation": ("https://api.bnf.fr/fr/node/232",), "notes": ("historical automated URL forms returned HTML in public CI validation", "the SDK intentionally exposes no pdf() method")},
)


def programmable_reference() -> ReferenceSpec:
    return {
        "id": REFERENCE_ID,
        "schema_version": REFERENCE_SCHEMA_VERSION,
        "purpose": "Verified operational knowledge for humans, notebooks, pipelines and agents using public Gallica services.",
        "implementation": "gallica-sdk",
        "authority": "This project is an independent reference layer; BnF public documentation and live services remain authoritative.",
        "capabilities_export": "python scripts/export_capabilities.py",
        "operational_contracts_export": "python scripts/export_operational_contracts.py",
        "services": SERVICES,
        "capability_index": tuple({"id": spec["id"], "call": spec["call"]} for spec in capabilities()),
        "evidence": evidence(),
        "capability_evidence": capability_evidence(),
        "invariants": (
            "A network capability is not marked live-validated without a relevant public live test.",
            "Environment-limited services remain explicit when upstream access controls prevent reproducible cold-runner validation.",
            "Live-test evidence declarations are observation-free; run-specific provenance belongs to CI attestations.",
            "Every current attestation record carries an observation timestamp, tested commit, CI run, test outcome and service outcome.",
            "Evidence freshness is evaluated separately from service outcome and support status.",
            "Every service/evidence reference in capability_evidence must resolve in this manifest.",
            "Every public capability must have exactly one capability_evidence record.",
            "Operational contracts resolve canonical capabilities, services and evidence rather than duplicating them as independent truth.",
            "Raw upstream payloads remain available when the SDK exposes a structured model.",
            "Corpus page downloads never imply all pages; views must be explicit.",
            "Rate-limit behavior is centralized in the shared transport.",
            "The checked-in JSON reference must exactly match this canonical Python representation.",
        ),
    }
