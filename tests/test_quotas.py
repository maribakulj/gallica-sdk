"""The SDK pacing is derived from the quotas published by the BnF on api.bnf.fr."""

from __future__ import annotations

import math
from typing import Any

import httpx
import pytest
from fake_alto import alto as fake_alto

from gallica import DEFAULT_INTERVALS, Gallica, quotas
from gallica.transport import DEFAULT_IMAGE_BYTES_PER_MINUTE, RateLimiter

# Values of https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica
# (read on 2026-12-09), in requests per minute and per public IP address.
PUBLISHED = {
    "global": 150,
    "search": 10,
    "categories": 10,
    "image_precomputed": 50,
    "text_document": 6,
    "text_view": 20,
    "alto": 6,
    "iiif_image": 100,
    "iiif_info": 100,
    "iiif_manifest": 5,
    "iiif_toc": 5,
    "iiif_supplementing": 5,
    "iiif_alto": 5,
    "iiif_olr": 5,
    "iiif_epub": 5,
    "iiif_daisy": 5,
}


def test_published_table_is_sourced_dated_and_complete() -> None:
    assert quotas.QUOTAS_SOURCE.startswith("https://api.bnf.fr/")
    assert quotas.QUOTAS_DATE == "2026-12-09"
    assert dict(quotas.PUBLISHED_REQUESTS_PER_MINUTE) == PUBLISHED
    assert quotas.PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE == 15_000_000


def test_published_table_is_read_only() -> None:
    with pytest.raises(TypeError):
        quotas.PUBLISHED_REQUESTS_PER_MINUTE["global"] = 1000  # type: ignore[index]
    with pytest.raises(TypeError):
        DEFAULT_INTERVALS["global"] = 0.0  # type: ignore[index]


@pytest.mark.parametrize("bucket", sorted(PUBLISHED))
def test_default_pacing_never_exceeds_ninety_percent_of_a_published_quota(bucket: str) -> None:
    requests_per_minute = 60.0 / DEFAULT_INTERVALS[bucket]
    assert requests_per_minute <= PUBLISHED[bucket] * 0.9 + 1e-9


@pytest.mark.parametrize("bucket", sorted(PUBLISHED))
def test_no_minute_exceeds_a_published_quota(bucket: str) -> None:
    """The departures themselves, as a counter on the gateway would see them: whatever
    the minute, at most the published number; 90 % of it over ten minutes."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    limiter = RateLimiter(
        image_bytes_per_minute=None, clock=lambda: now[0], sleeper=sleep
    )
    departures: list[float] = []
    while now[0] < 600:
        limiter.acquire(bucket)
        departures.append(now[0])
    for start in departures:
        minute = [moment for moment in departures if start <= moment < start + 60 - 1e-6]
        assert len(minute) <= PUBLISHED[bucket]
    sustained = [moment for moment in departures if moment < 600 - 1e-6]
    assert len(sustained) <= math.ceil(PUBLISHED[bucket] * 0.9 * 10)


def test_image_byte_budget_uses_decimal_megabytes() -> None:
    assert DEFAULT_IMAGE_BYTES_PER_MINUTE == 13_500_000
    assert DEFAULT_IMAGE_BYTES_PER_MINUTE < 15_000_000 < 15 * 1024 * 1024


def test_document_bucket_has_no_individual_quota() -> None:
    assert "document" in quotas.GLOBAL_ONLY_BUCKETS
    assert "document" not in DEFAULT_INTERVALS


@pytest.mark.parametrize("share", [0.25, 0.5, 1.0])
def test_share_scales_every_interval(share: float) -> None:
    intervals = quotas.intervals_for(share)
    for bucket, limit in PUBLISHED.items():
        assert math.isclose(intervals[bucket], 60.0 / (limit * share))
    assert quotas.image_bytes_for(share) == math.floor(15_000_000 * share)


@pytest.mark.parametrize("share", [0, -0.1, 1.01, math.inf, math.nan])
def test_share_outside_zero_one_is_refused(share: float) -> None:
    with pytest.raises(ValueError):
        quotas.intervals_for(share)
    with pytest.raises(ValueError):
        quotas.image_bytes_for(share)


@pytest.mark.parametrize("share", [True, "0.5", None])
def test_share_must_be_a_number(share: Any) -> None:
    with pytest.raises(TypeError):
        quotas.intervals_for(share)


class RecordingTransport:
    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.buckets: list[str] = []

    def get(self, url: str, *, params: Any = None, bucket: str = "global") -> httpx.Response:
        self.buckets.append(bucket)
        return self.response

    def close(self) -> None:
        pass


def _xml(body: bytes, content_type: str = "application/xml") -> httpx.Response:
    request = httpx.Request("GET", "https://openapi.bnf.fr/")
    return httpx.Response(
        200, content=body, headers={"content-type": content_type}, request=request
    )


def test_iiif_presentation_resources_use_their_own_envelopes() -> None:
    transport = RecordingTransport(_xml(fake_alto(10)))
    gallica = Gallica(transport=transport)  # type: ignore[arg-type]
    gallica.document("bpt6k5738219s").page(10).iiif_alto()
    gallica.document("bpt6k5738219s").page(10).alto()
    assert transport.buckets == ["iiif_alto", "alto"]
