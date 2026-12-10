"""A pause asked by the gateway in the middle of a corpus: waited for, or a clean stop.

Before, a ``Retry-After`` longer than ``max_retry_wait`` made every remaining artifact
of the corpus fail at once, without a request.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, GallicaRateLimitError, RateLimiter, Transport
from gallica.corpus import JOURNAL_NAME, RUNS_NAME

DOC = "bpt6k5738219s"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Gateway:
    """Real responses, preceded by ``refusals`` answers 429 from the third request on."""

    def __init__(self, clock: Clock, *, refusals: int, pause: int) -> None:
        self.clock, self.refusals, self.pause = clock, refusals, pause
        self.replay = Replay()
        self.requests: list[tuple[float, int]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if len(self.requests) >= 2 and self.refusals:
            self.refusals -= 1
            self.requests.append((self.clock.now, 429))
            return httpx.Response(429, headers={"Retry-After": str(self.pause)})
        response = self.replay(request)
        self.requests.append((self.clock.now, response.status_code))
        return response


def _gallica(clock: Clock, gateway: Gateway) -> Gallica:
    limiter = RateLimiter({}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    client = httpx.Client(transport=httpx.MockTransport(gateway))
    return Gallica(transport=Transport(client=client, limiter=limiter, sleeper=clock.sleep))


def test_a_pause_is_waited_for_and_nothing_fails(tmp_path: Path) -> None:
    clock = Clock()
    gateway = Gateway(clock, refusals=2, pause=300)
    report = _gallica(clock, gateway).corpus([DOC]).fetch(
        tmp_path, text=True, alto=True, views=[10]
    )
    assert [item.status for item in report] == ["success"]
    assert [status for _, status in gateway.requests] == [200, 200, 429, 429, 200, 200]
    # No request during a pause, and the text is asked for again after each one.
    assert [moment for moment, _ in gateway.requests] == [0, 0, 0, 300, 600, 600]


def test_a_pause_too_long_stops_the_run_without_failures(tmp_path: Path) -> None:
    clock = Clock()
    gateway = Gateway(clock, refusals=1, pause=7200)
    corpus = _gallica(clock, gateway).corpus([DOC, "bpt6k127780h"])
    with pytest.raises(GallicaRateLimitError) as caught:
        corpus.fetch(tmp_path, text=True, alto=True, views=[10])
    assert caught.value.retry_after == 7200
    assert len(gateway.requests) == 3
    events = [json.loads(line) for line in (tmp_path / JOURNAL_NAME).read_text(encoding="utf-8").splitlines()]
    assert [event["event"] for event in events] == ["stored", "stored"]
    runs = [json.loads(line) for line in (tmp_path / RUNS_NAME).read_text(encoding="utf-8").splitlines()]
    assert [event["event"] for event in runs] == ["started"]  # not finished

    # The same call resumes later, and keeps what was stored.
    clock.now += 7200
    single = _gallica(clock, gateway).corpus([DOC])
    (item,) = single.fetch(tmp_path, text=True, alto=True, views=[10])
    assert item.status == "success"
    assert [status for _, status in gateway.requests[3:]] == [200, 200]


def test_endless_refusals_end_as_a_failure(tmp_path: Path) -> None:
    clock = Clock()
    gateway = Gateway(clock, refusals=1000, pause=300)
    (item,) = _gallica(clock, gateway).corpus([DOC]).fetch(tmp_path, text=True, views=[10])
    (failure,) = item.failure_details
    assert (failure.kind, failure.error_type, failure.retryable) == (
        "text",
        "GallicaRateLimitError",
        True,
    )


def test_max_pause_is_checked(tmp_path: Path) -> None:
    clock = Clock()
    corpus = _gallica(clock, Gateway(clock, refusals=0, pause=0)).corpus([DOC])
    for value in (timedelta(seconds=-1), 60):
        with pytest.raises(ValueError, match="max_pause"):
            corpus.fetch(tmp_path, max_pause=value)  # type: ignore[arg-type]
