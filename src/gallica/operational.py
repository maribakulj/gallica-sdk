from __future__ import annotations

from typing import TypedDict

from ._contracts import ServiceRequirement, declaration_index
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
    service_requirements: tuple[ServiceRequirement, ...]
    evidence: tuple[EvidenceSpec, ...]
    freshness: tuple[EvidenceFreshness, ...]
    example: EvidenceSpec | None


def _parameter_dicts(spec: CapabilitySpec) -> tuple[dict[str, object], ...]:
    return tuple(dict(parameter) for parameter in spec["parameters"])


def operational_contracts(*, attestation: EvidenceAttestation | None = None) -> tuple[OperationalContract, ...]:
    services_by_id = {service["id"]: service for service in SERVICES}
    evidence_by_id = {item["id"]: item for item in evidence()}
    freshness_by_id = {item["id"]: item for item in evidence_freshness(attestation=attestation)}
    declarations = declaration_index()
    links_by_capability = {item["capability"]: item for item in capability_evidence()}
    result: list[OperationalContract] = []
    for spec in capabilities():
        capability_id = spec["id"]
        semantics = declarations[capability_id]
        links = links_by_capability[capability_id]
        linked_evidence = tuple(evidence_by_id[item_id] for item_id in links["evidence"])
        linked_freshness = tuple(freshness_by_id[item_id] for item_id in links["evidence"] if item_id in freshness_by_id)
        requirements: tuple[ServiceRequirement, ...] = tuple(
            ServiceRequirement(service=item) for item in links["services"]
        )
        if "service_requirements" in semantics:
            requirements = semantics["service_requirements"]
        example_id = links["example"]
        example = evidence_by_id[example_id] if example_id is not None else None
        result.append({"id": capability_id, "call": spec["call"], "description": spec["description"], "parameters": _parameter_dicts(spec), "returns": spec["returns"], "constraints": spec["constraints"], "source_media_type": semantics["source_media_type"], "output_semantics": semantics["output_semantics"], "errors": semantics["errors"], "services": tuple(services_by_id[item_id] for item_id in links["services"]), "service_requirements": tuple(item.copy() for item in requirements), "evidence": linked_evidence, "freshness": linked_freshness, "example": example})
    return tuple(result)


def operational_contract(capability_id: str, *, attestation: EvidenceAttestation | None = None) -> OperationalContract:
    for contract in operational_contracts(attestation=attestation):
        if contract["id"] == capability_id:
            return contract
    raise KeyError(f"unknown capability: {capability_id}")
