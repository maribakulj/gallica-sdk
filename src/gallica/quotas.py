"""Quotas published by the BnF for the Gallica APIs of the ``openapi.bnf.fr`` gateway.

The values below are copied from the public reference page and dated. They are
data, not tuning: the default pacing of :class:`~gallica.RateLimiter` is derived
from them by :func:`intervals_for`, which keeps a safety margin (``share``)
because the global ceiling is shared by every application behind one public IP
address and the gateway counters may lag slightly.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType

#: Public reference page for the values of this module.
QUOTAS_SOURCE = "https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica"
#: Date on which the values were read from :data:`QUOTAS_SOURCE`.
QUOTAS_DATE = "2026-12-09"

#: Published limits, in requests per minute and per public IP address, by bucket.
#: ``global`` is the ceiling shared by every Gallica API of the gateway. Each IIIF
#: Presentation resource has its own envelope. Operations without an individual
#: quota (OAIRecord, Pagination, Toc, Issues, ContentSearch) use the ``document``
#: bucket, which is only bound by ``global``.
PUBLISHED_REQUESTS_PER_MINUTE: Mapping[str, int] = MappingProxyType(
    {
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
)

#: Published IIIF Image v3 transfer limit, in bytes per minute and per public IP
#: address. The reference page uses decimal units: 15 MB = 15,000,000 bytes.
PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE = 15_000_000

#: Published IIIF Image v3 rendering limits: at most 1500 px per side (larger
#: requests are scaled down proportionally), and percentages capped at 50 % (``max``
#: is treated as ``pct:50``).
IIIF_MAX_SIDE = 1500
IIIF_MAX_PERCENT = 50

#: Buckets that are paced only by ``global`` (no individual published quota).
GLOBAL_ONLY_BUCKETS = frozenset({"document"})

#: Default fraction of each published limit used by the SDK.
DEFAULT_SHARE = 0.9


def _check_share(share: float) -> None:
    if isinstance(share, bool) or not isinstance(share, int | float):
        raise TypeError("share must be a number")
    if not math.isfinite(share) or not 0 < share <= 1:
        raise ValueError("share must be greater than 0 and at most 1")


def intervals_for(share: float = DEFAULT_SHARE) -> dict[str, float]:
    """Return the minimal spacing, in seconds, between two requests of each bucket.

    Each interval is ``60 / (published limit × share)``: with the default share of
    0.9, the SDK uses at most 90 % of every published quota.
    """
    _check_share(share)
    return {
        bucket: 60.0 / (limit * share) for bucket, limit in PUBLISHED_REQUESTS_PER_MINUTE.items()
    }


def image_bytes_for(share: float = DEFAULT_SHARE) -> int:
    """Return the IIIF Image byte budget per rolling minute for ``share``."""
    _check_share(share)
    return math.floor(PUBLISHED_IIIF_IMAGE_BYTES_PER_MINUTE * share)
