from __future__ import annotations

import ssl
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from itertools import pairwise

import httpx
import pytest

from gallica.exceptions import (
    GallicaAccessError,
    GallicaBlockedError,
    GallicaConnectionError,
    GallicaError,
    GallicaGoneError,
    GallicaHTTPError,
    GallicaNotFoundError,
    GallicaRateLimitError,
    GallicaResponseError,
    GallicaServerError,
)
from gallica.transport import (
    DEFAULT_INTERVALS,
    USER_AGENT,
    RateLimiter,
    Transport,
    parse_retry_after,
    shared_rate_limiter,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _transport(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    clock: FakeClock | None = None,
    intervals: dict[str, float] | None = None,
    **kwargs: object,
) -> Transport:
    clock = clock or FakeClock()
    limiter = RateLimiter(
        intervals or {},
        image_bytes_per_minute=None,
        clock=clock,
        sleeper=clock.sleep,
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Transport(client=client, limiter=limiter, sleeper=clock.sleep, **kwargs)  # type: ignore[arg-type]


def test_429_with_numeric_retry_after_cools_down_then_succeeds() -> None:
    clock = FakeClock()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2.5"})
        return httpx.Response(200, text="ok")

    response = _transport(handler, clock=clock, retries=1).get("https://example.test/")

    assert response.text == "ok"
    assert attempts == 2
    assert clock.sleeps == [2.5]


def test_retry_after_longer_than_allowed_raises_rate_limit_error_without_waiting() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "86400"})

    transport = _transport(handler, clock=clock, retries=3, max_retry_wait=60.0)
    with pytest.raises(GallicaRateLimitError) as exc_info:
        transport.get("https://example.test/")

    assert exc_info.value.retry_after == 86400.0
    assert exc_info.value.status_code == 429
    assert exc_info.value.retryable is True
    assert clock.sleeps == []


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("2.5", 2.5),
        ("0", 0.0),
        ("-4", 0.0),
        ("1_0", None),
        ("1e3", None),
        ("inf", None),
        ("nan", None),
        ("definitely-not-a-date", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_retry_after_numbers_and_garbage(header: str | None, expected: float | None) -> None:
    assert parse_retry_after(header) == expected


def test_parse_retry_after_accepts_http_dates() -> None:
    now = datetime(2026, 11, 26, 15, 23, 24, tzinfo=UTC)
    header = format_datetime(now + timedelta(seconds=30), usegmt=True)
    assert parse_retry_after(header, now=now) == 30.0
    assert parse_retry_after(format_datetime(now - timedelta(seconds=30), usegmt=True), now=now) == 0.0


@pytest.mark.parametrize(
    "header",
    ["jeu., 26 nov. 2026 15:23:54 GMT", "jeudi 26 novembre 2026 15:23:54 GMT"],
)
def test_parse_retry_after_accepts_french_localized_dates(header: str) -> None:
    now = datetime(2026, 11, 26, 15, 23, 51, tzinfo=UTC)
    assert parse_retry_after(header, now=now) == 3.0


def test_parse_retry_after_accepts_accented_month_names() -> None:
    now = datetime(2026, 2, 3, 10, 0, 0, tzinfo=UTC)
    assert parse_retry_after("mar., 03 févr. 2026 10:00:05 GMT", now=now) == 5.0
    assert parse_retry_after("mar., 03 xyz. 2026 10:00:05 GMT", now=now) is None


def test_unreadable_retry_after_falls_back_to_bounded_backoff() -> None:
    response = httpx.Response(429, headers={"Retry-After": "soon"})
    transport = Transport()
    assert transport._retry_after(response, 0) == 1.0
    assert transport._retry_after(response, 2) == 4.0
    assert transport._retry_after(response, 20) == 8.0


def test_connection_failures_are_retried_then_raised_as_gallica_errors() -> None:
    clock = FakeClock()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("offline", request=request)

    transport = _transport(handler, clock=clock, retries=2)
    with pytest.raises(GallicaConnectionError) as exc_info:
        transport.get("https://example.test/")

    assert attempts == 3
    assert clock.sleeps == [1.0, 2.0]
    assert exc_info.value.retryable is True
    assert isinstance(exc_info.value.__cause__, httpx.ConnectError)


def test_connection_failure_recovers_within_retry_budget() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ReadTimeout("temporary timeout", request=request)
        return httpx.Response(200, text="recovered")

    assert _transport(handler, retries=2).get("https://example.test/").text == "recovered"


def test_transient_server_status_is_retried_then_raised() -> None:
    clock = FakeClock()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    with pytest.raises(GallicaServerError) as exc_info:
        _transport(handler, clock=clock, retries=2).get("https://example.test/")

    assert exc_info.value.status_code == 503
    assert attempts == 3
    assert clock.sleeps == [1.0, 2.0]


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, GallicaHTTPError),
        (401, GallicaAccessError),
        (403, GallicaAccessError),
        (404, GallicaNotFoundError),
        (410, GallicaGoneError),
        (500, GallicaServerError),
    ],
)
def test_non_retryable_statuses_raise_typed_errors_immediately(
    status: int, error_type: type[GallicaHTTPError]
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status)

    with pytest.raises(error_type) as exc_info:
        _transport(handler, retries=5).get("https://example.test/path")

    assert type(exc_info.value) is error_type
    assert exc_info.value.status_code == status
    assert exc_info.value.url == "https://example.test/path"
    assert attempts == 1


def test_json_error_body_exposes_service_reference_and_message() -> None:
    body = (
        b'{"status":500,"error":"INTERNAL_SERVER_ERROR",'
        b'"message":"An error occured while performing query.","reference":"4dab3de3"}'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=body, headers={"Content-Type": "application/json"})

    with pytest.raises(GallicaServerError) as exc_info:
        _transport(handler).get("https://example.test/")

    assert exc_info.value.reference == "4dab3de3"
    assert exc_info.value.detail == "An error occured while performing query."
    assert "An error occured" in str(exc_info.value)


def test_cloudflare_challenge_is_reported_as_blocked_and_not_retried() -> None:
    attempts = 0
    page = b"<!DOCTYPE html><title>Attention Required! | Cloudflare</title>"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            403, content=page, headers={"Content-Type": "text/html", "Server": "cloudflare"}
        )

    with pytest.raises(GallicaBlockedError) as exc_info:
        _transport(handler, retries=3).get("https://example.test/")

    assert isinstance(exc_info.value, GallicaAccessError)
    assert attempts == 1


def test_challenge_header_is_detected_even_on_retryable_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"cf-mitigated": "challenge"})

    with pytest.raises(GallicaBlockedError):
        _transport(handler, retries=3).get("https://example.test/")


def test_successful_redirect_to_anti_bot_page_is_reported_as_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/doc.texteBrut":
            return httpx.Response(302, headers={"Location": "https://example.test/search/altcha"})
        return httpx.Response(
            200, content=b"<html><altcha-widget></altcha-widget></html>",
            headers={"Content-Type": "text/html"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    transport = Transport(client=client, intervals={}, sleeper=lambda _: None)
    with pytest.raises(GallicaBlockedError):
        transport.get("https://example.test/doc.texteBrut")


def test_declared_oversized_success_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 10, headers={"Content-Length": "999999999999"})

    with pytest.raises(GallicaResponseError, match="larger than"):
        _transport(handler, max_response_bytes=100).get("https://example.test/")


def test_streamed_oversized_success_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 101)

    with pytest.raises(GallicaResponseError, match="larger than"):
        _transport(handler, max_response_bytes=100).get("https://example.test/")


def test_oversized_error_body_keeps_the_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"x" * 500)

    with pytest.raises(GallicaNotFoundError):
        _transport(handler, max_response_bytes=100).get("https://example.test/")


def test_rate_limiter_applies_global_and_bucket_spacing() -> None:
    clock = FakeClock()
    limiter = RateLimiter(
        {"global": 1.0, "search": 6.0},
        image_bytes_per_minute=None,
        clock=clock,
        sleeper=clock.sleep,
    )

    limiter.acquire("search")
    limiter.acquire("metadata")
    limiter.acquire("search")
    assert clock.sleeps == [1.0, 5.0]


def test_rate_limiter_cooldown_delays_every_bucket() -> None:
    clock = FakeClock()
    limiter = RateLimiter({}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    limiter.cooldown(4.0)
    limiter.acquire("anything")
    assert clock.sleeps == [4.0]
    with pytest.raises(ValueError):
        limiter.cooldown(float("inf"))


def test_rate_limiter_gives_concurrent_threads_distinct_slots() -> None:
    clock = FakeClock()
    lock = threading.Lock()
    limiter = RateLimiter({"global": 2.0}, image_bytes_per_minute=None, clock=clock)
    waits: list[float] = []

    def reserve() -> None:
        wait = limiter.reserve("search")
        with lock:
            waits.append(wait)

    threads = [threading.Thread(target=reserve) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(waits) == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0]


def test_image_byte_budget_waits_for_the_window_to_clear() -> None:
    clock = FakeClock()
    budget = 10_000_000
    limiter = RateLimiter({}, image_bytes_per_minute=budget, clock=clock, sleeper=clock.sleep)

    limiter.record_transfer("iiif_image", 4_000_000, limiter.acquire("iiif_image"))
    clock.now += 10
    limiter.record_transfer("iiif_image", 4_000_000, limiter.acquire("iiif_image"))
    clock.now += 5
    limiter.acquire("search")
    limiter.record_transfer("search", 90_000_000)
    assert clock.sleeps == []

    limiter.acquire("iiif_image")  # 8 MB, and 4 more expected
    assert clock.sleeps == [45.0]


def test_transport_records_image_bytes_with_its_limiter() -> None:
    clock = FakeClock()
    limiter = RateLimiter({}, image_bytes_per_minute=100, clock=clock, sleeper=clock.sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"\xff\xd8\xff" + b"0" * 197)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    transport = Transport(client=client, limiter=limiter, sleeper=clock.sleep)
    transport.get("https://example.test/a.jpg", bucket="iiif_image")
    transport.get("https://example.test/b.jpg", bucket="iiif_image")
    assert clock.sleeps == [60.0]


def test_transports_share_the_process_limiter_by_default() -> None:
    first = Transport()
    second = Transport()
    try:
        assert first.limiter is second.limiter is shared_rate_limiter()
        assert first.limiter.intervals == dict(DEFAULT_INTERVALS)
    finally:
        first.close()
        second.close()


def test_default_intervals_stay_under_published_quotas() -> None:
    assert DEFAULT_INTERVALS["global"] >= 0.4
    assert DEFAULT_INTERVALS["search"] >= 6.0
    assert DEFAULT_INTERVALS["alto"] >= 10.0
    assert DEFAULT_INTERVALS["text_document"] >= 10.0


@pytest.mark.parametrize(
    "exception",
    [
        httpx.ConnectError("x"),
        httpx.ReadTimeout("x"),
        httpx.RemoteProtocolError("x"),
        httpx.ProxyError("x"),
    ],
)
def test_no_httpx_transport_exception_escapes(exception: httpx.TransportError) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        exception.request = request
        raise exception

    with pytest.raises(GallicaError) as exc_info:
        _transport(handler, retries=0).get("https://example.test/")
    assert not isinstance(exc_info.value, httpx.HTTPError)


def test_transport_constructor_rejects_invalid_settings() -> None:
    with pytest.raises(ValueError, match="timeout"):
        Transport(timeout=0)
    with pytest.raises(ValueError, match="retries"):
        Transport(retries=-1)
    with pytest.raises(ValueError, match="retries"):
        Transport(retries=True)
    with pytest.raises(ValueError, match="intervals"):
        Transport(intervals={"text": -1})
    with pytest.raises(TypeError, match="intervals"):
        Transport(intervals={"text": True})
    with pytest.raises(ValueError, match="max_retry_wait"):
        Transport(max_retry_wait=float("nan"))
    with pytest.raises(ValueError, match="max_response_bytes"):
        Transport(max_response_bytes=0)
    with pytest.raises(ValueError, match="either limiter or intervals"):
        Transport(limiter=RateLimiter(), intervals={})
    with pytest.raises(ValueError, match="user_agent"):
        Transport(user_agent=" ")
    with pytest.raises(ValueError, match="image_bytes_per_minute"):
        RateLimiter(image_bytes_per_minute=0)


def test_redirect_loop_is_reported_as_a_gallica_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "/loop"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    transport = Transport(client=client, intervals={}, sleeper=lambda _: None)
    with pytest.raises(GallicaResponseError, match="redirects"):
        transport.get("https://example.test/start")


def test_undecodable_body_is_reported_as_a_response_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"notgzip", headers={"Content-Encoding": "gzip"})

    with pytest.raises(GallicaResponseError, match="decoded"):
        _transport(handler).get("https://example.test/")


def test_successful_page_mentioning_challenge_scripts_is_not_blocked() -> None:
    page = b'<html><script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>hello</html>'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=page, headers={"Content-Type": "text/html"})

    assert _transport(handler).get("https://example.test/").content == page


def test_rate_limit_error_applies_the_whole_retry_after_to_the_shared_limiter() -> None:
    clock = FakeClock()
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(429, headers={"Retry-After": "86400"})

    transport = _transport(handler, clock=clock, max_retry_wait=30.0)
    with pytest.raises(GallicaRateLimitError) as first:
        transport.get("https://example.test/")
    assert first.value.retry_after == 86400
    assert transport.limiter.pause_remaining() == 86400
    # The next call does not send a request during the pause, nor wait beyond
    # max_retry_wait: it says how long remains.
    with pytest.raises(GallicaRateLimitError) as second:
        transport.get("https://example.test/again")
    assert second.value.retry_after == 86400
    assert len(sent) == 1
    assert clock.sleeps == []


def test_a_request_waiting_for_its_slot_does_not_leave_during_a_new_pause() -> None:
    clock = FakeClock()
    limiter = RateLimiter({"global": 1.0}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    limiter.acquire("search")
    start = clock.now

    def sleep_and_pause(seconds: float) -> None:
        limiter._sleep = clock.sleep  # only the first wait is interrupted
        limiter.cooldown(30.0)
        clock.sleep(seconds)

    limiter._sleep = sleep_and_pause
    limiter.acquire("search")
    assert clock.now >= start + 30.0


def test_a_shorter_pause_does_not_shorten_the_current_one() -> None:
    clock = FakeClock()
    limiter = RateLimiter({}, image_bytes_per_minute=None, clock=clock, sleeper=clock.sleep)
    limiter.cooldown(60.0)
    limiter.cooldown(5.0)
    assert limiter.pause_remaining() == 60.0
    limiter.acquire("search")
    assert clock.sleeps == [60.0]


@pytest.mark.parametrize(("status", "retryable"), [(500, False), (501, False), (502, True), (503, True), (504, True), (505, False)])
def test_server_errors_are_retryable_only_when_transient(status: int, retryable: bool) -> None:
    error = GallicaServerError("failed", status_code=status, url="https://example.test/")
    assert error.retryable is retryable


def test_a_response_sent_drop_by_drop_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()

    class Drops(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            while True:
                clock.now += 30
                yield b"x"

    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Drops()))
    )
    monkeypatch.setattr("gallica.transport.time.monotonic", clock)
    transport = Transport(
        client=client, retries=0, intervals={}, sleeper=clock.sleep, max_transfer_seconds=100
    )
    with pytest.raises(GallicaConnectionError, match="still incomplete after 100 s"):
        transport.get("https://example.test/")


def test_a_client_that_does_not_say_who_asks_gets_the_user_agent_of_the_sdk() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return httpx.Response(200)

    mock = httpx.MockTransport(handler)
    for client in (
        httpx.Client(transport=mock),
        httpx.Client(transport=mock, headers={"User-Agent": "mine/1.0"}),
    ):
        Transport(client=client, intervals={}).get("https://example.test/")
    assert seen == [USER_AGENT, "mine/1.0"]


@pytest.mark.parametrize("header", ["0", "0.2", "Wed, 21 Oct 2015 07:28:00 GMT"])
def test_the_gateway_is_never_asked_again_at_once(header: str) -> None:
    clock = FakeClock()
    sent: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(clock.now)
        return httpx.Response(429, headers={"Retry-After": header})

    with pytest.raises(GallicaRateLimitError):
        _transport(handler, clock=clock, retries=3).get("https://example.test/")
    assert [after - before for before, after in pairwise(sent)] == [1, 2, 4]


def test_a_refused_certificate_is_not_retried() -> None:
    clock = FakeClock()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        try:
            raise ssl.SSLCertVerificationError("unable to get local issuer certificate")
        except ssl.SSLError as exc:
            raise httpx.ConnectError(str(exc), request=request) from exc

    with pytest.raises(GallicaConnectionError, match="issuer certificate") as raised:
        _transport(handler, clock=clock, retries=3).get("https://example.test/")
    assert (attempts, clock.sleeps, raised.value.retryable) == (1, [], False)
