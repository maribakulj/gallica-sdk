"""Synchronous HTTP transport: pacing, bounded retries and typed errors."""

from __future__ import annotations

import json
import logging
import math
import re
import ssl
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
    GallicaRedirectError,
    GallicaResponseError,
    GallicaServerError,
)
from .ids import check_character_is_valid
from .limiting import LimiterBackend, MemoryLimiterBackend, Reservation
from .quotas import image_bytes_for, intervals_for

USER_AGENT = f"gallica-sdk/{__version__} (+https://github.com/maribakulj/gallica-sdk)"
_APPLICATION_RE = re.compile(r"[!-~][ -~]{0,99}")

#: One record per response (DEBUG) and per retry (WARNING); see docs/journalisation.md.
#: The library adds no handler beyond :class:`logging.NullHandler`.
logger = logging.getLogger("gallica")
logger.addHandler(logging.NullHandler())


def user_agent_for(application: str | None, base: str = USER_AGENT) -> str:
    """``base`` followed by an optional application identifier (``mon-projet/1.2``)."""
    if application is None:
        return base
    if not isinstance(application, str) or not _APPLICATION_RE.fullmatch(application):
        raise ValueError("application must be 1 to 100 printable ASCII characters")
    return f"{base} {application}"


#: Default spacing, in seconds, between two requests of a bucket, derived from the
#: quotas published by the BnF (:mod:`gallica.quotas`) with a safety share of 90 %.
#: ``global`` applies to every request; the other keys add a per-operation spacing.
#: The ``document`` bucket (OAIRecord, Pagination, Toc, Issues, ContentSearch) has
#: no published individual quota and is only spaced by ``global``.
DEFAULT_INTERVALS: Mapping[str, float] = MappingProxyType(intervals_for())
#: Default volume budget for IIIF Image transfers, in bytes per rolling minute
#: (90 % of the published 15 MB, decimal units).
DEFAULT_IMAGE_BYTES_PER_MINUTE = image_bytes_for()
#: Buckets whose transferred volume counts against the image byte budget. Precomputed
#: images are a separate service, paced by request count (``image_precomputed``).
IMAGE_BUCKETS = frozenset({"iiif_image"})
DEFAULT_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
#: Longest shared pause taken from a ``Retry-After``, in seconds: an absurd value must
#: not freeze a limiter whose state outlives the process.
MAX_PAUSE_SECONDS = 86_400.0
_MAX_REDIRECTS = 5
_ARK_IN_URL_RE = re.compile(r"ark:/\d{5}/([a-z0-9]+)(?:/f(\d+))?", re.IGNORECASE)

_RETRY_STATUSES = frozenset({429, 502, 503, 504})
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
    "janv": 1,
    "jan": 1,
    "fevr": 2,
    "fev": 2,
    "mars": 3,
    "mar": 3,
    "avr": 4,
    "mai": 5,
    "juin": 6,
    "juil": 7,
    "aout": 8,
    "sept": 9,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_LOCALIZED_DATE_RE = re.compile(
    r"(?P<day>\d{1,2})\s+(?P<month>[^\W\d_]+)\.?\s+(?P<year>\d{4})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
)


def _certificate_refused(exc: BaseException) -> bool:
    """Whether the server's certificate is why a request failed: the configuration of
    this machine (a proxy, a missing authority), which trying again does not change."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, ssl.SSLCertVerificationError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _check_interval(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"rate-limit intervals must be numbers ({name!r})")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"rate-limit intervals must be finite and >= 0 ({name!r})")


def _named_resources(url: httpx.URL) -> set[tuple[str, str | None]]:
    """The documents, and their view, that a service URL names: ``ark:/…/<name>[/f<n>]``
    anywhere in it, or the ``O`` and ``Deb`` parameters of the ALTO service."""
    text = " ".join((url.path, *url.params.values()))
    found = {(name.lower(), view or None) for name, view in _ARK_IN_URL_RE.findall(text)}
    if url.params.get("O"):
        found.add((url.params["O"].lower(), url.params.get("Deb")))
    return found


#: Counted in advance for an image, at least: a tenth of the published budget, so that one
#: image up to twice as large as expected still fits in it.
_LEAST_EXPECTED_BYTES = 1_500_000
#: The next image is expected to be at most as large as the largest of these.
_IMAGE_SIZES_KEPT = 8


class RateLimiter:
    """Thread-safe request pacing, meant to be shared by every client of a process.

    Each request reserves the next free slot of the ``global`` bucket and of its own
    bucket, then sleeps until that slot. Image buckets additionally wait until one more
    image fits in ``image_bytes_per_minute`` with those of the last minute. Its size is
    not known before it is received: the largest of the last images (at least 1.5 MB)
    is counted in advance, then replaced by the real size.

    The state lives in a backend (:mod:`gallica.limiting`): in memory by default,
    for the threads of one process; :class:`~gallica.limiting.SQLiteLimiterBackend`
    shares it between the processes of one machine. ``clock`` is the clock of the
    default memory backend; a backend given explicitly has its own.
    """

    def __init__(
        self,
        intervals: Mapping[str, float] | None = None,
        *,
        image_bytes_per_minute: int | None = DEFAULT_IMAGE_BYTES_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        backend: LimiterBackend | None = None,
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
        if backend is not None and clock is not time.monotonic:
            raise ValueError("pass the clock to the backend, not to RateLimiter")
        self.intervals: dict[str, float] = dict(selected)
        self.image_bytes_per_minute = image_bytes_per_minute
        self.backend: LimiterBackend = backend or MemoryLimiterBackend(clock=clock)
        self._sleep = sleeper
        self._image_sizes: dict[str, deque[int]] = {
            bucket: deque(maxlen=_IMAGE_SIZES_KEPT) for bucket in IMAGE_BUCKETS
        }

    def _reserve(self, bucket: str) -> Reservation:
        keys = ("global", bucket) if bucket != "global" else ("global",)
        if bucket not in IMAGE_BUCKETS or self.image_bytes_per_minute is None:
            return self.backend.reserve(keys, self.intervals, None)
        budget = self.image_bytes_per_minute
        # Copied at once: another thread may record a size meanwhile.
        expected = min(max((_LEAST_EXPECTED_BYTES, *self._image_sizes[bucket])), budget)
        return self.backend.reserve(keys, self.intervals, budget, expected)

    def reserve(self, bucket: str) -> float:
        """Reserve the next slot for ``bucket`` and return the seconds to wait for it."""
        return self._reserve(bucket).wait

    def acquire(self, bucket: str) -> str | None:
        """Block until a request of ``bucket`` may be sent. For an image, return the name
        of its transfer, to give to :meth:`record_transfer`.

        Admission is decided when the request leaves, not when its slot was
        reserved: if a pause (:meth:`cooldown`) started while this request was
        waiting for its slot, a new slot is reserved after the pause. No request
        leaves during a pause.
        """
        while True:
            reservation = self._reserve(bucket)
            if reservation.wait > 0:
                self._sleep(reservation.wait)
            if self.backend.admitted(reservation.epoch):
                return reservation.transfer
            if reservation.transfer is not None:
                self.backend.record_transfer(0, reservation.transfer)

    def cooldown(self, seconds: float) -> None:
        """Delay every request of this limiter, including those already waiting,
        by at least ``seconds`` (at most :data:`MAX_PAUSE_SECONDS`, one day)."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("cooldown must be finite and >= 0")
        self.backend.cooldown(min(seconds, MAX_PAUSE_SECONDS))

    def pause_remaining(self) -> float:
        """Return the seconds left in the current pause (0 when there is none)."""
        return self.backend.pause_remaining()

    def record_transfer(self, bucket: str, size: int, transfer: str | None = None) -> None:
        """Count ``size`` transferred bytes against the image budget, in place of those
        counted in advance for that ``transfer`` (see :meth:`acquire`)."""
        if bucket not in IMAGE_BUCKETS or self.image_bytes_per_minute is None:
            return
        if size > 0:
            self._image_sizes[bucket].append(size)
        if size > 0 or transfer is not None:
            self.backend.record_transfer(size, transfer)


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
            (_FRENCH_MONTHS[key] for key in (name, name[:4], name[:3]) if key in _FRENCH_MONTHS),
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
        seconds = float(value)
        return seconds if math.isfinite(seconds) else None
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
    except (ValueError, RecursionError):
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
    if status == 404:
        mistyped = sorted(
            name
            for name, _ in _named_resources(response.url)
            if not check_character_is_valid(name)
        )
        if mistyped:
            suffix += (
                f" (the last character of {', '.join(mistyped)} is not its check character: "
                "mistyped ARK?)"
            )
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


def _log_response(response: httpx.Response, bucket: str, attempt: int, seconds: float) -> None:
    if not logger.isEnabledFor(logging.DEBUG):
        return
    logger.debug(
        "GET %s -> %s (%d bytes, %.3f s)",
        response.request.url,
        response.status_code,
        len(response.content),
        seconds,
        extra={
            "gallica_event": "response",
            "gallica_url": str(response.request.url),
            "gallica_bucket": bucket,
            "gallica_status": response.status_code,
            "gallica_bytes": len(response.content),
            "gallica_seconds": round(seconds, 3),
            "gallica_attempt": attempt + 1,
        },
    )


def _log_retry(
    url: str, bucket: str, attempt: int, status: int | None, delay: float, reason: str | None
) -> None:
    logger.warning(
        "retrying %s after %s, in %.1f s (attempt %d)",
        url,
        status if status is not None else reason,
        delay,
        attempt + 2,
        extra={
            "gallica_event": "retry",
            "gallica_url": url,
            "gallica_bucket": bucket,
            "gallica_status": status,
            "gallica_delay": round(delay, 3),
            "gallica_attempt": attempt + 2,
        },
    )


class Transport:
    """Small synchronous HTTP transport with shared pacing and bounded retries.

    ``retries`` counts extra attempts after a connection failure or an HTTP 429,
    502, 503 or 504. A ``Retry-After`` longer than ``max_retry_wait`` is not waited
    for: :class:`~gallica.GallicaRateLimitError` is raised instead. Other HTTP
    errors are raised immediately as :class:`~gallica.GallicaHTTPError` subclasses.

    ``timeout`` bounds each read and write; ``max_transfer_seconds`` the whole body, which
    a server could otherwise send byte by byte for ever.

    ``sleeper`` is used for retry back-off and, when ``intervals`` is given, for the
    private limiter built from it; the shared default limiter always uses
    :func:`time.sleep`. Pass ``limiter=`` to control pacing completely.

    ``intervals`` replaces the whole default pacing for this client alone: no quota is
    shared with the other clients, and images have no byte budget any more. Build a
    :class:`RateLimiter` to keep one.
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
        max_transfer_seconds: float = 600.0,
        user_agent: str = USER_AGENT,
        application: str | None = None,
    ) -> None:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and > 0")
        if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 10:
            raise ValueError("retries must be an integer between 0 and 10")
        if not math.isfinite(max_transfer_seconds) or max_transfer_seconds <= 0:
            raise ValueError("max_transfer_seconds must be finite and > 0")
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
        user_agent = user_agent_for(application, user_agent)
        #: The ``User-Agent`` sent with every request, unless the ``client`` given has its own.
        self.user_agent = user_agent

        if limiter is not None:
            self.limiter = limiter
        elif intervals is not None:
            self.limiter = RateLimiter(intervals, image_bytes_per_minute=None, sleeper=sleeper)
        else:
            self.limiter = _SHARED_LIMITER

        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            headers={"User-Agent": user_agent, "Accept": "*/*"},
        )
        self._retries = retries
        self._sleep = sleeper
        self._max_retry_wait = max_retry_wait
        self._max_response_bytes = max_response_bytes
        self._max_transfer_seconds = max_transfer_seconds

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @staticmethod
    def _backoff(attempt: int) -> float:
        return float(min(2**attempt, 8))

    def _retry_after(self, response: httpx.Response, attempt: int) -> float:
        """What the gateway asks for, and never an immediate retry: its conditions of use
        rule them out, so ``Retry-After: 0`` or a past date waits like a missing one."""
        delay = parse_retry_after(response.headers.get("Retry-After"))
        if delay is None:
            return self._backoff(attempt)
        return max(delay, min(self._backoff(attempt), self._max_retry_wait)) if delay < 1 else delay

    def _too_large(self, declared: str | None) -> bool:
        if declared is None or not declared.isascii() or not declared.isdigit():
            return False
        limit = str(self._max_response_bytes)
        digits = declared.lstrip("0") or "0"
        return len(digits) > len(limit) or (len(digits) == len(limit) and digits > limit)

    def _send(
        self, url: str, params: Mapping[str, Any] | None, bucket: str, transfer: str | None
    ) -> httpx.Response:
        """Send one request, already admitted, and read its whole body."""
        streamed: httpx.Response | None = None
        received = 0
        try:
            request = self._client.build_request("GET", url, params=params)
            if request.headers.get("User-Agent", "").startswith("python-httpx/"):
                # A client given by the caller that does not say who is asking.
                request.headers["User-Agent"] = self.user_agent
            deadline = time.monotonic() + self._max_transfer_seconds
            # Redirections are checked one by one (see _follow), whatever the client does.
            streamed = self._client.send(request, stream=True, follow_redirects=False)
            chunks: list[bytes] = []
            oversized = self._too_large(streamed.headers.get("Content-Length"))
            if not oversized:
                for chunk in streamed.iter_bytes():
                    received += len(chunk)
                    if received > self._max_response_bytes:
                        oversized = True
                        break
                    if time.monotonic() > deadline:
                        raise GallicaConnectionError(
                            f"{request.url} still incomplete after "
                            f"{self._max_transfer_seconds:.0f} s"
                        )
                    chunks.append(chunk)
        except httpx.InvalidURL as exc:
            raise ValueError(f"invalid URL {url!r}: {exc}") from exc
        except httpx.DecodingError as exc:
            raise GallicaResponseError(f"response body of {request.url} cannot be decoded") from exc
        except httpx.RequestError as exc:
            what = "could not reach" if streamed is None else "connection lost while reading"
            raise GallicaConnectionError(
                f"{what} {request.url}: {exc}", retryable=not _certificate_refused(exc)
            ) from exc
        finally:
            if streamed is not None:
                streamed.close()
                received = streamed.num_bytes_downloaded or received
            self.limiter.record_transfer(bucket, received, transfer)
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
            extensions=streamed.extensions,
        )

    @staticmethod
    def _redirect_target(response: httpx.Response) -> httpx.URL:
        """Where a redirection leads, if it may be followed: same gateway, same
        document and view. Raise :class:`GallicaRedirectError` otherwise."""
        location = response.headers["Location"]
        source = response.request.url
        target = source.join(location)  # an unreadable one is refused by httpx itself
        if "/altcha" in target.path.lower():
            raise GallicaBlockedError(
                f"request was intercepted by an anti-bot challenge: {source}",
                status_code=response.status_code,
                url=str(source),
            )
        same_origin = source.host == target.host and (
            (source.scheme, source.port) == (target.scheme, target.port)
            or (source.scheme, source.port, target.scheme, target.port)
            == ("http", None, "https", None)
        )
        named = _named_resources(target)
        if same_origin and named == _named_resources(source):
            return target
        names = sorted({name for name, _ in named})
        what = "another host" if not same_origin else "another resource"
        raise GallicaRedirectError(
            f"HTTP {response.status_code} for {source}: redirected to {what}, {target}",
            status_code=response.status_code,
            url=str(source),
            location=str(target),
            ark=names[0] if len(names) == 1 else None,
        )

    def _follow(
        self, url: str, params: Mapping[str, Any] | None, bucket: str, transfer: str | None
    ) -> httpx.Response:
        """Send the request, then its redirections within the same resource, each one
        paced like a request."""
        response = self._send(url, params, bucket, transfer)
        for _ in range(_MAX_REDIRECTS):
            if not response.has_redirect_location:
                return response
            target = self._redirect_target(response)
            transfer = self.limiter.acquire(bucket)
            response = self._send(str(target), None, bucket, transfer)
        if response.has_redirect_location:
            raise GallicaResponseError(f"too many redirects for {url}")
        return response

    def wait_for_pause(self, longest: float) -> bool:
        """Sleep until the pause the gateway asked for is over and return ``True``, or
        return ``False`` at once when more than ``longest`` seconds remain.

        For callers that work for hours, like :meth:`Corpus.fetch
        <gallica.corpus.Corpus.fetch>`; :meth:`get` itself never waits longer than
        ``max_retry_wait``.
        """
        remaining = self.limiter.pause_remaining()
        if remaining > longest:
            return False
        if remaining > 0:
            logger.warning(
                "the gateway asked for a pause: waiting %.0f s",
                remaining,
                extra={"gallica_event": "pause", "gallica_delay": round(remaining, 3)},
            )
            self._sleep(remaining)
        return True

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        bucket: str = "default",
    ) -> httpx.Response:
        """Send one paced GET request and return the successful response."""
        for attempt in range(self._retries + 1):
            remaining = self.limiter.pause_remaining()
            if remaining > self._max_retry_wait:
                # The gateway asked every client to wait longer than this caller accepts.
                raise GallicaRateLimitError(
                    f"the gateway asked to wait {remaining:.0f} s more, beyond max_retry_wait",
                    status_code=429,
                    url=url,
                    retry_after=remaining,
                )
            transfer = self.limiter.acquire(bucket)
            started = time.monotonic()
            try:
                response = self._follow(url, params, bucket, transfer)
            except GallicaConnectionError as exc:
                delay = min(self._backoff(attempt), self._max_retry_wait)
                if attempt >= self._retries or not exc.retryable:
                    raise
                _log_retry(url, bucket, attempt, None, delay, str(exc))
                self._sleep(delay)
                continue
            _log_response(response, bucket, attempt, time.monotonic() - started)

            if response.is_success and not _is_challenge(response):
                return response
            if response.status_code not in _RETRY_STATUSES or _is_challenge(response):
                raise http_error(response)

            delay = self._retry_after(response, attempt)
            if delay > self._max_retry_wait or attempt >= self._retries:
                if response.status_code == 429:
                    # The whole pause asked by the gateway applies to every client of
                    # the limiter, even when this caller does not wait for it.
                    self.limiter.cooldown(delay)
                raise http_error(
                    response, retry_after=parse_retry_after(response.headers.get("Retry-After"))
                )
            _log_retry(url, bucket, attempt, response.status_code, delay, None)
            if response.status_code == 429:
                # Every client sharing the limiter backs off, not only this one.
                self.limiter.cooldown(delay)
            else:
                self._sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover
