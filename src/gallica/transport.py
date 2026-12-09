"""Synchronous HTTP transport: pacing, bounded retries and typed errors."""

from __future__ import annotations

import json
import math
import re
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import MappingProxyType
from typing import Any

import httpx

from ._version import __version__
from .exceptions import (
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
from .quotas import image_bytes_for, intervals_for

USER_AGENT = f"gallica-sdk/{__version__} (+https://github.com/maribakulj/gallica-sdk)"

#: Default spacing, in seconds, between two requests of a bucket, derived from the
#: quotas published by the BnF (:mod:`gallica.quotas`) with a safety share of 80 %.
#: ``global`` applies to every request; the other keys add a per-operation spacing.
#: The ``document`` bucket (OAIRecord, Pagination, Toc, Issues, ContentSearch) has
#: no published individual quota and is only spaced by ``global``.
DEFAULT_INTERVALS: Mapping[str, float] = MappingProxyType(intervals_for())
#: Default volume budget for IIIF Image transfers, in bytes per rolling minute
#: (80 % of the published 15 MB, decimal units).
DEFAULT_IMAGE_BYTES_PER_MINUTE = image_bytes_for()
#: Buckets whose transferred volume counts against the image byte budget. Precomputed
#: images are a separate service, paced by request count (``image_precomputed``).
IMAGE_BUCKETS = frozenset({"iiif_image"})
DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024

_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_BYTE_WINDOW_SECONDS = 60.0
# Page markers are only trusted on error statuses: a successful page proxied by a
# CDN may legitimately reference challenge scripts.
_CHALLENGE_MARKERS = (
    b"attention required! | cloudflare",
    b"cf-chl-",
    b"challenge-platform",
    b"just a moment...",
    b"altcha-widget",
    b"/search/altcha",
)
_DELTA_SECONDS_RE = re.compile(r"^\d+(?:\.\d+)?$")
_FRENCH_MONTHS = {
    "janv": 1, "jan": 1, "fevr": 2, "fev": 2, "mars": 3, "mar": 3, "avr": 4, "mai": 5,
    "juin": 6, "juil": 7, "aout": 8, "sept": 9, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_LOCALIZED_DATE_RE = re.compile(
    r"(?P<day>\d{1,2})\s+(?P<month>[^\W\d_]+)\.?\s+(?P<year>\d{4})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
)


def _check_interval(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"rate-limit intervals must be numbers ({name!r})")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"rate-limit intervals must be finite and >= 0 ({name!r})")


class RateLimiter:
    """Thread-safe request pacing, meant to be shared by every client of a process.

    Each request reserves the next free slot of the ``global`` bucket and of its own
    bucket, then sleeps until that slot. Image buckets additionally wait until the
    bytes transferred during the last minute fall under ``image_bytes_per_minute``.
    The limiter only coordinates one Python process; it is a courtesy, not a quota
    guarantee.
    """

    def __init__(
        self,
        intervals: Mapping[str, float] | None = None,
        *,
        image_bytes_per_minute: int | None = DEFAULT_IMAGE_BYTES_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        selected = DEFAULT_INTERVALS if intervals is None else intervals
        for name, value in selected.items():
            _check_interval(name, value)
        if image_bytes_per_minute is not None and (
            isinstance(image_bytes_per_minute, bool)
            or not isinstance(image_bytes_per_minute, int)
            or image_bytes_per_minute < 1
        ):
            raise ValueError("image_bytes_per_minute must be a positive integer or None")
        self.intervals: dict[str, float] = dict(selected)
        self.image_bytes_per_minute = image_bytes_per_minute
        self._clock = clock
        self._sleep = sleeper
        self._lock = threading.Lock()
        self._next_free: dict[str, float] = {}
        self._cooldown_until = 0.0
        self._transfers: deque[tuple[float, int]] = deque()

    def _byte_budget_ready(self, now: float) -> float:
        budget = self.image_bytes_per_minute
        if budget is None:
            return now
        while self._transfers and self._transfers[0][0] <= now - _BYTE_WINDOW_SECONDS:
            self._transfers.popleft()
        total = sum(size for _, size in self._transfers)
        ready = now
        for moment, size in self._transfers:
            if total < budget:
                break
            total -= size
            ready = moment + _BYTE_WINDOW_SECONDS
        return ready

    def reserve(self, bucket: str) -> float:
        """Reserve the next slot for ``bucket`` and return the seconds to wait for it."""
        keys = ("global", bucket) if bucket != "global" else ("global",)
        with self._lock:
            now = self._clock()
            slot = max(now, self._cooldown_until)
            for key in keys:
                slot = max(slot, self._next_free.get(key, now))
            if bucket in IMAGE_BUCKETS:
                slot = max(slot, self._byte_budget_ready(now))
            for key in keys:
                interval = self.intervals.get(key, 0.0)
                if interval > 0:
                    self._next_free[key] = slot + interval
            return slot - now

    def acquire(self, bucket: str) -> None:
        """Block until a request of ``bucket`` may be sent."""
        wait = self.reserve(bucket)
        if wait > 0:
            self._sleep(wait)

    def cooldown(self, seconds: float) -> None:
        """Delay every future request of this limiter by at least ``seconds``."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("cooldown must be finite and >= 0")
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, self._clock() + seconds)

    def record_transfer(self, bucket: str, size: int) -> None:
        """Count ``size`` transferred bytes against the image budget."""
        if bucket not in IMAGE_BUCKETS or size <= 0 or self.image_bytes_per_minute is None:
            return
        with self._lock:
            self._transfers.append((self._clock(), size))


_SHARED_LIMITER = RateLimiter()


def shared_rate_limiter() -> RateLimiter:
    """Return the process-wide limiter used by default by every :class:`Transport`."""
    return _SHARED_LIMITER


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _parse_retry_at(raw: str) -> datetime | None:
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, OverflowError, IndexError):
        parsed = None
    if parsed is None:
        match = _LOCALIZED_DATE_RE.search(raw)
        if match is None:
            return None
        name = _strip_accents(match["month"]).lower().rstrip(".")
        month = next(
            (
                _FRENCH_MONTHS[key]
                for key in (name, name[:4], name[:3])
                if key in _FRENCH_MONTHS
            ),
            None,
        )
        if month is None:
            return None
        try:
            parsed = datetime(
                int(match["year"]),
                month,
                int(match["day"]),
                int(match["hour"]),
                int(match["minute"]),
                int(match["second"]),
                tzinfo=UTC,
            )
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_retry_after(raw: str | None, *, now: datetime | None = None) -> float | None:
    """Return the delay requested by a ``Retry-After`` header, in seconds.

    Accepts delta-seconds, RFC 9110 HTTP dates and the day/month-localized dates some
    gateways emit. Returns ``None`` when the header is missing or unreadable.
    """
    if raw is None or not raw.strip():
        return None
    value = raw.strip()
    if value.startswith("-") and _DELTA_SECONDS_RE.match(value[1:]):
        return 0.0
    if _DELTA_SECONDS_RE.match(value):
        return float(value)
    retry_at = _parse_retry_at(value)
    if retry_at is None:
        return None
    reference = now or datetime.now(UTC)
    return max(0.0, (retry_at - reference).total_seconds())


def _is_challenge(response: httpx.Response) -> bool:
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if "/altcha" in response.url.path.lower():
        return True
    if response.is_success:
        return False
    content_type = response.headers.get("Content-Type", "").lower()
    if "html" not in content_type:
        return False
    prefix = response.content[:32768].lower()
    return any(marker in prefix for marker in _CHALLENGE_MARKERS)


def _error_details(response: httpx.Response) -> tuple[str | None, str | None]:
    """Return the service's ``(detail, reference)`` from a JSON error body, if any."""
    if not response.content or len(response.content) > 65536:
        return None, None
    try:
        payload: object = json.loads(response.content)
    except (ValueError, UnicodeDecodeError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    detail = payload.get("message")
    reference = payload.get("reference")
    return (
        detail[:300] if isinstance(detail, str) and detail else None,
        reference if isinstance(reference, str) and reference else None,
    )


def http_error(response: httpx.Response, *, retry_after: float | None = None) -> GallicaError:
    """Translate an unsuccessful (or challenged) response into a typed exception."""
    status = response.status_code
    url = str(response.url)
    if _is_challenge(response):
        return GallicaBlockedError(
            f"request was intercepted by an anti-bot challenge (HTTP {status}): {url}",
            status_code=status,
            url=url,
        )
    detail, reference = _error_details(response)
    suffix = f": {detail}" if detail else ""
    message = f"HTTP {status} for {url}{suffix}"
    if status == 429:
        return GallicaRateLimitError(
            message,
            status_code=status,
            url=url,
            retry_after=retry_after,
            reference=reference,
            detail=detail,
        )
    error_class: type[GallicaHTTPError]
    if status in (401, 403):
        error_class = GallicaAccessError
    elif status == 404:
        error_class = GallicaNotFoundError
    elif status == 410:
        error_class = GallicaGoneError
    elif status >= 500:
        error_class = GallicaServerError
    else:
        error_class = GallicaHTTPError
    return error_class(message, status_code=status, url=url, reference=reference, detail=detail)


class Transport:
    """Small synchronous HTTP transport with shared pacing and bounded retries.

    ``retries`` counts extra attempts after a connection failure or an HTTP 429,
    502, 503 or 504. A ``Retry-After`` longer than ``max_retry_wait`` is not waited
    for: :class:`~gallica.GallicaRateLimitError` is raised instead. Other HTTP
    errors are raised immediately as :class:`~gallica.GallicaHTTPError` subclasses.

    ``sleeper`` is used for retry back-off and, when ``intervals`` is given, for the
    private limiter built from it; the shared default limiter always uses
    :func:`time.sleep`. Pass ``limiter=`` to control pacing completely.
    """

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout: float = 60.0,
        retries: int = 3,
        limiter: RateLimiter | None = None,
        intervals: Mapping[str, float] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        max_retry_wait: float = 60.0,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        user_agent: str = USER_AGENT,
    ) -> None:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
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
            raise ValueError("pass either limiter or intervals, not both")
        if not user_agent.strip():
            raise ValueError("user_agent must not be empty")

        if limiter is not None:
            self.limiter = limiter
        elif intervals is not None:
            self.limiter = RateLimiter(intervals, image_bytes_per_minute=None, sleeper=sleeper)
        else:
            self.limiter = _SHARED_LIMITER

        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent, "Accept": "*/*"},
        )
        self._retries = retries
        self._sleep = sleeper
        self._max_retry_wait = max_retry_wait
        self._max_response_bytes = max_response_bytes

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @staticmethod
    def _backoff(attempt: int) -> float:
        return float(min(2**attempt, 8))

    @classmethod
    def _retry_after(cls, response: httpx.Response, attempt: int) -> float:
        delay = parse_retry_after(response.headers.get("Retry-After"))
        return cls._backoff(attempt) if delay is None else delay

    def _too_large(self, declared: str | None) -> bool:
        if declared is None or not declared.isascii() or not declared.isdigit():
            return False
        limit = str(self._max_response_bytes)
        digits = declared.lstrip("0") or "0"
        return len(digits) > len(limit) or (len(digits) == len(limit) and digits > limit)

    def _send(self, url: str, params: Mapping[str, Any] | None, bucket: str) -> httpx.Response:
        try:
            request = self._client.build_request("GET", url, params=params)
        except httpx.InvalidURL as exc:
            raise ValueError(f"invalid URL {url!r}: {exc}") from exc
        try:
            streamed = self._client.send(request, stream=True)
        except httpx.TooManyRedirects as exc:
            raise GallicaResponseError(f"too many redirects for {request.url}") from exc
        except httpx.DecodingError as exc:
            raise GallicaResponseError(f"response body of {request.url} cannot be decoded") from exc
        except httpx.RequestError as exc:
            raise GallicaConnectionError(f"could not reach {request.url}: {exc}") from exc
        chunks: list[bytes] = []
        received = 0
        oversized = self._too_large(streamed.headers.get("Content-Length"))
        try:
            if not oversized:
                for chunk in streamed.iter_bytes():
                    received += len(chunk)
                    if received > self._max_response_bytes:
                        oversized = True
                        break
                    chunks.append(chunk)
        except httpx.DecodingError as exc:
            raise GallicaResponseError(f"response body of {request.url} cannot be decoded") from exc
        except httpx.RequestError as exc:
            raise GallicaConnectionError(f"connection lost while reading {request.url}") from exc
        finally:
            streamed.close()
            self.limiter.record_transfer(bucket, streamed.num_bytes_downloaded or received)
        if oversized and streamed.is_success:
            raise GallicaResponseError(
                f"response larger than {self._max_response_bytes} bytes: {streamed.url}"
            )
        headers = streamed.headers.copy()
        for name in ("Content-Encoding", "Content-Length", "Transfer-Encoding"):
            headers.pop(name, None)
        return httpx.Response(
            streamed.status_code,
            headers=headers,
            content=b"" if oversized else b"".join(chunks),
            request=streamed.request,
            history=streamed.history,
            extensions=streamed.extensions,
        )

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        bucket: str = "default",
    ) -> httpx.Response:
        """Send one paced GET request and return the successful response."""
        for attempt in range(self._retries + 1):
            self.limiter.acquire(bucket)
            try:
                response = self._send(url, params, bucket)
            except GallicaConnectionError:
                delay = min(self._backoff(attempt), self._max_retry_wait)
                if attempt >= self._retries:
                    raise
                self._sleep(delay)
                continue

            if response.is_success and not _is_challenge(response):
                return response
            if response.status_code not in _RETRY_STATUSES or _is_challenge(response):
                raise http_error(response)

            delay = self._retry_after(response, attempt)
            if delay > self._max_retry_wait or attempt >= self._retries:
                if response.status_code == 429:
                    # Give other clients of the limiter a bounded pause before failing.
                    self.limiter.cooldown(min(delay, self._max_retry_wait))
                raise http_error(
                    response, retry_after=parse_retry_after(response.headers.get("Retry-After"))
                )
            if response.status_code == 429:
                # Every client sharing the limiter backs off, not only this one.
                self.limiter.cooldown(delay)
            else:
                self._sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover
