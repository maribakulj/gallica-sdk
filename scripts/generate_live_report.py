"""Produce a diagnostic report even when the live validation job fails.

This is not a release attestation. Missing observations are never successes.
"""
from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from gallica import __version__, evidence
from gallica.evidence import load_live_evidence_observations


def build_report(
    observations_path: Path, junit_path: Path, *, test_step_outcome: str
) -> dict[str, object]:
    observations = (
        load_live_evidence_observations(observations_path)
        if observations_path.is_file() else ()
    )
    observed_ids = {observation["evidence_id"] for observation in observations}
    declarations = {item["id"]: item for item in evidence() if item["kind"] == "live-test"}
    declared_ids = set(declarations)
    cases: list[dict[str, str]] = []
    if junit_path.is_file():
        for case in ET.parse(junit_path).getroot().iter("testcase"):
            status = "passed"
            for tag in ("error", "failure", "skipped"):
                if case.find(tag) is not None:
                    status = tag
                    break
            cases.append({
                "class": case.get("classname", ""),
                "name": case.get("name", ""),
                "outcome": status,
            })
    return {
        "kind": "live-run-diagnostic",
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "sdk_version": __version__,
        "commit": os.environ.get("GITHUB_SHA"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "environment": {
            "runner_os": os.environ.get("RUNNER_OS"),
            "event": os.environ.get("GITHUB_EVENT_NAME"),
        },
        "test_step_outcome": test_step_outcome,
        "junit_available": junit_path.is_file(),
        "tests": cases,
        "observations": observations,
        "evidence_scopes": {key: item.get("scope", item["description"]) for key, item in declarations.items()},
        "missing_evidence_ids": sorted(declared_ids - observed_ids),
    }


def main() -> None:
    report = build_report(
        Path(os.environ.get("GALLICA_LIVE_EVIDENCE_PATH", "live-evidence-results.jsonl")),
        Path("live-test-results.xml"),
        test_step_outcome=os.environ.get("LIVE_TEST_STEP_OUTCOME", "unknown"),
    )
    Path("live-run-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
