"""The documentary bench (roadmap A3) offline: its strata, and its observer and
checker on real gateway responses replayed from tests/fixtures/gateway."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from gateway_replay import FIXTURES, Replay

from gallica import Gallica, Transport
from gallica.ids import noid_check_character
from gallica.parsing import parse_sru

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "document_bench", ROOT / "scripts" / "document_bench.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["document_bench"] = module
    spec.loader.exec_module(module)
    return module


bench = _load()
STRATA = json.loads((ROOT / "bench" / "strata.json").read_text(encoding="utf-8"))["strata"]


def _replay_client() -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(Replay()))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def test_strata_cover_the_roadmap_table() -> None:
    roadmap = (ROOT / "docs" / "feuille-de-route-v1.md").read_text(encoding="utf-8")
    table = roadmap[roadmap.index("| Strate | À couvrir |") :].split("\n\n")[0]
    expected: dict[str, list[str]] = {}
    for line in table.splitlines()[2:]:
        group, cases = (cell.strip() for cell in line.strip("|").split("|"))
        expected[group] = [case.strip() for case in cases.split(",")]
    for group, cases in expected.items():
        labels = [s["label"] for s in STRATA if s["group"] == group]
        for case in cases:
            assert any(label.startswith(case.split(" (")[0]) for label in labels), (group, case)
    assert 50 <= sum(s["count"] for s in STRATA) <= 70
    ids = [s["id"] for s in STRATA]
    assert len(ids) == len(set(ids))
    for stratum in STRATA:
        # Either a query, ARKs chosen by hand, or a hint for whoever completes it.
        assert stratum.get("query") or stratum.get("arks") or stratum.get("hint"), stratum["id"]
        for ark in stratum.get("arks", []):
            assert noid_check_character(ark[:-1]) == ark[-1], ark


def test_pick_rules() -> None:
    assert bench.picks("ocr-high", 95.0) and not bench.picks("ocr-high", 80.0)
    assert bench.picks("ocr-none", None) and bench.picks("ocr-none", 0.0)
    assert not bench.picks("ocr-none", 12.0)
    assert bench.picks("ocr-low", 40.0) and not bench.picks("ocr-low", 0.0)
    assert not bench.picks("ocr-low", None) and bench.picks(None, None)


def test_sample_views() -> None:
    assert bench.sample_views(()) == ()
    assert bench.sample_views((1,)) == (1,)
    assert bench.sample_views((1, 2)) == (1,)
    assert bench.sample_views((1, 2, 3)) == (1, 2)
    assert bench.sample_views(tuple(range(1, 301))) == (1, 150)
    assert bench.sample_views((3, 4)) == (3,)  # images after two sound views


def test_select_draws_from_the_sru_and_keeps_hand_picked_arks() -> None:
    results = parse_sru((FIXTURES / "sru_search.xml").read_bytes(), fallback_query="q")

    class Search:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def search(self, query: str, **_: Any) -> Any:
            self.queries.append(query)
            return results

    strata = [
        {"id": "a", "query": "q1", "count": 2, "arks": ["bpt6k5738219s"]},
        {"id": "b", "query": None, "count": 1, "hint": "rare"},
        {"id": "c", "query": "q2", "count": 1},
    ]
    search = Search()
    rows = bench.select(search, strata)
    assert rows[0] == {
        "ark": "bpt6k5738219s",
        "stratum": "a",
        "title": "",
        "source": "manuel",
        "query": "",
    }
    drawn = [row for row in rows if row["source"] == "sru"]
    assert [row["stratum"] for row in drawn] == ["a", "c"]
    assert len({row["ark"] for row in rows}) == len(rows)  # a document is drawn once
    assert search.queries == ["q1", "q2"]


def test_observe_a_document_on_real_responses() -> None:
    observed = bench.observe_document(_replay_client(), "bpt6k5738219s", views=(10,))
    artifacts = observed["artifacts"]
    assert artifacts["metadata"] == {"issue": "ok", "identity": "verified"}
    assert artifacts["pagination"]["identity"] == "verified"
    assert artifacts["toc"]["issue"] == "ok" and artifacts["toc"]["format"] == "tei"
    assert artifacts["text:10"] == {"issue": "ok", "identity": None}
    assert artifacts["alto:10"]["identity"] == "verified" and artifacts["alto:10"]["words"] > 0
    assert artifacts["info:10"]["identity"] == "verified"
    assert artifacts["info:10"]["size_matches_pagination"] is True
    # No manifest of this document was captured: the replay answers 599.
    assert artifacts["manifest"]["issue"] != "ok"


def test_check_rates_and_differences() -> None:
    observation = {
        "documents": {
            "x": {
                "artifacts": {
                    "metadata": {"issue": "ok", "identity": "verified"},
                    "pagination": {"issue": "ok", "identity": "unverifiable"},
                    "text:1": {"issue": "empty", "identity": None},
                    "toc": {"issue": "GallicaNotFoundError", "status": 404},
                }
            }
        }
    }
    oracle = json.loads(json.dumps(observation))
    report = bench.check(oracle, observation)
    assert report["issues_conforming"] == 1.0 and report["differences"] == []
    assert report["artifacts_verified"] == 0.5  # text has no identity signal
    oracle["documents"]["x"]["artifacts"]["toc"]["issue"] = "ok"
    oracle["documents"]["y"] = {"artifacts": {}}
    report = bench.check(oracle, observation)
    assert report["issues_conforming"] == 0.75
    assert any(line.startswith("x toc: expected") for line in report["differences"])
    assert "y: not observed" in report["differences"]


def test_documents_csv_when_present() -> None:
    path = ROOT / "bench" / "documents.csv"
    if not path.exists():
        pytest.skip("bench/documents.csv is drawn by the banc workflow")
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    ids = {s["id"] for s in STRATA}
    for row in rows:
        assert tuple(row) == bench.CSV_FIELDS
        assert row["stratum"] in ids and re.fullmatch(r"[a-z0-9]+", row["ark"])
