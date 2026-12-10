"""Interrupted corpus runs: any crash point, then resume, gives the state of an
uninterrupted run (roadmap F, exit criterion: >= 500 draws without inconsistency).

A crash is simulated at the k-th call of one of the two disk primitives of the
corpus (_write_atomic, _append_line), before, during or after its effect. "During"
leaves what a killed process would leave: a stray temporary file, or a journal line
cut at an arbitrary byte. The temporary-file cleanup of _write_atomic is bypassed,
as it would be by SIGKILL.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from gateway_replay import Replay
from hypothesis import given, settings
from hypothesis import strategies as st

from gallica import Gallica, Transport
from gallica import corpus as corpus_module
from gallica.corpus import JOURNAL_NAME, Corpus, _load_journal
from gallica.export import export_bag

ARK = "bpt6k5738219s"
FETCH: dict[str, Any] = {
    "text": True,
    "alto": True,
    "images": True,
    "views": [10, 99999],
    "image_width": 200,
}
REAL_WRITE = corpus_module._write_atomic
REAL_APPEND = corpus_module._append_line


class Killed(BaseException):
    """Stands for SIGKILL: nothing after it runs in the interrupted process."""


def _gallica(replay: Replay) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(replay))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and not path.name.startswith(".") and path.suffix != ".jsonl"
    }


def _reference() -> dict[str, bytes]:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "corpus"
        _gallica(Replay()).corpus([ARK]).fetch(root, **FETCH)
        return _files(root)


REFERENCE = _reference()


def _faulty(
    crash_at: int, mode: str, cut: float
) -> tuple[Callable[..., None], Callable[..., None]]:
    calls = [0]

    def due() -> bool:
        calls[0] += 1
        return calls[0] == crash_at + 1

    def write(path: Path, content: bytes) -> None:
        if not due():
            REAL_WRITE(path, content)
            return
        if mode == "after":
            REAL_WRITE(path, content)
        elif mode == "during":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.with_name(f".{path.name}.dead.tmp").write_bytes(content[: int(len(content) * cut)])
        raise Killed

    def append(path: Path, payload: dict[str, object], *, sync: bool = True) -> None:
        if not due():
            REAL_APPEND(path, payload, sync=sync)
            return
        if mode == "after":
            REAL_APPEND(path, payload, sync=sync)
        elif mode == "during":
            with tempfile.TemporaryDirectory() as scratch:
                full = Path(scratch) / "line"
                REAL_APPEND(full, payload)
                line = full.read_bytes()
            with path.open("ab") as stream:
                stream.write(line[: max(1, int(len(line) * cut))].rstrip(b"\n"))
        raise Killed

    return write, append


@settings(max_examples=500, deadline=None)
@given(
    crash_at=st.integers(min_value=0, max_value=20),
    mode=st.sampled_from(["before", "during", "after"]),
    cut=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
    second_crash=st.integers(min_value=0, max_value=20) | st.none(),
)
def test_resume_after_any_crash(
    crash_at: int, mode: str, cut: float, second_crash: int | None
) -> None:
    with tempfile.TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
        root = Path(directory) / "corpus"
        crashes = [crash_at] if second_crash is None else [crash_at, second_crash]
        for point in crashes:
            write, append = _faulty(point, mode, cut)
            patch.setattr(corpus_module, "_write_atomic", write)
            patch.setattr(corpus_module, "_append_line", append)
            try:
                _gallica(Replay()).corpus([ARK]).fetch(root, **FETCH)
            except Killed:
                pass
        patch.setattr(corpus_module, "_write_atomic", REAL_WRITE)
        patch.setattr(corpus_module, "_append_line", REAL_APPEND)

        report = _gallica(Replay()).corpus([ARK]).fetch(root, **FETCH)
        assert _files(root) == REFERENCE
        assert {failure.parameters.get("view") for failure in report.items[0].failure_details} == {
            99999
        }

        # Every stored record vouches for the file on disk.
        for record in _load_journal(root / JOURNAL_NAME).values():
            content = (root / record.path).read_bytes()
            assert (len(content), hashlib.sha256(content).hexdigest()) == (
                record.size,
                record.sha256,
            )

        # A further run reuses everything: no artifact is requested again.
        replay = Replay()
        _gallica(replay).corpus([ARK]).fetch(root, **FETCH)
        assert replay.requested == []

        # And the corpus exports: the export re-checks every file against the journal.
        export_bag(
            root,
            Path(directory) / "bag",
            title="t",
            description="d",
            license_url="https://example.org/l",
        )


def test_crash_points_cover_every_primitive_call() -> None:
    calls: list[str] = []

    def write(path: Path, content: bytes) -> None:
        calls.append("write")
        REAL_WRITE(path, content)

    def append(path: Path, payload: dict[str, object], *, sync: bool = True) -> None:
        calls.append("append")
        REAL_APPEND(path, payload, sync=sync)

    with tempfile.TemporaryDirectory() as directory, pytest.MonkeyPatch.context() as patch:
        patch.setattr(corpus_module, "_write_atomic", write)
        patch.setattr(corpus_module, "_append_line", append)
        _gallica(Replay()).corpus([ARK]).fetch(Path(directory) / "corpus", **FETCH)
    # The strategy draws crash points 0..20: every call of a run is a possible crash point.
    assert len(calls) <= 21, calls
    assert {"write", "append"} == set(calls)


_CHILD = """
import sys, time
sys.path.insert(0, {tests!r})
import httpx
from gateway_replay import Replay
from gallica import Gallica, Transport

replay = Replay()

def slow(request):
    time.sleep(0.05)
    return replay(request)

client = httpx.Client(transport=httpx.MockTransport(slow))
transport = Transport(client=client, intervals={{}}, sleeper=lambda _: None)
Gallica(transport=transport).corpus([{ark!r}]).fetch({root!r}, **{fetch!r})
"""


@pytest.mark.parametrize("lines", [1, 2, 4])
def test_a_killed_process_leaves_a_corpus_that_resumes(lines: int, tmp_path: Path) -> None:
    """A real process, killed once its journal has ``lines`` lines: no code of it runs
    after that, and the system releases its lock."""
    root = tmp_path / "corpus"
    journal = root / JOURNAL_NAME
    tests = str(Path(__file__).parent)
    script = _CHILD.format(tests=tests, ark=ARK, root=str(root), fetch=FETCH)
    child = subprocess.Popen([sys.executable, "-c", script])
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and child.poll() is None:
        if journal.is_file() and journal.read_bytes().count(b"\n") >= lines:
            break
        time.sleep(0.002)
    child.kill()
    assert child.wait(timeout=30) != 0, "the process ended before it was killed"

    _gallica(Replay()).corpus([ARK]).fetch(root, **FETCH)
    assert _files(root) == REFERENCE
    runs = Corpus.status(root, verify=True).runs
    assert [finished for _, finished in runs] == [False, True]
