"""Exhaustive SRU walks with a report (roadmap E2).

A walk requests the pages of a query in order and checks, as it goes, that the
service keeps its word: same total, pages that follow each other
(``nextRecordPosition``), no record seen twice, no early end. Once the walk is
over — exhausted, stopped at ``limit`` or interrupted by an error — ``report``
says what was obtained and how far it can be trusted.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from .exceptions import GallicaError, GallicaIncompleteResultsError
from .models import DublinCoreRecord, SearchRecord, SearchResults


class SearchStatus(StrEnum):
    #: As many records as announced were received, none twice, and the total did not
    #: change. The service gives no stable order: a record that left the index while
    #: another entered it during the walk cannot be seen.
    COMPLETE = "complete"
    #: The walk stopped at its ``limit``: the query has more records than received.
    LIMITED = "limited"
    #: Every record was received, but the total had changed when recounted at the end:
    #: the index moved during the walk, so the set may not be the current one.
    COMPLETE_WITH_DRIFT = "complete_with_drift"
    #: The walk is interrupted before the announced total (an error was raised).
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
    #: ``startRecord`` of the first record asked for.
    start_record: int = 1
    #: Position to pass as ``start_record`` to go on from where an interrupted or
    #: limited walk stopped; ``None`` when nothing remains.
    next_record: int | None = None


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
    """Iterator over every record of an SRU query; ``report`` says how it went.

    A failed request (connection, 5xx, long pause) raises and leaves the walk where
    it was: asking for the next record again sends the same page again. An
    incoherence between pages (:class:`GallicaIncompleteResultsError`) is final: it is
    raised again at each call. An interrupted walk never looks like a finished one.
    """

    def __init__(
        self,
        fetch: Fetch,
        *,
        query: str,
        collapsing: bool | None,
        limit: int | None,
        page_size: int,
        strict: bool = False,
        start_record: int = 1,
    ) -> None:
        self._fetch = fetch
        self._query = query
        self._collapsing = collapsing
        self._limit = limit
        self._page_size = page_size
        self._strict = strict
        self._first = start_record
        self._start_record = start_record
        self._started_at: str | None = None
        self._announced: int | None = None
        self._received = 0
        self._seen: set[str] = set()
        self._page: deque[SearchRecord] = deque()
        self._last_page_read = False
        self._ended = False
        self._fatal: GallicaIncompleteResultsError | None = None
        #: ``None`` until the walk has ended or been interrupted by an error.
        self.report: SearchReport | None = None

    def __iter__(self) -> SearchWalk:
        return self

    def __next__(self) -> DublinCoreRecord:
        return self.next_item().dublin_core

    def next_item(self) -> SearchRecord:
        """The next record with its position, ARK and extra data."""
        if self._started_at is None:
            self._started_at = _now()
        if self._fatal is not None:
            raise self._fatal
        if self._ended:
            raise StopIteration
        try:
            return self._next()
        except StopIteration:
            self._ended = True
            raise
        except GallicaError as error:
            if isinstance(error, GallicaIncompleteResultsError):
                self._fatal = error
            if self.report is None or self.report.status is not SearchStatus.INCOMPLETE:
                self._finish(SearchStatus.INCOMPLETE, None, (f"{type(error).__name__}: {error}",))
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
        position = self._first + self._received
        announced = self._announced
        self.report = SearchReport(
            query=self._query,
            collapsing=self._collapsing,
            limit=self._limit,
            started_at=self._started_at or _now(),
            finished_at=_now(),
            total_at_start=announced,
            total_at_end=total_at_end,
            received=self._received,
            status=status,
            anomalies=anomalies,
            start_record=self._first,
            next_record=position if announced is None or position <= announced else None,
        )

    def _incomplete(self, message: str) -> GallicaIncompleteResultsError:
        return GallicaIncompleteResultsError(
            message, expected=self._expected(), received=self._received
        )

    def _expected(self) -> int:
        """Records this walk should return, once the total is known."""
        assert self._announced is not None
        available = max(0, self._announced - self._first + 1)
        return available if self._limit is None else min(self._limit, available)

    def _next(self) -> SearchRecord:
        while not self._page:
            if self._last_page_read or self._received == self._limit:
                self._end()
                raise StopIteration
            self._read_page()
        if self._received == self._limit:
            self._end()
            raise StopIteration
        self._received += 1
        self.report = None  # an interrupted walk that goes on is not interrupted any more
        return self._page.popleft()

    def _read_page(self) -> None:
        """Ask for the next page and check it against the previous ones."""
        requested = (
            self._page_size
            if self._limit is None
            else min(self._page_size, self._limit - self._received)
        )
        page = self._fetch(self._start_record, requested)
        if self._announced is None:
            self._announced = page.total
        announced = self._announced
        if page.total != announced:
            raise self._incomplete(
                f"SRU total changed from {announced} to {page.total} during the traversal"
            )
        # A record of any earlier page coming back means the pages overlap or the
        # index changed during the walk: results would be duplicated or missing.
        # Identical records within one page are kept: the service returned them
        # for distinct positions.
        keys = {_record_key(item) for item in page.items}
        if keys & self._seen:
            raise self._incomplete(
                f"SRU returned a record of an earlier page (startRecord={self._start_record}); "
                "pages overlap, so results would be duplicated or missing"
            )
        self._seen |= keys
        self._page.extend(page.items)
        self._start_record += len(page.items)
        self._last_page_read = not page.items or self._start_record > announced

    def _end(self) -> None:
        """The last record has been given: check the counts and write the report."""
        assert self._announced is not None
        announced, expected = self._announced, self._expected()
        if self._received < expected:
            raise self._incomplete(
                f"SRU announced {announced} records but stopped after {self._received}"
            )
        if self._first + self._received <= announced:
            self._finish(SearchStatus.LIMITED, None, ())
            return
        if self._limit is not None:
            self._finish(SearchStatus.COMPLETE, None, ())
            return
        # Ask the total again once the last page is in, and compare.
        total = self._fetch(1, 1).total
        if total == announced:
            self._finish(SearchStatus.COMPLETE, total, ())
            return
        anomaly = f"total changed from {announced} to {total} by the end of the walk"
        if self._strict:
            self._finish(SearchStatus.INCOMPLETE, total, (anomaly,))
            raise GallicaIncompleteResultsError(
                f"SRU {anomaly} (strict mode)", expected=total, received=self._received
            )
        self._finish(SearchStatus.COMPLETE_WITH_DRIFT, total, (anomaly,))
