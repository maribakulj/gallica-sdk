"""The documentary bench (roadmap A3) offline: its strata, and its observer and
checker on real gateway responses replayed from tests/fixtures/gateway."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, Transport
from gallica.ids import noid_check_character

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
    assert bench.sample_views(0) == ()
    assert bench.sample_views(1) == (1,)
    views = bench.sample_views(300)
    assert {1, 150} <= set(views) <= set(range(1, 301)) and len(views) == 3
    assert views == bench.sample_views(300) and views == tuple(sorted(views))


class _Index:
    """A search service over ``total`` documents, in a fixed order."""

    def __init__(self, total: int, *, without_ark: int = 0) -> None:
        self.total, self.without_ark = total, without_ark
        self.starts: list[int] = []

    def search(
        self, query: str, *, start_record: int = 1, maximum_records: int, collapsing: bool
    ) -> Any:
        assert collapsing is False  # documents, not groups
        if maximum_records > 1:
            self.starts.append(start_record)
        ranks = range(start_record, min(self.total, start_record + maximum_records - 1) + 1)
        records = [
            SimpleNamespace(
                ark=None if rank <= self.without_ark else f"bpt6k{query}{rank}",
                position=rank,
                title=f"{query} {rank}",
                ocr_quality=95.0,
            )
            for rank in ranks
        ]
        return SimpleNamespace(total=self.total, records=records)


def test_select_draws_at_random_with_its_seed() -> None:
    strata = [
        {"id": "a", "query": "1", "count": 4, "arks": ["bpt6k5738219s"]},
        {"id": "b", "query": None, "count": 1, "hint": "rare"},
        {"id": "c", "query": "2", "count": 2},
    ]
    index = _Index(10_000)
    rows = bench.select(index, strata, seed=1)
    assert rows[0]["ark"] == "bpt6k5738219s" and rows[0]["source"] == "manuel"
    assert [row["stratum"] for row in rows[1:]] == ["a"] * 3 + ["c"] * 2
    assert len({row["ark"] for row in rows}) == len(rows)
    # Not the first results: the ranks go through the whole index, and are written down.
    assert min(index.starts) > 50 and max(index.starts) > 5_000
    assert rows[1]["drawn"] == f"1:{index.starts[0]}/10000"
    # Same seed, same documents; completing a stratum does not redraw the others.
    assert bench.select(_Index(10_000), strata, seed=1) == rows
    more = [{**strata[0], "count": 6}, *strata[1:]]
    assert bench.select(_Index(10_000), more, seed=1)[-2:] == rows[-2:]
    assert bench.select(_Index(10_000), strata, seed=2) != rows


def test_select_says_what_it_does_not_find(capsys: pytest.CaptureFixture[str]) -> None:
    rows = bench.select(_Index(5, without_ark=4), [{"id": "a", "query": "1", "count": 3}], seed=1)
    assert [row["ark"] for row in rows] == ["bpt6k15"]
    assert "a: 1 of 3 found" in capsys.readouterr().err
    assert bench.select(_Index(0), [{"id": "a", "query": "1", "count": 1}], seed=1) == []


def test_observe_a_document_on_real_responses() -> None:
    observed = bench.observe_document(_replay_client(), "bpt6k5738219s", views=(10,))
    artifacts = observed["artifacts"]
    assert artifacts["metadata"] == {"issue": "ok", "identity": "verified"}
    assert artifacts["pagination"]["identity"] == "verified"
    assert artifacts["toc"]["issue"] == "ok" and artifacts["toc"]["format"] == "tei"
    assert artifacts["text:10"] == {"issue": "ok", "identity": None}
    assert artifacts["alto:10"]["identity"] == "partial" and artifacts["alto:10"]["words"] > 0
    assert artifacts["info:10"]["identity"] == "verified"
    # No manifest of this document was captured: the replay answers 599.
    assert artifacts["manifest"]["issue"] != "ok"
    # Services that know nothing of each other agree on view 10 (two words: too few to
    # compare the text with the ALTO).
    assert observed["checks"] == {
        "pagination: pages read = <ordre> in the response": True,
        "info:10: size = pagination": True,
        "alto:10: served = hasContent": True,
        "alto:10: proportions = info.json": True,
    }


def test_cross_checks_see_a_response_about_something_else() -> None:
    """The ALTO of view 10 with the text and the image of another page."""
    replay = Replay()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".texteBrut"):
            return httpx.Response(
                200, text="un tout autre texte " * 30, headers={"Content-Type": "text/plain"}
            )
        answer = replay(request)
        if request.url.path.endswith("/info.json"):
            payload = json.loads(answer.content)
            payload["width"], payload["height"] = payload["height"], payload["width"]
            return httpx.Response(200, json=payload)
        return answer

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))
    checks = bench.observe_document(gallica, "bpt6k5738219s", views=(10,))["checks"]
    assert [name for name, holds in checks.items() if not holds] == [
        "info:10: size = pagination",
        "alto:10: proportions = info.json",
        "alto:10: words = plain text",
    ]


def test_same_words() -> None:
    page = " ".join(f"mot{n}" for n in range(100))
    assert bench.same_words(page, " ".join(reversed(page.split()))) is True
    assert bench.same_words(page, page.replace("mot1", "autre")) is False
    assert bench.same_words("trois mots seulement", "") is None


def _observation(**artifacts: dict[str, Any]) -> dict[str, Any]:
    return {"observed_at": "2026-12-10", "documents": {"x": {"artifacts": artifacts}}}


def test_an_incident_is_neither_expected_nor_a_difference() -> None:
    def unavailable(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(unavailable))
    transport = Transport(client=client, intervals={}, retries=0)
    seen = bench.observe_document(Gallica(transport=transport), "bpt6k5738219s", views=(1,))
    assert {got["issue"] for got in seen["artifacts"].values()} == {"transient"}
    assert seen["checks"] == {}

    ok = {"issue": "ok", "identity": "verified"}
    incident = {"issue": "transient", "status": 504}
    oracle, refused = bench.propose(_observation(metadata=ok, toc=incident))
    assert refused == ["x toc"] and set(oracle["documents"]["x"]["artifacts"]) == {"metadata"}
    assert oracle["reviewed"] is False
    report = bench.check(oracle, _observation(metadata=incident))
    assert report["undecided"] == ["x metadata"] and report["differences"] == []
    assert report["issues_conforming"] is None


def test_a_document_with_an_incident_is_observed_again() -> None:
    replay = Replay()
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/info.json"):
            asked.append(request.url.path)
            if len(asked) <= 3:  # the views of the first pass
                return httpx.Response(502)
        return replay(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(transport=Transport(client=client, intervals={}, retries=0))
    first = bench._incidents(bench.observe_document(gallica, "bpt6k5738219s", views=(10, 10, 10)))
    assert first == 1  # one artifact, asked for three times
    asked.clear()
    seen = bench.observe(gallica, [{"ark": "bpt6k5738219s", "stratum": "s"}])
    (observed,) = seen["documents"].values()
    assert len(asked) == 6 and observed["strata"] == ["s"]
    assert not [
        name
        for name, got in observed["artifacts"].items()
        if name.startswith("info") and got.get("status") == 502
    ]


def test_check_rates_and_differences() -> None:
    observation = _observation(
        metadata={"issue": "ok", "identity": "verified"},
        pagination={"issue": "ok", "identity": "partial"},
        **{
            "alto:1": {"issue": "ok", "identity": "partial"},
            "text:1": {"issue": "empty", "identity": None},
        },
        toc={"issue": "GallicaNotFoundError", "status": 404},
    )
    observation["documents"]["x"]["checks"] = {"one": True, "two": False}
    oracle, _ = bench.propose(observation)
    report = bench.check(oracle, observation)
    assert report["issues_conforming"] == 1.0 and report["differences"] == []
    # The ALTO can only give the number of the document; the pagination gives its ARK.
    assert report["identities"] == {"verified": 1, "partial": 2}
    assert report["not_verified"] == ["x pagination: partial"]
    assert report["cross_checks_holding"] == 0.5 and report["cross_checks_failed"] == ["x two"]
    known = bench.check(oracle, observation, {"x two": "why"})
    assert known["cross_checks_failed"] == [] and known["cross_checks_holding"] == 0.5
    assert known["cross_checks_explained"] == {"x two": "why"}
    oracle["documents"]["x"]["artifacts"]["toc"]["issue"] = "ok"
    oracle["documents"]["y"] = {"artifacts": {}}
    report = bench.check(oracle, observation)
    assert report["issues_conforming"] == 0.8
    assert any(line.startswith("x toc: expected") for line in report["differences"])
    assert "y: not observed" in report["differences"]
    assert bench.check(None, observation)["issues_conforming"] is None


def test_documents_csv_when_present() -> None:
    path = ROOT / "bench" / "documents.csv"
    if not path.exists():
        pytest.skip("bench/documents.csv is drawn by the banc workflow")
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    ids = {s["id"] for s in STRATA}
    for row in rows:
        assert tuple(row) in (bench.CSV_FIELDS, bench.CSV_FIELDS[:-1])  # drawn: since the seed
        assert row["stratum"] in ids and re.fullmatch(r"[a-z0-9]+", row["ark"])
