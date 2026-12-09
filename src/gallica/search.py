"""Exhaustive SRU walks with a report (roadmap E2).

A walk requests the pages of a query in order and checks, as it goes, that the
service keeps its word: same total, pages that follow each other
(``nextRecordPosition``), no record seen twice, no early end. Once the walk is
over — exhausted, stopped at ``limit`` or interrupted by an error — ``report``
says what was obtained and how far it can be trusted.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from .exceptions import GallicaIncompleteResultsError
from .models import DublinCoreRecord, SearchRecord, SearchResults


class SearchStatus(StrEnum):
    #: Every announced record was received once; the total did not change.
    COMPLETE = "complete"
    #: Every record was received, but the total had changed when recounted at the end:
    #: the index moved during the walk, so the set may not be the current one.
    COMPLETE_WITH_DRIFT = "complete_with_drift"
    #: The walk ended before the announced total (an error was raised).
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class SearchReport:
    query: str
    collapsing: bool | None
    limit: int | None
    #: UTC times, ISO 8601.
    started_at: str
    finished_at: str
    total_at_start: int | None
    #: Total recounted after the last page (exhaustive walks only).
    total_at_end: int | None
    received: int
    status: SearchStatus
    anomalies: tuple[str, ...] = ()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _record_key(item: SearchRecord) -> str:
    """Identify a record: its ARK, or its whole Dublin Core when it has none."""
    if item.ark is not None:
        return f"ark:{item.ark}"
    if item.extra.get("uri"):
        return f"uri:{item.extra['uri']}"
    arks = item.dublin_core.gallica_arks
    return f"ark:{arks[0]}" if arks else repr(sorted(item.dublin_core.fields.items()))


Fetch = Callable[[int, int], SearchResults]


class SearchWalk(Iterator[DublinCoreRecord]):
    """Iterator over every record of an SRU query; ``report`` is set once it ends."""

    def __init__(
        self,
        fetch: Fetch,
        *,
        query: str,
        collapsing: bool | None,
        limit: int | None,
        page_size: int,
        strict: bool = False,
    ) -> None:
        self._fetch = fetch
        self._query = query
        self._collapsing = collapsing
        self._limit = limit
        self._page_size = page_size
        self._strict = strict
        self._started_at: str | None = None
        self._announced: int | None = None
        self._received = 0
        self._items: Iterator[SearchRecord] = self._walk()
        #: ``None`` until the walk has ended.
        self.report: SearchReport | None = None

    def __iter__(self) -> SearchWalk:
        return self

    def __next__(self) -> DublinCoreRecord:
        return self.next_item().dublin_core

    def next_item(self) -> SearchRecord:
        """The next record with its position, ARK and extra data."""
        if self._started_at is None:
            self._started_at = _now()
        try:
            return next(self._items)
        except GallicaIncompleteResultsError as error:
            if self.report is None:
                self._finish(SearchStatus.INCOMPLETE, None, (str(error),))
            raise

    def items(self) -> Iterator[SearchRecord]:
        """Iterate over the remaining records as :class:`SearchRecord`."""
        while True:
            try:
                yield self.next_item()
            except StopIteration:
                return

    def _finish(
        self, status: SearchStatus, total_at_end: int | None, anomalies: tuple[str, ...]
    ) -> None:
        self.report = SearchReport(
            query=self._query,
            collapsing=self._collapsing,
            limit=self._limit,
            started_at=self._started_at or _now(),
            finished_at=_now(),
            total_at_start=self._announced,
            total_at_end=total_at_end,
            received=self._received,
            status=status,
            anomalies=anomalies,
        )

    def _incomplete(self, message: str, expected: int) -> GallicaIncompleteResultsError:
        return GallicaIncompleteResultsError(message, expected=expected, received=self._received)

    def _walk(self) -> Iterator[SearchRecord]:
        limit = self._limit
        start_record = 1
        seen: set[str] = set()
        while True:
            if limit is not None and self._received >= limit:
                self._finish(SearchStatus.COMPLETE, None, ())
                return
            requested = (
                self._page_size if limit is None else min(self._page_size, limit - self._received)
            )
            page = self._fetch(start_record, requested)
            if self._announced is None:
                self._announced = page.total
            announced = self._announced
            expected = announced if limit is None else min(limit, announced)
            if page.total != announced:
                raise self._incomplete(
                    f"SRU total changed from {announced} to {page.total} during the traversal",
                    expected,
                )
            # A record of any earlier page coming back means the pages overlap or the
            # index changed during the walk: results would be duplicated or missing.
            # Identical records within one page are kept: the service returned them
            # for distinct positions.
            keys = {_record_key(item) for item in page.items}
            if keys & seen:
                raise self._incomplete(
                    f"SRU returned a record of an earlier page (startRecord={start_record}); "
                    "pages overlap, so results would be duplicated or missing",
                    expected,
                )
            seen |= keys
            for item in page.items:
                if limit is not None and self._received >= limit:
                    break
                self._received += 1
                yield item
            start_record += len(page.items)
            if not page.items or start_record > announced:
                if self._received < expected:
                    raise self._incomplete(
                        f"SRU announced {announced} records but stopped after {self._received}",
                        expected,
                    )
                break
        self._recount()

    def _recount(self) -> None:
        """Ask the total again once the last page is in, and compare."""
        assert self._announced is not None
        if self._limit is not None:
            self._finish(SearchStatus.COMPLETE, None, ())
            return
        total = self._fetch(1, 1).total
        if total == self._announced:
            self._finish(SearchStatus.COMPLETE, total, ())
            return
        anomaly = f"total changed from {self._announced} to {total} by the end of the walk"
        if self._strict:
            self._finish(SearchStatus.INCOMPLETE, total, (anomaly,))
            raise GallicaIncompleteResultsError(
                f"SRU {anomaly} (strict mode)", expected=total, received=self._received
            )
        self._finish(SearchStatus.COMPLETE_WITH_DRIFT, total, (anomaly,))
