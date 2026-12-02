"""Conservative checks for traversal of mutable offset-paginated services."""
from __future__ import annotations

import hashlib
import json

from .exceptions import GallicaResponseError


def validate_page(
    *, service: str, start: int, total: int, count: int, maximum: int
) -> None:
    if count > maximum:
        raise GallicaResponseError(f"{service} returned more items than requested/allowed")
    if count and start + count - 1 > total:
        raise GallicaResponseError(f"{service} page exceeds advertised total")
    if not count and start <= total:
        raise GallicaResponseError(f"{service} empty page before advertised total")


class TraversalGuard:
    """Detect observable inconsistencies; not a snapshot or deduplication engine."""

    def __init__(self, service: str) -> None:
        self._service = service
        self._total: int | None = None
        self._seen: set[bytes] = set()

    def observe(
        self, *, start: int, total: int, records: list[object], maximum: int
    ) -> None:
        validate_page(
            service=self._service, start=start, total=total,
            count=len(records), maximum=maximum,
        )
        if self._total is not None and total != self._total:
            raise GallicaResponseError(
                f"{self._service} advertised total changed during traversal: "
                f"{self._total} -> {total}; completeness cannot be established"
            )
        self._total = total
        if records:
            encoded = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            fingerprint = hashlib.sha256(encoded.encode("utf-8")).digest()
            if fingerprint in self._seen:
                raise GallicaResponseError(
                    f"{self._service} repeated result page; completeness cannot be established"
                )
            self._seen.add(fingerprint)
