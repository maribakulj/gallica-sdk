from __future__ import annotations

import gzip

import httpx
import pytest

from gallica import GallicaError
from gallica.transport import RequestLimiter, Transport

IMAGE = "https://gallica.bnf.fr/iiif/ark:/12148/bpt6k1/f1/full/1000,/0/native.jpg"
INFO = "https://gallica.bnf.fr/iiif/ark:/12148/bpt6k1/f1/info.json"
SEARCH = "https://gallica.bnf.fr/SRU"


class Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def read(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class Chunks(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.read_count = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk

    def close(self) -> None:
        self.closed = True


def test_window_counts_both_image_and_info_across_clients() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={}, image_window_bytes=10, clock=clock.read, sleeper=clock.sleep
    )
    calls: list[tuple[str, float]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), clock.now))
        return httpx.Response(200, content=b"123456")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        first = Transport(client=http, limiter=limiter)
        second = Transport(client=http, limiter=limiter)
        first.get(IMAGE)
        second.get(INFO)
        first.get(SEARCH)
        second.get(IMAGE)
    assert calls == [(IMAGE, 100), (INFO, 100), (SEARCH, 100), (IMAGE, 160)]
    assert clock.sleeps == [60]


def test_window_expires_each_completed_response_individually() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={}, image_window_bytes=10, clock=clock.read, sleeper=clock.sleep
    )
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"123456")
    )) as http:
        transport = Transport(client=http, limiter=limiter)
        transport.get(IMAGE)
        clock.now += 20
        transport.get(IMAGE)
        transport.get(IMAGE)
        transport.get(IMAGE)
    assert clock.sleeps == [40, 20]


def test_oversized_content_length_rejects_without_reading_stream() -> None:
    stream = Chunks([b"1234", b"5678"])
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"Content-Length": "8"}, stream=stream)
    )) as http:
        with pytest.raises(GallicaError, match="maximum response bytes"):
            Transport(client=http, intervals={}, max_response_bytes=5).get(IMAGE)
    assert stream.read_count == 0
    assert stream.closed


def test_stream_limit_and_failed_bytes_are_counted() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={}, image_window_bytes=7, clock=clock.read, sleeper=clock.sleep
    )
    stream = Chunks([b"1234", b"5678", b"not read"])
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, stream=stream)
        return httpx.Response(200, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        transport = Transport(client=http, limiter=limiter, max_response_bytes=6)
        with pytest.raises(GallicaError, match="maximum response bytes"):
            transport.get(IMAGE)
        assert transport.get(INFO).content == b"ok"
    assert stream.read_count == 2
    assert stream.closed
    assert attempts == 2
    assert clock.sleeps == [60]


def test_compressed_response_is_decoded_once_and_headers_preserved() -> None:
    data = b"abc" * 100
    compressed = gzip.compress(data)
    stream = Chunks([compressed])
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"Content-Encoding": "gzip", "Content-Length": str(len(compressed))},
            stream=stream,
        )
    )) as http:
        result = Transport(client=http, intervals={}, max_response_bytes=1000).get(SEARCH)
    assert result.content == data
    assert result.headers["Content-Encoding"] == "gzip"
    assert result.headers["Content-Length"] == str(len(compressed))
    assert str(result.request.url) == SEARCH


def test_decoded_expansion_cannot_bypass_body_limit() -> None:
    compressed = gzip.compress(b"x" * 1000)
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=Chunks([compressed])
        )
    )) as http:
        with pytest.raises(GallicaError, match="maximum response bytes"):
            Transport(client=http, intervals={}, max_response_bytes=100).get(SEARCH)


def test_retry_response_body_counts_against_window() -> None:
    clock = Clock()
    limiter = RequestLimiter(
        intervals={}, image_window_bytes=4, clock=clock.read, sleeper=clock.sleep
    )
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503 if attempts == 1 else 200, content=b"1234")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        transport = Transport(client=http, limiter=limiter, sleeper=clock.sleep)
        assert transport.get(IMAGE).status_code == 200
    assert clock.sleeps == [1, 59]


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_invalid_byte_limits(value: int) -> None:
    with pytest.raises(ValueError, match="max_response_bytes"):
        Transport(max_response_bytes=value)
    with pytest.raises(ValueError, match="image_window_bytes"):
        RequestLimiter(image_window_bytes=value)


def test_oversized_429_retains_status_and_shared_cooldown() -> None:
    clock = Clock()
    limiter = RequestLimiter(intervals={}, clock=clock.read, sleeper=clock.sleep)
    stream = Chunks([b"too much"])

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/SRU":
            return httpx.Response(
                429, headers={"Content-Length": "8", "Retry-After": "9"}, stream=stream
            )
        return httpx.Response(200, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        first = Transport(client=http, limiter=limiter, retries=0, max_response_bytes=4)
        second = Transport(client=http, limiter=limiter)
        with pytest.raises(httpx.HTTPStatusError) as caught:
            first.get(SEARCH)
        assert caught.value.response.status_code == 429
        assert caught.value.response.extensions["gallica_body_discarded"] is True
        assert second.get(INFO).content == b"ok"
    assert stream.read_count == 0
    assert clock.sleeps == [9]
