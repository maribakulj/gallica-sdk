"""Runs, plans and the offline status of a corpus (roadmap F1, F2, F6)."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest
from test_corpus import Crash, FakeGallica, _corpus

from gallica.corpus import RUNS_NAME, Corpus, corpus_status, plan_id, uuid7
from gallica.exceptions import GallicaServerError


def _runs(root: Path) -> list[dict[str, object]]:
    return [
        json.loads(line) for line in (root / RUNS_NAME).read_text(encoding="utf-8").splitlines()
    ]


def test_uuid7_is_ordered_and_well_formed() -> None:
    values = [uuid7() for _ in range(50)]
    for value in values:
        parsed = uuid.UUID(value)
        assert parsed.version == 7 and parsed.variant == uuid.RFC_4122
    stamps = [int(value.replace("-", "")[:12], 16) for value in values]
    assert stamps == sorted(stamps)


def test_plan_id_is_canonical() -> None:
    assert plan_id({"b": 1, "a": [1, 2]}) == plan_id({"a": [1, 2], "b": 1})
    assert plan_id({"a": [1, 2]}) != plan_id({"a": [2, 1]})
    assert re.fullmatch(r"[0-9a-f]{64}", plan_id({}))


def test_a_run_records_its_plan_and_its_end(tmp_path: Path) -> None:
    gallica = FakeGallica()
    run = _corpus(gallica, "bpt6k1", "bpt6k2").fetch_iter(tmp_path, text=True, views=[1, 2])
    # Identifiers are known before the first document, and nothing is written yet.
    assert run.plan["arks"] == ["bpt6k1", "bpt6k2"] and run.plan["views"] == [1, 2]
    assert run.plan_id == plan_id(run.plan)
    assert not (tmp_path / RUNS_NAME).exists()
    assert [item.ark for item in run] == ["bpt6k1", "bpt6k2"]
    started, finished = _runs(tmp_path)
    assert started["event"] == "started" and started["run_id"] == run.run_id
    assert started["plan_id"] == run.plan_id and started["plan"] == run.plan
    assert finished == {**finished, "event": "finished", "run_id": run.run_id, "documents": 2}

    # The same request gives the same plan, in another run.
    again = _corpus(gallica, "bpt6k1", "bpt6k2").fetch(tmp_path, text=True, views=[1, 2])
    assert again.plan_id == run.plan_id and again.run_id != run.run_id


def test_an_interrupted_run_has_no_end(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k2:metadata"] = Crash()
    with pytest.raises(Crash):
        _corpus(gallica, "bpt6k1", "bpt6k2").fetch(tmp_path)
    status = Corpus.status(tmp_path)
    assert len(status.runs) == 1 and status.runs[0][1] is False
    assert [document.complete for document in status.documents] == [True, False]
    assert status.documents[1].artifacts[0].state == "missing"


def test_status_compares_the_last_plan_with_the_directory(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:alto:2"] = GallicaServerError("busy", status_code=503, url="u")
    report = _corpus(gallica, "bpt6k1").fetch(tmp_path, alto=True, views=[1, 2, 9])
    status = corpus_status(tmp_path)
    assert status.plan_id == report.plan_id and status.runs == ((report.run_id, True),)
    states = {artifact.path: artifact for artifact in status.documents[0].artifacts}
    assert states["documents/bpt6k1/metadata.json"].state == "stored"
    assert states["documents/bpt6k1/pagination.xml"].state == "stored"
    assert states["documents/bpt6k1/pages/1/alto.xml"].state == "stored"
    failed = states["documents/bpt6k1/pages/2/alto.xml"]
    assert (failed.state, failed.error_type, failed.retryable) == (
        "failed",
        "GallicaServerError",
        True,
    )
    assert states["documents/bpt6k1/pages/9/alto.xml"].error_type == "ViewNotFound"
    assert status.count("stored") == 3 and status.count("failed") == 2
    assert not status.complete

    # An altered file is damaged; a file of the same size is caught by verify only.
    altered = (tmp_path / "documents/bpt6k1/pages/1/alto.xml").read_bytes().replace(b"mot", b"MOT")
    (tmp_path / "documents/bpt6k1/pages/1/alto.xml").write_bytes(altered)
    assert corpus_status(tmp_path).count("damaged") == 0
    assert corpus_status(tmp_path, verify=True).count("damaged") == 1
    (tmp_path / "documents/bpt6k1/metadata.json").unlink()
    assert corpus_status(tmp_path).count("damaged") == 1

    # A resume that succeeds completes the corpus.
    del gallica.failures["bpt6k1:alto:2"]
    _corpus(gallica, "bpt6k1").fetch(tmp_path, alto=True, views=[1, 2])
    final = corpus_status(tmp_path, verify=True)
    assert final.complete and len(final.runs) == 2


def test_status_of_all_views_and_of_an_empty_directory(tmp_path: Path) -> None:
    # A mistyped path is not a corpus where nothing is missing.
    with pytest.raises(FileNotFoundError, match="not a corpus directory"):
        corpus_status(tmp_path)
    _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path, metadata=False, text=True, views="all")
    status = corpus_status(tmp_path)
    paths = [artifact.path for artifact in status.documents[0].artifacts]
    assert paths == ["documents/bpt6k1/pagination.xml"] + [
        f"documents/bpt6k1/pages/{view}/text.txt" for view in (1, 2, 3)
    ]
    assert status.complete


def test_cli_corpus_status(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from gallica import cli

    _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path)
    assert cli.main(["corpus-status", str(tmp_path), "--verify"]) == cli.EXIT_OK
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] and envelope["command"] == "corpus-status"
    (document,) = envelope["data"]["documents"]
    assert document["artifacts"][0]["state"] == "stored"
