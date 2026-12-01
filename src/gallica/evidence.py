from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NotRequired, TypedDict

from ._version import __version__


class EvidenceSpec(TypedDict, total=False):
    id: str
    kind: str
    status: str
    target: str
    description: str
    freshness_days: int
    confidence: str
    scope: str


class LiveEvidenceObservation(TypedDict):
    evidence_id: str
    service_outcome: str
    observed_at: str
    detail: NotRequired[str]


class EvidenceAttestationRecord(TypedDict):
    evidence_id: str
    test_outcome: str
    service_outcome: str
    observed_at: str
    commit: str
    run_url: str
    confidence: str
    detail: NotRequired[str]
    scope: NotRequired[str]


class EvidenceAttestation(TypedDict):
    schema_version: str
    generated_at: str
    commit: str
    run_url: str
    records: tuple[EvidenceAttestationRecord, ...]
    sdk_version: NotRequired[str]
    evidence_contract_version: NotRequired[int]


class CapabilityEvidence(TypedDict):
    capability: str
    services: tuple[str, ...]
    evidence: tuple[str, ...]
    example: str | None


class EvidenceFreshness(TypedDict):
    id: str
    state: str
    age_days: int | None
    observed_at: str | None
    confidence: str | None
    test_outcome: str | None
    service_outcome: str | None
    applicability: NotRequired[str]


# Increment when evidence targets, scope or interpretation change incompatibly.
_EVIDENCE_CONTRACT_VERSION = 2
_LEGACY_AGGREGATE_IDS = frozenset({"live.vertical_slice", "live.document_access"})
_LIVE_EVIDENCE_ENV = "GALLICA_LIVE_EVIDENCE_PATH"
_SERVICE_OUTCOMES = frozenset({"operational", "environment-limited"})
_TEST_OUTCOMES = frozenset({"passed", "failed"})
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


EVIDENCE: tuple[EvidenceSpec, ...] = (
    {"id": "live.sru_search", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_sru_search", "description": "SRU search live validation.", "scope": "CQL gallica all Verdun; maximumRecords=1", "freshness_days": 14, "confidence": "high"},
    {"id": "live.pagination", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_pagination", "description": "Pagination structure and count live validation.", "scope": "bpt6k5738219s; reported structure and view labels", "freshness_days": 14, "confidence": "high"},
    {"id": "live.toc", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_toc", "description": "TOC representation live validation.", "scope": "bpt6k97540464; TEI", "freshness_days": 14, "confidence": "high"},
    {"id": "live.oai_record", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_oai_record", "description": "OAIRecord metadata live validation.", "scope": "bpt6k5738219s; Dublin Core identifiers", "freshness_days": 14, "confidence": "high"},
    {"id": "live.alto", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_alto", "description": "ALTO XML live validation.", "scope": "bpt6k5619759j; view 3", "freshness_days": 14, "confidence": "high"},
    {"id": "live.iiif_info", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_iiif_info", "description": "IIIF Image information live validation.", "scope": "btv1b53066668g; view 1; info.json", "freshness_days": 14, "confidence": "high"},
    {"id": "live.iiif_image", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_iiif_image", "description": "IIIF Image bytes live validation.", "scope": "btv1b53066668g; view 1; width 1000; JPEG", "freshness_days": 14, "confidence": "high"},
    {"id": "live.content_search", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_content_search", "description": "ContentSearch excerpts live validation.", "scope": "bpt6k5460422k; hugo; startResult=1", "freshness_days": 14, "confidence": "high"},
    {"id": "live.content_geometry", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_content_geometry", "description": "ContentSearch geometry live validation.", "scope": "bpt6k5460422k; hugo; view 173", "freshness_days": 14, "confidence": "high"},
    {"id": "live.content_pagination", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_content_pagination", "description": "ContentSearch iteration live validation.", "scope": "bpt6k5460422k; hugo; limit 3", "freshness_days": 14, "confidence": "high"},
    {"id": "live.issues", "kind": "live-test", "status": "declared", "target": "tests/test_live.py::test_public_gallica_issues", "description": "Dated Issues resolution live validation.", "scope": "cb32798952c; 1937-03-25; unique issue fixture", "freshness_days": 14, "confidence": "high"},
    {"id": "live.text_access", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live.py::test_public_gallica_text_access", "description": "Public validation for plain OCR texteBrut behavior, including explicit anti-bot challenge detection when cold runners are blocked.", "scope": "bpt6k5460422k; document OCR and view 1; detected denial is environment-limited", "freshness_days": 14, "confidence": "high"},
    {"id": "live.corpus_document", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live.py::test_public_gallica_corpus_v1", "description": "Public corpus validation for metadata artifacts, provenance-aware resume and manifest stability.", "scope": "bpt6k5460422k; metadata JSON and checksum resume", "freshness_days": 14, "confidence": "high"},
    {"id": "live.corpus_pages", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live.py::test_public_gallica_corpus_page_artifacts", "description": "Public corpus validation for ALTO/image page artifacts and resume behavior.", "scope": "bpt6k5619759j; view 3; ALTO and JPEG width 800; checksum resume", "freshness_days": 14, "confidence": "high"},
    {"id": "live.search_pagination", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live_usability.py::test_public_search_all_paginates_and_exposes_arks", "description": "Public validation for lazy SRU pagination and search-result ARK handoff to Corpus.", "scope": "CQL gallica all Verdun; limit 3; page_size 2; ARK corpus handoff", "freshness_days": 14, "confidence": "high"},
    {"id": "live.search_categories", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live_usability.py::test_public_categories_exposes_search_refinements", "description": "Public validation for Categories search refinements, approximate counts and API-category to CQL-field mappings.", "scope": "CQL gallica all Verdun; language and typedoc categories", "freshness_days": 14, "confidence": "high"},
    {"id": "live.iiif_presentation", "kind": "live-test", "status": "passing-in-ci", "target": "tests/test_live_usability.py::test_public_iiif_presentation_manifest", "description": "Public validation for IIIF Presentation manifest access and explicit protocol-version detection.", "scope": "btv1b550076223; document manifest; protocol detection", "freshness_days": 14, "confidence": "high"},
    {"id": "example.search_to_corpus", "kind": "example", "status": "checked-in", "target": "examples/search_to_corpus.py", "description": "Minimal search-to-corpus workflow intended for humans and coding agents.", "confidence": "reference"},
)


CAPABILITY_EVIDENCE: tuple[CapabilityEvidence, ...] = (
    {"capability": "document", "services": (), "evidence": (), "example": None},
    {"capability": "periodical", "services": (), "evidence": (), "example": None},
    {"capability": "corpus", "services": (), "evidence": ("live.search_pagination",), "example": "example.search_to_corpus"},
    {"capability": "search", "services": ("sru",), "evidence": ("live.sru_search",), "example": "example.search_to_corpus"},
    {"capability": "categories", "services": ("categories",), "evidence": ("live.search_categories",), "example": None},
    {"capability": "search_all", "services": ("sru",), "evidence": ("live.search_pagination",), "example": "example.search_to_corpus"},
    {"capability": "document_metadata", "services": ("oai-record",), "evidence": ("live.oai_record",), "example": None},
    {"capability": "document_pagination", "services": ("pagination",), "evidence": ("live.pagination",), "example": None},
    {"capability": "document_page_count", "services": ("pagination",), "evidence": ("live.pagination",), "example": None},
    {"capability": "document_view", "services": (), "evidence": (), "example": None},
    {"capability": "document_views", "services": ("pagination",), "evidence": ("live.pagination",), "example": None},
    {"capability": "document_toc", "services": ("toc",), "evidence": ("live.toc",), "example": None},
    {"capability": "document_iiif_manifest", "services": ("iiif-presentation",), "evidence": ("live.iiif_presentation",), "example": None},
    {"capability": "document_text", "services": ("text",), "evidence": ("live.text_access",), "example": None},
    {"capability": "content_search", "services": ("content-search",), "evidence": ("live.content_search", "live.content_geometry",), "example": None},
    {"capability": "content_search_all", "services": ("content-search",), "evidence": ("live.content_pagination",), "example": None},
    {"capability": "page_text", "services": ("text",), "evidence": ("live.text_access",), "example": None},
    {"capability": "page_alto", "services": ("alto",), "evidence": ("live.alto",), "example": None},
    {"capability": "page_iiif_info", "services": ("iiif-image",), "evidence": ("live.iiif_info",), "example": None},
    {"capability": "page_image", "services": ("iiif-image",), "evidence": ("live.iiif_image",), "example": None},
    {"capability": "periodical_issue", "services": ("issues",), "evidence": ("live.issues",), "example": None},
    {"capability": "periodical_issues", "services": ("issues",), "evidence": ("live.issues",), "example": None},
    {"capability": "periodical_issues_on", "services": ("issues",), "evidence": ("live.issues",), "example": None},
    {"capability": "corpus_fetch", "services": ("oai-record", "text", "alto", "iiif-image"), "evidence": ("live.corpus_document", "live.corpus_pages", "live.text_access"), "example": "example.search_to_corpus"},
)


def evidence() -> tuple[EvidenceSpec, ...]:
    return EVIDENCE


def capability_evidence() -> tuple[CapabilityEvidence, ...]:
    return CAPABILITY_EVIDENCE


def _declared_live_evidence() -> dict[str, EvidenceSpec]:
    return {item["id"]: item for item in EVIDENCE if item["kind"] == "live-test"}


def _validate_commit(commit: str) -> None:
    if len(commit) != 40 or any(character not in _HEX_DIGITS for character in commit):
        raise ValueError("commit must be a full 40-character hexadecimal SHA")


def _validate_run_url(run_url: str) -> None:
    if not run_url.startswith("https://"):
        raise ValueError("run_url must be an https URL")


def _validate_timestamp(value: str, *, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError("timezone required")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a timezone-aware ISO 8601 timestamp") from exc


def record_live_evidence(
    evidence_id: str,
    *,
    service_outcome: str,
    detail: str | None = None,
    observed_at: str | None = None,
    path: str | Path | None = None,
) -> None:
    declared = _declared_live_evidence()
    if evidence_id not in declared:
        raise KeyError(f"unknown live evidence id: {evidence_id}")
    if service_outcome not in _SERVICE_OUTCOMES:
        allowed = ", ".join(sorted(_SERVICE_OUTCOMES))
        raise ValueError(f"service_outcome must be one of: {allowed}")

    target = Path(path) if path is not None else None
    if target is None:
        env_path = os.environ.get(_LIVE_EVIDENCE_ENV)
        if not env_path:
            return
        target = Path(env_path)

    timestamp = observed_at or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    _validate_timestamp(timestamp, field="observed_at")
    record: LiveEvidenceObservation = {
        "evidence_id": evidence_id,
        "service_outcome": service_outcome,
        "observed_at": timestamp,
    }
    if detail:
        record["detail"] = detail

    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def load_live_evidence_observations(path: str | Path) -> tuple[LiveEvidenceObservation, ...]:
    records: list[LiveEvidenceObservation] = []
    seen: set[str] = set()
    declared = _declared_live_evidence()
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        if not isinstance(raw, dict):
            raise TypeError(f"live evidence line {line_number} must be an object")
        evidence_id = str(raw["evidence_id"])
        if evidence_id in seen:
            raise ValueError(f"duplicate live evidence observation: {evidence_id}")
        if evidence_id not in declared:
            raise ValueError(f"undeclared live evidence observation: {evidence_id}")
        service_outcome = str(raw["service_outcome"])
        if service_outcome not in _SERVICE_OUTCOMES:
            raise ValueError(f"invalid service_outcome for {evidence_id}: {service_outcome}")
        observed_at = str(raw["observed_at"])
        _validate_timestamp(observed_at, field=f"observed_at for {evidence_id}")
        record: LiveEvidenceObservation = {
            "evidence_id": evidence_id,
            "service_outcome": service_outcome,
            "observed_at": observed_at,
        }
        detail = raw.get("detail")
        if detail is not None:
            record["detail"] = str(detail)
        records.append(record)
        seen.add(evidence_id)
    return tuple(records)


def build_evidence_attestation(
    *,
    commit: str,
    run_url: str,
    observations: tuple[LiveEvidenceObservation, ...],
    generated_at: str | None = None,
) -> EvidenceAttestation:
    _validate_commit(commit)
    _validate_run_url(run_url)

    declared = _declared_live_evidence()
    observed: dict[str, LiveEvidenceObservation] = {}
    for observation in observations:
        evidence_id = observation["evidence_id"]
        if evidence_id in observed:
            raise ValueError(f"duplicate live evidence observation: {evidence_id}")
        if evidence_id not in declared:
            raise ValueError(f"undeclared live evidence observation: {evidence_id}")
        service_outcome = observation["service_outcome"]
        if service_outcome not in _SERVICE_OUTCOMES:
            raise ValueError(f"invalid service_outcome for {evidence_id}: {service_outcome}")
        _validate_timestamp(observation["observed_at"], field=f"observed_at for {evidence_id}")
        observed[evidence_id] = observation

    missing = set(declared) - set(observed)
    if missing:
        raise ValueError(f"missing live evidence observations: {', '.join(sorted(missing))}")

    timestamp = generated_at or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    generated = _validate_timestamp(timestamp, field="generated_at")
    records: list[EvidenceAttestationRecord] = []
    for item in EVIDENCE:
        if item["kind"] != "live-test":
            continue
        observation = observed[item["id"]]
        if _validate_timestamp(observation["observed_at"], field="observed_at") > generated:
            raise ValueError("observation timestamp is after attestation generation")
        record: EvidenceAttestationRecord = {
            "evidence_id": item["id"],
            "test_outcome": "passed",
            "service_outcome": observation["service_outcome"],
            "observed_at": observation["observed_at"],
            "commit": commit,
            "run_url": run_url,
            "confidence": item.get("confidence", "high"),
        }
        if "scope" in item:
            record["scope"] = item["scope"]
        detail = observation.get("detail")
        if detail:
            record["detail"] = detail
        records.append(record)
    return {
        "schema_version": "3.0",
        "sdk_version": __version__,
        "evidence_contract_version": _EVIDENCE_CONTRACT_VERSION,
        "generated_at": timestamp,
        "commit": commit,
        "run_url": run_url,
        "records": tuple(records),
    }


def load_evidence_attestation(path: str | Path) -> EvidenceAttestation:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("attestation must be an object")
    schema_version = str(payload.get("schema_version", ""))
    if schema_version not in {"1.0", "2.0", "3.0"}:
        raise ValueError("unsupported evidence attestation schema")

    generated_at = str(payload["generated_at"])
    commit = str(payload["commit"])
    run_url = str(payload["run_url"])
    generated = _validate_timestamp(generated_at, field="generated_at")
    _validate_commit(commit)
    _validate_run_url(run_url)

    records_raw = payload.get("records")
    if not isinstance(records_raw, list):
        raise TypeError("attestation records must be a list")
    records: list[EvidenceAttestationRecord] = []
    seen: set[str] = set()
    declared = _declared_live_evidence()
    for raw in records_raw:
        if not isinstance(raw, dict):
            raise TypeError("attestation record must be an object")
        evidence_id = str(raw["evidence_id"])
        if evidence_id in seen:
            raise ValueError(f"duplicate attestation record: {evidence_id}")
        if evidence_id not in declared:
            legacy = schema_version in {"1.0", "2.0"} or payload.get("evidence_contract_version") == 1
            if not (legacy and evidence_id in _LEGACY_AGGREGATE_IDS):
                raise ValueError(f"undeclared attestation evidence id: {evidence_id}")

        if schema_version == "1.0":
            test_outcome = str(raw["outcome"])
            service_outcome = "unknown"
        else:
            test_outcome = str(raw["test_outcome"])
            service_outcome = str(raw["service_outcome"])
            if service_outcome not in _SERVICE_OUTCOMES:
                raise ValueError(f"invalid service_outcome for {evidence_id}: {service_outcome}")
        if test_outcome not in _TEST_OUTCOMES:
            raise ValueError(f"invalid test_outcome for {evidence_id}: {test_outcome}")

        observed_at = str(raw["observed_at"])
        record_commit = str(raw["commit"])
        record_run_url = str(raw["run_url"])
        if _validate_timestamp(observed_at, field=f"observed_at for {evidence_id}") > generated:
            raise ValueError(f"observation timestamp is after attestation generation for {evidence_id}")
        if record_commit != commit:
            raise ValueError(f"attestation record commit mismatch for {evidence_id}")
        if record_run_url != run_url:
            raise ValueError(f"attestation record run_url mismatch for {evidence_id}")

        record: EvidenceAttestationRecord = {
            "evidence_id": evidence_id,
            "test_outcome": test_outcome,
            "service_outcome": service_outcome,
            "observed_at": observed_at,
            "commit": record_commit,
            "run_url": record_run_url,
            "confidence": str(raw["confidence"]),
        }
        scope = raw.get("scope")
        if scope is not None:
            if not isinstance(scope, str):
                raise ValueError(f"invalid scope for {evidence_id}")
            record["scope"] = scope
        if (
            schema_version == "3.0"
            and payload.get("sdk_version") == __version__
            and payload.get("evidence_contract_version") == _EVIDENCE_CONTRACT_VERSION
            and evidence_id in declared
            and scope != declared[evidence_id].get("scope")
        ):
            raise ValueError(f"attestation record scope mismatch for {evidence_id}")
        detail = raw.get("detail")
        if detail is not None:
            record["detail"] = str(detail)
        records.append(record)
        seen.add(evidence_id)
    result: EvidenceAttestation = {
        "schema_version": schema_version,
        "generated_at": generated_at,
        "commit": commit,
        "run_url": run_url,
        "records": tuple(records),
    }
    if schema_version == "3.0":
        sdk_version = payload.get("sdk_version")
        contract_version = payload.get("evidence_contract_version")
        if not isinstance(sdk_version, str) or not sdk_version.strip():
            raise ValueError("attestation sdk_version is required")
        if isinstance(contract_version, bool) or not isinstance(contract_version, int) or contract_version < 1:
            raise ValueError("attestation evidence_contract_version must be a positive integer")
        if sdk_version == __version__ and contract_version == _EVIDENCE_CONTRACT_VERSION:
            missing = set(declared) - seen
            if missing:
                raise ValueError(f"missing live evidence observations: {', '.join(sorted(missing))}")
        result["sdk_version"] = sdk_version
        result["evidence_contract_version"] = contract_version
    return result


def _applicability(attestation: EvidenceAttestation | None) -> str:
    if attestation is None or attestation["schema_version"] != "3.0":
        return "unknown"
    if (
        attestation.get("sdk_version") != __version__
        or attestation.get("evidence_contract_version") != _EVIDENCE_CONTRACT_VERSION
    ):
        return "incompatible"
    return "compatible"


def evidence_freshness(
    *,
    attestation: EvidenceAttestation | None = None,
    as_of: date | None = None,
) -> tuple[EvidenceFreshness, ...]:
    now = datetime.now(UTC)
    today = as_of or now.date()
    applicability = _applicability(attestation)
    generated = (
        _validate_timestamp(attestation["generated_at"], field="generated_at")
        if attestation is not None else None
    )
    attested = {
        record["evidence_id"]: record
        for record in (attestation["records"] if attestation is not None else ())
    }
    result: list[EvidenceFreshness] = []
    for item in EVIDENCE:
        confidence = item.get("confidence")
        if item["kind"] != "live-test":
            result.append({"id": item["id"], "state": "not-applicable", "age_days": None, "observed_at": None, "confidence": confidence, "test_outcome": None, "service_outcome": None, "applicability": "not-applicable"})
            continue
        record = attested.get(item["id"])
        if record is None:
            result.append({"id": item["id"], "state": "unknown", "age_days": None, "observed_at": None, "confidence": confidence, "test_outcome": None, "service_outcome": None, "applicability": "unknown"})
            continue
        observed_at = record["observed_at"]
        observed = _validate_timestamp(observed_at, field="observed_at")
        age_days = (today - observed.date()).days
        threshold = item.get("freshness_days", 14)
        future = age_days < 0 or (as_of is None and observed > now)
        invalid_generation = generated is not None and (
            observed > generated or generated.date() > today or (as_of is None and generated > now)
        )
        if future or invalid_generation:
            state = "invalid"
        elif record["test_outcome"] != "passed":
            state = "failed"
        elif applicability != "compatible" or record["service_outcome"] == "unknown":
            state = "unknown"
        else:
            state = "fresh" if age_days <= threshold else "stale"
        result.append({"id": item["id"], "state": state, "age_days": age_days, "observed_at": observed_at, "confidence": record["confidence"], "test_outcome": record["test_outcome"], "service_outcome": record["service_outcome"], "applicability": applicability})
    return tuple(result)
