from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import httpx

from ._version import __version__
from .exceptions import GallicaError

_RETRYABLE = {429, 500, 502, 503, 504}
_DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
_DEFAULT_IMAGE_WINDOW_BYTES = 10_000_000
_IMAGE_WINDOW_SECONDS = 60.0
# Conservative client policy, not a declaration of provider quotas.
# The shared process coordinator applies all applicable intervals cumulatively.
_POLICY_INTERVALS = {
    "global": 1.0,
    "search": 6.1,
    "document": 10.1,
    "iiif-presentation": 12.5,
    "text": 12.5,
    "iiif_hd": 12.5,
}


def _family(url: str) -> str | None:
    path = urlsplit(url).path.lower()
    if path in {"/sru", "/services/categories"}:
        return "search"
    if path.startswith("/services/") or path == "/requestdigitalelement":
        return "document"
    if path.startswith("/iiif/"):
        return "iiif-presentation" if path.endswith("/manifest.json") else "iiif-image"
    if path.endswith(".textebrut"):
        return "text"
    return None


class RequestLimiter:
    """Process-local cumulative pacing; share one instance across transports.

    Reservations are serialized using a monotonic clock. No distributed/IP-wide
    quota guarantee is made. Clock and sleeper injection are for offline tests.
    """

    def __init__(
        self,
        *,
        intervals: Mapping[str, float] | None = None,
        image_window_bytes: int | None = _DEFAULT_IMAGE_WINDOW_BYTES,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        selected = _POLICY_INTERVALS if intervals is None else intervals
        if any(not math.isfinite(value) or value < 0 for value in selected.values()):
            raise ValueError("rate-limit intervals must be finite and >= 0")
        if image_window_bytes is not None and (
            isinstance(image_window_bytes, bool)
            or not isinstance(image_window_bytes, int)
            or image_window_bytes < 1
        ):
            raise ValueError("image_window_bytes must be a positive integer or None")
        self._intervals = dict(selected)
        self._image_window_bytes = image_window_bytes
        self._image_events: deque[tuple[float, int]] = deque()
        self._image_bytes = 0
        self._image_lock = Lock()
        self._clock = clock
        self._sleep = sleeper
        self._last: dict[str, float] = {}
        self._lock = Lock()
        self._blocked_until = 0.0

    def acquire(self, url: str, bucket: str, *, max_cooldown_wait: float = 60.0) -> None:
        if not math.isfinite(max_cooldown_wait) or max_cooldown_wait < 0:
            raise ValueError("max_cooldown_wait must be finite and >= 0")
        keys = {"global", bucket}
        family = _family(url)
        if family is not None:
            keys.add(family)
        while True:
            with self._lock:
                now = self._clock()
                if self._blocked_until - now > max_cooldown_wait:
                    raise GallicaError("shared HTTP 429 cooldown exceeds maximum wait")
                earliest = max(
                    [now, self._blocked_until]
                    + [
                        self._last[key] + self._intervals.get(key, 0.0)
                        for key in keys if key in self._last
                    ]
                )
                if earliest <= now:
                    for key in keys:
                        if self._intervals.get(key, 0.0) > 0:
                            self._last[key] = now
                    return
            # Recheck after waking; another client may reserve a slot or report 429.
            self._sleep(earliest - now)

    def defer(self, seconds: float) -> None:
        """A rate-limit response defers all clients sharing this policy."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("cooldown must be finite and >= 0")
        with self._lock:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)


    def _expire_image_events(self, now: float) -> None:
        while self._image_events and self._image_events[0][0] <= now - _IMAGE_WINDOW_SECONDS:
            _, size = self._image_events.popleft()
            self._image_bytes -= size

    @contextmanager
    def image_transfer(self, url: str) -> Iterator[None]:
        """Serialize metered IIIF Image attempts and admit against prior body volume.

        A response's size is not known in advance. The current attempt may cross
        the threshold; subsequent attempts wait for the rolling window to clear.
        """
        if self._image_window_bytes is None or _family(url) != "iiif-image":
            yield
            return
        with self._image_lock:
            while True:
                now = self._clock()
                self._expire_image_events(now)
                if self._image_bytes < self._image_window_bytes:
                    break
                self._sleep(self._image_events[0][0] + _IMAGE_WINDOW_SECONDS - now)
            yield

    def record_image_bytes(self, url: str, size: int) -> None:
        # Called within image_transfer's serialized scope, even on a failed read.
        if self._image_window_bytes is None or _family(url) != "iiif-image" or size == 0:
            return
        now = self._clock()
        self._expire_image_events(now)
        self._image_events.append((now, size))
        self._image_bytes += size


_SHARED_LIMITER = RequestLimiter()


class Transport:
    """Small synchronous HTTP transport with bounded retries and shared pacing."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout: float = 60.0,
        retries: int = 3,
        intervals: Mapping[str, float] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        limiter: RequestLimiter | None = None,
        max_retry_wait: float = 60.0,
        max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and > 0")
        if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 10:
            raise ValueError("retries must be an integer between 0 and 10")
        if not math.isfinite(max_retry_wait) or max_retry_wait < 0:
            raise ValueError("max_retry_wait must be finite and >= 0")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or max_response_bytes < 1
        ):
            raise ValueError("max_response_bytes must be a positive integer")
        if limiter is not None and intervals is not None:
            raise ValueError("provide either limiter or legacy intervals, not both")
        if intervals is not None and any(
            not math.isfinite(value) or value < 0 for value in intervals.values()
        ):
            raise ValueError("rate-limit intervals must be finite and >= 0")

        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    f"gallica-sdk/{__version__} "
                    "(+https://github.com/maribakulj/gallica-sdk)"
                ),
                "Accept": "*/*",
            },
        )
        self._retries = retries
        self._intervals = dict(intervals) if intervals is not None else {}
        self._limiter = limiter if limiter is not None else (
            _SHARED_LIMITER if intervals is None else None
        )
        self._last_call: dict[str, float] = {}
        self._sleep = sleeper
        self._max_retry_wait = max_retry_wait
        self._max_response_bytes = max_response_bytes

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _throttle(self, bucket: str) -> None:
        # Legacy explicit intervals remain useful for deterministic mock transports.
        interval = self._intervals.get(bucket, self._intervals.get("default", 0.0))
        last = self._last_call.get(bucket)
        if last is not None and interval > 0:
            remaining = interval - (time.monotonic() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_call[bucket] = time.monotonic()

    @staticmethod
    def _backoff(attempt: int) -> float:
        return 2.0 ** min(attempt, 3)

    @classmethod
    def _retry_after(cls, response: httpx.Response, attempt: int) -> float:
        raw = response.headers.get("Retry-After")
        if raw is not None:
            try:
                delay = float(raw)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(raw)
                except (TypeError, ValueError, OverflowError):
                    pass
                else:
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=UTC)
                    try:
                        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
                    except OverflowError:
                        return cls._backoff(attempt)
            else:
                if math.isfinite(delay):
                    return max(0.0, delay)
                # Refuse nonfinite positive waits rather than retrying early.
                if delay == math.inf:
                    return math.inf
        return cls._backoff(attempt)

    def _read_response(self, url: str, params: Mapping[str, Any] | None) -> httpx.Response:
        with self._client.stream("GET", url, params=params) as response:
            decoded = bytearray()
            received = 0
            # Mock transports may return already-buffered content. Count its
            # length conservatively when the transport has no wire-byte counter.
            buffered = response.is_stream_consumed
            if buffered:
                received = len(response.content)
            try:
                raw_length = response.headers.get("Content-Length", "")
                oversized = False
                if raw_length.isascii() and raw_length.isdecimal():
                    # Avoid int conversion limits for maliciously long headers.
                    significant = raw_length.lstrip("0") or "0"
                    maximum = str(self._max_response_bytes)
                    oversized = len(significant) > len(maximum) or (
                        len(significant) == len(maximum) and significant > maximum
                    )
                if not oversized:
                    for chunk in response.iter_bytes():
                        received += 0 if buffered else len(chunk)
                        if (
                            len(decoded) + len(chunk) > self._max_response_bytes
                            or response.num_bytes_downloaded > self._max_response_bytes
                        ):
                            oversized = True
                            break
                        decoded.extend(chunk)
                if oversized and response.is_success:
                    raise GallicaError("HTTP response exceeds maximum response bytes")
                # Oversized error bodies must not hide a 403 or suppress a 429
                # cooldown. Retain the status and headers, discard the body.
                extensions = dict(response.extensions)
                if oversized:
                    decoded.clear()
                    extensions["gallica_body_discarded"] = True
                # Reconstruct a buffered response with decoded content. Do not
                # decode Content-Encoding a second time; preserve original headers.
                headers = response.headers.copy()
                headers.pop("Content-Encoding", None)
                headers.pop("Content-Length", None)
                result = httpx.Response(
                    response.status_code,
                    headers=headers,
                    content=bytes(decoded),
                    request=response.request,
                    extensions=extensions,
                    history=response.history,
                    default_encoding=response.default_encoding,
                )
                result.headers = response.headers.copy()
                return result
            finally:
                if self._limiter is not None:
                    self._limiter.record_image_bytes(
                        url, response.num_bytes_downloaded or received
                    )

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        bucket: str = "default",
    ) -> httpx.Response:
        last_response: httpx.Response | None = None
        for attempt in range(self._retries + 1):
            try:
                transfer = (
                    self._limiter.image_transfer(url)
                    if self._limiter is not None else nullcontext()
                )
                with transfer:
                    if self._limiter is not None:
                        self._limiter.acquire(url, bucket, max_cooldown_wait=self._max_retry_wait)
                    else:
                        self._throttle(bucket)
                    response = self._read_response(url, params)
            except httpx.TransportError:
                delay = self._backoff(attempt)
                if attempt >= self._retries or delay > self._max_retry_wait:
                    raise
                self._sleep(delay)
                continue

            last_response = response
            if response.status_code not in _RETRYABLE:
                response.raise_for_status()
                return response
            delay = self._retry_after(response, attempt)
            if response.status_code == 429 and self._limiter is not None and math.isfinite(delay):
                self._limiter.defer(delay)
            # Do not shorten a valid Retry-After to force an earlier retry.
            # An excessive server wait returns the original HTTP error instead.
            if attempt >= self._retries or delay > self._max_retry_wait:
                response.raise_for_status()
            self._sleep(delay)

        assert last_response is not None
        last_response.raise_for_status()
        raise RuntimeError("unreachable")
