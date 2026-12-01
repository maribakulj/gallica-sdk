from __future__ import annotations

import httpx
import pytest

from gallica import GallicaError
from gallica.transport import RequestLimiter, Transport


class Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def read(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_default_instances_share_global_and_family_pacing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = Clock()
    limiter = RequestLimiter(clock=clock.read, sleeper=clock.sleep)
    monkeypatch.setattr("gallica.transport._SHARED_LIMITER", limiter)
    calls: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(clock.now)
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        first = Transport(client=http)
        second = Transport(client=http)
        first.get("https://gallica.bnf.fr/SRU")
        second.get("https://gallica.bnf.fr/services/Pagination")
        first.get("https://gallica.bnf.fr/services/Categories")
        second.get("https://gallica.bnf.fr/RequestDigitalElement")

    assert calls == pytest.approx([100.0, 101.0, 106.1, 111.1])


def test_iiif_family_and_hd_bucket_apply_cumulatively() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={"global": 1, "iiif-image": 3, "iiif_hd": 12.5},
        clock=clock.read,
        sleeper=clock.sleep,
    )
    url = "https://gallica.bnf.fr/iiif/ark:/12148/bpt6k1/f1/full/1000,/0/native.jpg"
    limiter.acquire(url, "iiif_hd")
    limiter.acquire(url, "default")
    limiter.acquire(url, "iiif_hd")
    assert clock.sleeps == pytest.approx([3, 9.5])


def test_retries_reserve_new_family_slots() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={"global": 1, "search": 6},
        clock=clock.read,
        sleeper=clock.sleep,
    )
    calls: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(clock.now)
        return httpx.Response(503 if len(calls) == 1 else 200)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        transport = Transport(client=http, limiter=limiter, sleeper=clock.sleep)
        transport.get("https://gallica.bnf.fr/SRU")
    assert calls == [100, 106]
    assert clock.sleeps == [1, 5]


def test_429_cooldown_is_shared_even_without_retry() -> None:
    clock = Clock()
    limiter = RequestLimiter(intervals={}, clock=clock.read, sleeper=clock.sleep)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/SRU":
            return httpx.Response(429, headers={"Retry-After": "9"})
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        first = Transport(client=http, limiter=limiter, retries=0)
        second = Transport(client=http, limiter=limiter)
        with pytest.raises(httpx.HTTPStatusError):
            first.get("https://gallica.bnf.fr/SRU")
        second.get("https://gallica.bnf.fr/services/Pagination")
    assert clock.sleeps == [9]


@pytest.mark.parametrize("header", ["120", "inf", "1e999"])
def test_excessive_retry_after_never_sleeps_or_retries(header: str) -> None:
    calls: list[str] = []
    sleeps: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(429, headers={"Retry-After": header})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        transport = Transport(client=http, intervals={}, sleeper=sleeps.append)
        with pytest.raises(httpx.HTTPStatusError) as caught:
            transport.get("https://gallica.bnf.fr/SRU")
    assert caught.value.response.status_code == 429
    assert len(calls) == 1
    assert sleeps == []


def test_excessive_shared_cooldown_fails_fast_without_early_request() -> None:
    clock = Clock()
    limiter = RequestLimiter(intervals={}, clock=clock.read, sleeper=clock.sleep)
    limiter.defer(120)
    with pytest.raises(GallicaError, match="cooldown"):
        limiter.acquire("https://gallica.bnf.fr/SRU", "default")
    assert clock.sleeps == []
    clock.now += 70
    limiter.acquire("https://gallica.bnf.fr/SRU", "default")
    assert clock.sleeps == [50]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0])
def test_nonfinite_or_negative_policy_rejected(value: float) -> None:
    with pytest.raises(ValueError, match="intervals"):
        RequestLimiter(intervals={"global": value})
    with pytest.raises(ValueError, match="intervals"):
        Transport(intervals={"text": value})


def test_403_never_retried() -> None:
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(403)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        transport = Transport(client=http, intervals={}, retries=3)
        with pytest.raises(httpx.HTTPStatusError):
            transport.get("https://gallica.bnf.fr/SRU")
    assert len(calls) == 1
