from __future__ import annotations

import json
import runpy
from datetime import date
from pathlib import Path

import httpx
import pytest

from gallica import (
    build_evidence_attestation,
    evidence,
    evidence_freshness,
    load_evidence_attestation,
    operational_contract,
)
from gallica.evidence import load_live_evidence_observations

probe = runpy.run_path("tests/test_live.py")["_probe"]


def test_access_denial_does_not_hide_independent_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "observations.jsonl"
    monkeypatch.setenv("GALLICA_LIVE_EVIDENCE_PATH", str(path))
    request = httpx.Request("GET", "https://gallica.bnf.fr/SRU")
    response = httpx.Response(403, request=request)
    with pytest.raises(httpx.HTTPStatusError), probe("live.sru_search"):
        response.raise_for_status()
    with probe("live.oai_record"):
        pass
    observations = load_live_evidence_observations(path)
    assert [(item["evidence_id"], item["service_outcome"]) for item in observations] == [
        ("live.sru_search", "environment-limited"),
        ("live.oai_record", "operational"),
    ]


def test_assertion_failure_is_not_operability_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "observations.jsonl"
    monkeypatch.setenv("GALLICA_LIVE_EVIDENCE_PATH", str(path))
    with pytest.raises(AssertionError), probe("live.alto"):
        raise AssertionError("invalid payload")
    assert not path.exists()


def test_primitive_contracts_use_only_their_own_probe() -> None:
    assert {item["id"] for item in operational_contract("page_alto")["evidence"]} == {"live.alto"}
    assert {item["id"] for item in operational_contract("page_image")["evidence"]} == {"live.iiif_image"}
    assert {item["id"] for item in operational_contract("periodical_issue")["evidence"]} == {"live.issues"}
    assert {item["id"] for item in operational_contract("content_search")["evidence"]} == {
        "live.content_search", "live.content_geometry"
    }


def _attestation():
    return build_evidence_attestation(
        commit="a" * 40,
        run_url="https://github.com/example/repo/actions/runs/42",
        observations=tuple(
            {
                "evidence_id": item["id"],
                "service_outcome": "operational",
                "observed_at": "2026-09-10T00:00:00Z",
            }
            for item in evidence()
            if item["kind"] == "live-test"
        ),
        generated_at="2026-09-10T00:01:00Z",
    )


def test_current_attestation_binds_scope(tmp_path: Path) -> None:
    attestation = _attestation()
    assert attestation["evidence_contract_version"] == 2
    assert all(record.get("scope") for record in attestation["records"])
    payload = json.loads(json.dumps(attestation))
    payload["records"][0]["scope"] = "unrelated fixture"
    path = tmp_path / "attestation.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="scope mismatch"):
        load_evidence_attestation(path)


def test_old_aggregate_evidence_is_not_current_primitive_evidence(tmp_path: Path) -> None:
    payload = json.loads(json.dumps(_attestation()))
    payload["evidence_contract_version"] = 1
    payload["records"] = [payload["records"][0]]
    payload["records"][0]["evidence_id"] = "live.vertical_slice"
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_evidence_attestation(path)
    assert loaded["records"][0]["evidence_id"] == "live.vertical_slice"
    assert all(
        item["state"] == "unknown"
        for item in evidence_freshness(attestation=loaded, as_of=date(2026, 9, 10))
        if item["id"].startswith("live.")
    )
