from __future__ import annotations

import runpy
from pathlib import Path

from gallica.evidence import record_live_evidence

build_report = runpy.run_path("scripts/generate_live_report.py")["build_report"]


def test_partial_run_report_retains_positive_observation_and_failure(tmp_path: Path) -> None:
    observations = tmp_path / "live.jsonl"
    record_live_evidence(
        "live.search_categories",
        service_outcome="environment-limited",
        observed_at="2026-09-10T00:00:00Z",
        detail="HTTP 403",
        path=observations,
    )
    junit = tmp_path / "junit.xml"
    junit.write_text(
        '<testsuites><testsuite><testcase classname="live" name="categories"/>'
        '<testcase classname="live" name="vertical"><failure/></testcase>'
        '<testcase classname="live" name="skipped"><skipped/></testcase>'
        '</testsuite></testsuites>',
        encoding="utf-8",
    )
    report = build_report(observations, junit, test_step_outcome="failure")
    assert report["kind"] == "live-run-diagnostic"
    assert report["test_step_outcome"] == "failure"
    assert report["observations"][0]["service_outcome"] == "environment-limited"
    assert "live.vertical_slice" in report["missing_evidence_ids"]
    assert "live.search_categories" not in report["missing_evidence_ids"]
    assert [case["outcome"] for case in report["tests"]] == ["passed", "failure", "skipped"]


def test_no_observation_or_junit_never_invents_success(tmp_path: Path) -> None:
    report = build_report(
        tmp_path / "missing.jsonl", tmp_path / "missing.xml", test_step_outcome="failure"
    )
    assert report["observations"] == ()
    assert report["missing_evidence_ids"]
    assert report["tests"] == []
    assert not report["junit_available"]
