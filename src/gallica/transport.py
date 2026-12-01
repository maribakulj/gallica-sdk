from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import httpx

from ._version import __version__
from .exceptions import GallicaError

_RETRYABLE = {429, 500, 502, 503, 504}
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
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        selected = _POLICY_INTERVALS if intervals is None else intervals
        if any(not math.isfinite(value) or value < 0 for value in selected.values()):
            raise ValueError("rate-limit intervals must be finite and >= 0")
        self._intervals = dict(selected)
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
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and > 0")
        if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 10:
            raise ValueError("retries must be an integer between 0 and 10")
        if not math.isfinite(max_retry_wait) or max_retry_wait < 0:
            raise ValueError("max_retry_wait must be finite and >= 0")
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

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        bucket: str = "default",
    ) -> httpx.Response:
        last_response: httpx.Response | None = None
        for attempt in range(self._retries + 1):
            if self._limiter is not None:
                self._limiter.acquire(url, bucket, max_cooldown_wait=self._max_retry_wait)
            else:
                self._throttle(bucket)
            try:
                response = self._client.get(url, params=params)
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
