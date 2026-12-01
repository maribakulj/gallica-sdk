from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from gallica import (
    build_evidence_attestation,
    evidence,
    evidence_freshness,
    load_evidence_attestation,
)
from gallica.evidence import EvidenceAttestation, LiveEvidenceObservation

COMMIT = "a" * 40
RUN = "https://github.com/example/repo/actions/runs/42"


def _observations(stamp: str) -> tuple[LiveEvidenceObservation, ...]:
    return tuple(
        {"evidence_id": item["id"], "observed_at": stamp, "service_outcome": "operational"}
        for item in evidence()
        if item["kind"] == "live-test"
    )


def _attestation() -> EvidenceAttestation:
    return build_evidence_attestation(
        commit=COMMIT,
        run_url=RUN,
        observations=_observations("2026-09-11T00:00:00Z"),
        generated_at="2026-09-11T00:01:00Z",
    )


def test_future_observation_is_not_fresh() -> None:
    result = evidence_freshness(attestation=_attestation(), as_of=date(2026, 9, 10))
    item = next(x for x in result if x["id"] == "live.vertical_slice")
    assert item["state"] == "invalid"
    assert item["age_days"] == -1


def test_generation_after_as_of_invalidates_otherwise_recent_observation() -> None:
    attestation = build_evidence_attestation(
        commit=COMMIT,
        run_url=RUN,
        observations=_observations("2026-09-09T00:00:00Z"),
        generated_at="2026-09-11T00:01:00Z",
    )
    assert evidence_freshness(attestation=attestation, as_of=date(2026, 9, 10))[0]["state"] == "invalid"


@pytest.mark.parametrize("stamp", ["2026-09-10", "2026-09-10T00:00:00"])
def test_observation_requires_timezone(stamp: str) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        build_evidence_attestation(commit=COMMIT, run_url=RUN, observations=_observations(stamp))


def test_observation_cannot_follow_generation() -> None:
    with pytest.raises(ValueError, match="after attestation generation"):
        build_evidence_attestation(
            commit=COMMIT,
            run_url=RUN,
            observations=_observations("2026-09-11T01:00:00+01:00"),
            generated_at="2026-09-10T23:59:59Z",
        )


def test_age_is_computed_in_utc() -> None:
    attestation = build_evidence_attestation(
        commit=COMMIT,
        run_url=RUN,
        observations=_observations("2026-09-10T23:30:00-02:00"),
        generated_at="2026-09-11T02:00:00Z",
    )
    item = evidence_freshness(attestation=attestation, as_of=date(2026, 9, 11))[0]
    assert item["age_days"] == 0
    assert item["state"] == "fresh"


def test_incompatible_contract_does_not_become_current_evidence() -> None:
    attestation = _attestation()
    attestation["evidence_contract_version"] = 999
    item = evidence_freshness(attestation=attestation, as_of=date(2026, 9, 11))[0]
    assert item["applicability"] == "incompatible"
    assert item["state"] == "unknown"
    assert item["service_outcome"] == "operational"  # historical observation retained


def test_incompatible_sdk_does_not_become_current_evidence() -> None:
    attestation = _attestation()
    attestation["sdk_version"] = "0.0.0"
    item = evidence_freshness(attestation=attestation, as_of=date(2026, 9, 11))[0]
    assert item["applicability"] == "incompatible"
    assert item["state"] == "unknown"


def test_v2_historical_attestation_is_not_assumed_applicable(tmp_path: Path) -> None:
    payload = json.loads(json.dumps(_attestation()))
    payload["schema_version"] = "2.0"
    del payload["sdk_version"]
    del payload["evidence_contract_version"]
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_evidence_attestation(path)
    item = evidence_freshness(attestation=loaded, as_of=date(2026, 9, 11))[0]
    assert item["applicability"] == "unknown"
    assert item["state"] == "unknown"


def test_loader_rejects_observation_after_generation(tmp_path: Path) -> None:
    payload = json.loads(json.dumps(_attestation()))
    payload["records"][0]["observed_at"] = "2026-09-12T00:00:00Z"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="after attestation generation"):
        load_evidence_attestation(path)


@pytest.mark.parametrize("version", [True, 0, "1", None])
def test_loader_requires_positive_integer_contract_version(tmp_path: Path, version: object) -> None:
    payload = json.loads(json.dumps(_attestation()))
    payload["evidence_contract_version"] = version
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="positive integer"):
        load_evidence_attestation(path)


def test_loader_rejects_incomplete_current_attestation(tmp_path: Path) -> None:
    payload = json.loads(json.dumps(_attestation()))
    payload["records"].pop()
    path = tmp_path / "incomplete.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="missing live evidence observations"):
        load_evidence_attestation(path)
