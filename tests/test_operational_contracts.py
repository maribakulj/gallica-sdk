from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from gallica import (
    build_evidence_attestation,
    capabilities,
    evidence,
    operational_contract,
    operational_contracts,
)

_NOW = datetime.now(UTC).replace(microsecond=0)
_OBSERVED_AT = (_NOW - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
_GENERATED_AT = _NOW.strftime("%Y-%m-%dT%H:%M:%SZ")


def _observations(*, limited: set[str] | None = None) -> tuple[dict[str, str], ...]:
    limited_ids = limited or set()
    return tuple(
        {
            "evidence_id": item["id"],
            "service_outcome": (
                "environment-limited" if item["id"] in limited_ids else "operational"
            ),
            "observed_at": _OBSERVED_AT,
        }
        for item in evidence()
        if item["kind"] == "live-test"
    )


def test_operational_contracts_cover_every_capability_once() -> None:
    expected = [item["id"] for item in capabilities()]
    contracts = operational_contracts()
    actual = [item["id"] for item in contracts]

    assert actual == expected
    assert len(actual) == len(set(actual))


def test_every_contract_has_output_and_error_semantics() -> None:
    for contract in operational_contracts():
        assert contract["output_semantics"]
        assert contract["errors"]
        assert contract["returns"]
        assert isinstance(contract["services"], tuple)
        assert isinstance(contract["evidence"], tuple)
        assert isinstance(contract["freshness"], tuple)


def test_network_contracts_are_unknown_without_current_attestation() -> None:
    for contract in operational_contracts():
        if not contract["services"]:
            continue
        assert any(item["kind"] == "live-test" for item in contract["evidence"]), contract["id"]
        assert any(item["state"] == "unknown" for item in contract["freshness"]), contract["id"]


def test_attestation_resolves_current_operational_freshness() -> None:
    attestation = build_evidence_attestation(
        commit="b" * 40,
        run_url="https://github.com/example/repo/actions/runs/99",
        observations=_observations(),
        generated_at=_GENERATED_AT,
    )
    contract = operational_contract("page_alto", attestation=attestation)
    assert contract["freshness"]
    assert all(item["state"] == "fresh" for item in contract["freshness"])
    assert all(item["service_outcome"] == "operational" for item in contract["freshness"])


def test_text_limitation_does_not_downgrade_content_search() -> None:
    attestation = build_evidence_attestation(
        commit="c" * 40,
        run_url="https://github.com/example/repo/actions/runs/100",
        observations=_observations(limited={"live.text_access"}),
        generated_at=_GENERATED_AT,
    )

    text_contract = operational_contract("document_text", attestation=attestation)
    assert {item["service_outcome"] for item in text_contract["freshness"]} == {
        "environment-limited"
    }

    content_search = operational_contract("content_search", attestation=attestation)
    assert {item["service_outcome"] for item in content_search["freshness"]} == {
        "operational"
    }


def test_resolved_page_alto_contract_is_self_contained() -> None:
    contract = operational_contract("page_alto")
    assert contract["call"] == "Page.alto"
    assert contract["source_media_type"] == "application/xml"
    assert {service["id"] for service in contract["services"]} == {"alto"}
    assert contract["evidence"]
    assert "ALTO" in contract["output_semantics"]


def test_contracts_are_json_serializable() -> None:
    json.dumps(operational_contracts())


def test_unknown_contract_id_is_explicit_error() -> None:
    with pytest.raises(KeyError, match="unknown capability"):
        operational_contract("does-not-exist")
