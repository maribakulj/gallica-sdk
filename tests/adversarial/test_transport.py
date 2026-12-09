"""Politeness: a pause asked by the gateway applies to every pending request."""

from __future__ import annotations

import httpx
import pytest

from gallica import GallicaRateLimitError, RateLimiter, Transport

from ._support import known_defect


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.on_first_sleep: list[RateLimiter] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        if self.on_first_sleep:
            # Another thread received a 429 while this request was waiting for its slot.
            self.on_first_sleep.pop().cooldown(30.0)
        self.now += seconds


def test_control_a_new_request_waits_for_the_pause() -> None:
    clock = Clock()
    limiter = RateLimiter({"global": 1.0}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    limiter.cooldown(30.0)
    limiter.acquire("search")
    assert clock.now >= 30.0


@known_defect("B3: a slot reserved before the pause is sent during the pause")
def test_a_request_already_waiting_does_not_leave_during_the_pause() -> None:
    clock = Clock()
    limiter = RateLimiter({"global": 1.0}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    limiter.acquire("search")  # slot 0, no wait
    clock.on_first_sleep.append(limiter)
    limiter.acquire("search")  # slot 1: the pause starts while it waits
    assert clock.now >= 30.0


@known_defect("B3: a Retry-After longer than max_retry_wait shortens the shared pause")
def test_the_whole_retry_after_is_applied_to_the_shared_pause() -> None:
    clock = Clock()
    limiter = RateLimiter({}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    transport = Transport(
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(429, headers={"Retry-After": "600"})
            )
        ),
        limiter=limiter,
        max_retry_wait=60,
        sleeper=clock.sleep,
    )
    with pytest.raises(GallicaRateLimitError) as caught:
        transport.get("https://openapi.bnf.fr/recherche/sru/gallica/1.0.0/sru", bucket="search")
    assert caught.value.retry_after == 600
    assert limiter.reserve("search") >= 599
