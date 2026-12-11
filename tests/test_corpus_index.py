"""SQLite index of the corpus journal: a cache that the journal always overrides."""

from __future__ import annotations

import gc
import importlib
import json
import tracemalloc
from pathlib import Path

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, Transport
from gallica.corpus import INDEX_NAME, JOURNAL_NAME, CorpusLockedError, _JournalIndex


def _line(path: str, sha: str = "a" * 64) -> str:
    artifact = {
        "kind": "text",
        "path": path,
        "fingerprint": "f",
        "sha256": sha,
        "size": 1,
        "parameters": {"view": 1},
        "sdk_version": "1",
        "ark": "bpt6k1",
        "source_url": "u",
        "media_type": "text/plain",
        "retrieved_at": "t",
    }
    return json.dumps({"event": "stored", "ark": "bpt6k1", "artifact": artifact}) + "\n"


def test_catch_up_reads_only_complete_new_lines(tmp_path: Path) -> None:
    journal = tmp_path / JOURNAL_NAME
    journal.write_text(_line("a.txt"))
    index = _JournalIndex(tmp_path)
    assert index.get("a.txt") is not None and index.get("b.txt") is None
    torn = _line("b.txt")
    with journal.open("a") as stream:
        stream.write(torn[:40])
    index.catch_up()
    assert index.get("b.txt") is None
    with journal.open("a") as stream:
        stream.write("\n" + _line("b.txt", sha="b" * 64) + _line("a.txt", sha="c" * 64))
    index.catch_up()
    assert index.get("b.txt").sha256 == "b" * 64  # type: ignore[union-attr]
    assert index.get("a.txt").sha256 == "c" * 64  # type: ignore[union-attr]
    index.close()


def test_index_survives_reopening_and_follows_a_replaced_journal(tmp_path: Path) -> None:
    journal = tmp_path / JOURNAL_NAME
    journal.write_text(_line("a.txt") + _line("b.txt"))
    _JournalIndex(tmp_path).close()
    reopened = _JournalIndex(tmp_path)
    assert reopened.get("b.txt") is not None
    reopened.close()
    journal.write_text(_line("c.txt"))  # shorter: another journal
    index = _JournalIndex(tmp_path)
    assert (index.get("a.txt"), index.get("c.txt") is not None) == (None, True)
    index.close()
    journal.write_text(_line("d.txt") + _line("e.txt") + _line("f.txt"))  # longer, other head
    index = _JournalIndex(tmp_path)
    assert (index.get("c.txt"), index.get("f.txt") is not None) == (None, True)
    index.close()
    journal.unlink()
    index = _JournalIndex(tmp_path)
    assert index.get("f.txt") is None
    index.close()


def test_damaged_index_is_rebuilt(tmp_path: Path) -> None:
    (tmp_path / JOURNAL_NAME).write_text(_line("a.txt"))
    (tmp_path / INDEX_NAME).write_bytes(b"not a database" * 100)
    index = _JournalIndex(tmp_path)
    assert index.get("a.txt") is not None
    index.close()


def _gallica(replay: Replay) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(replay))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def test_fetch_iter_streams_and_releases_the_lock(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    corpus = _gallica(Replay()).corpus(["bpt6k5738219s"])
    with pytest.raises(ValueError, match="views must be given"):
        corpus.fetch_iter(root, text=True)  # checked before the first item
    iterator = corpus.fetch_iter(root, text=True, views=[10])
    (item,) = list(iterator)
    assert item.status == "success" and item.text_paths
    assert (root / INDEX_NAME).is_file()
    replay = Replay()
    again = _gallica(replay).corpus(["bpt6k5738219s"]).fetch_iter(root, text=True, views=[10])
    assert next(again).status == "skipped" and replay.requested == []
    with pytest.raises(CorpusLockedError):
        corpus.fetch(root)
    again.close()
    assert corpus.fetch(root).items[0].status == "skipped"


def test_deleting_the_index_costs_nothing_but_time(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    _gallica(Replay()).corpus(["bpt6k5738219s"]).fetch(root, text=True, views=[10])
    (root / INDEX_NAME).unlink()
    replay = Replay()
    assert (
        _gallica(replay)
        .corpus(["bpt6k5738219s"])
        .fetch(root, text=True, views=[10])
        .items[0]
        .status
        == "skipped"
    )
    assert replay.requested == []


def test_scale_benchmark_runs_on_a_small_corpus(tmp_path: Path) -> None:
    pytest.importorskip("resource")  # absent from Windows
    import os
    import subprocess
    import sys

    import gallica

    script = Path(__file__).resolve().parents[1] / "scripts" / "bench_corpus_scale.py"
    root = tmp_path / "corpus"
    # The package under test, wherever it is imported from (installed, or a mutants copy).
    package_root = str(Path(gallica.__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([package_root, os.environ.get("PYTHONPATH", "")]),
    }

    def run(step: str, *limits: str) -> subprocess.CompletedProcess[str]:
        arguments = [step, str(root), "--documents", "5", "--views", "3", *limits]
        return subprocess.run(
            [sys.executable, str(script), *arguments],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

    for step in ("generate", "resume", "status", "export-csv", "export"):
        done = run(step)
        assert done.returncode == 0, done.stderr
        assert step == "generate" or '"artifacts": 25' in done.stdout
    # The two limits of the workflow are enforced.
    assert run("resume", "--max-cpu-seconds", "60", "--max-rss-mb", "1000").returncode == 0
    for limit in ("--max-cpu-seconds", "--max-rss-mb"):
        over = run("resume", f"{limit}=-1")  # 25 artifacts may round to 0.0 s
        assert over.returncode == 1 and '"artifacts": 25' in over.stdout, over.stderr


@pytest.mark.parametrize("step", ["status", "export-csv", "export"])
def test_reading_a_corpus_does_not_keep_it_in_memory(
    step: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eight times more artifacts, the same memory."""
    pytest.importorskip("resource")
    monkeypatch.syspath_prepend(Path(__file__).resolve().parents[1] / "scripts")
    bench = importlib.import_module("bench_corpus_scale")
    peaks: dict[int, list[int]] = {25: [], 200: []}
    # Twice each, the lower one kept: a first run loads modules and fills caches.
    for run, documents in enumerate((25, 200, 25, 200)):
        root = tmp_path / str(run)
        root.mkdir()
        bench.generate(root, documents, 6)
        bench.resume(root, documents, 6)
        gc.collect()
        tracemalloc.start()
        try:
            assert bench.STEPS[step](root, documents, 6) == documents * 8
            peaks[documents].append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    assert min(peaks[200]) < 1.5 * min(peaks[25]), peaks
