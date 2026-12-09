"""Run every script in ``examples/`` offline against recorded gateway responses."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import httpx
import pytest
from gateway_replay import Replay, _key

from gallica import Transport

EXAMPLES = sorted((Path(__file__).resolve().parents[1] / "examples").glob("*.py"))


def test_there_are_examples() -> None:
    assert EXAMPLES


@pytest.mark.parametrize("script", EXAMPLES, ids=lambda path: path.name)
def test_example_runs_offline(
    script: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    replay = Replay()

    def offline_transport(*, application: str | None = None) -> Transport:
        client = httpx.Client(transport=httpx.MockTransport(replay))
        return Transport(client=client, intervals={}, sleeper=lambda _: None, application=application)

    monkeypatch.setattr("gallica.client.Transport", offline_transport)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(script)])

    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exit_:
        assert exit_.code in (None, 0), capsys.readouterr().out

    assert replay.requested, "the example made no request"
    unknown = [str(url) for url in replay.requested if replay.records.get(_key(url)) is None]
    assert not unknown, unknown
    assert capsys.readouterr().out
