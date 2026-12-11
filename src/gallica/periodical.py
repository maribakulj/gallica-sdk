from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .client import Gallica
    from .document import Document

DatePrecision = Literal["day", "month", "year", "unknown"]

#: ``02 janvier 1840``; the parts that are not known are left out (``  1925``).
_LABEL_RE = re.compile(r"(?:(?P<day>\d{1,2})(?:er)?\s+)?(?:(?P<month>[^\W\d_]+)\s+)?(?P<year>\d{4})\b")


def date_precision(label: str) -> DatePrecision:
    """What the label of an issue says of its date.

    The service always gives a day of the year, 1 when it only knows the year: the label
    alone tells an almanac of 1925 from an issue of 1 January 1925 (observed, December
    2026).
    """
    match = _LABEL_RE.match(label.strip())
    if match is None:
        return "unknown"
    if match["month"] is None:
        return "year" if match["day"] is None else "unknown"
    return "month" if match["day"] is None else "day"


_MONTHS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)


def label_date(label: str) -> date | None:
    """The day a label gives, when it can be read (``02 janvier 1840``)."""
    match = _LABEL_RE.match(label.strip())
    if match is None or match["day"] is None or (match["month"] or "").lower() not in _MONTHS:
        return None
    month = _MONTHS.index(match["month"].lower()) + 1
    try:
        return date(int(match["year"]), month, int(match["day"]))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Issue:
    """One issue, as the Issues service lists it."""

    document: Document = field(repr=False)
    ark: str
    #: Label as served: ``02 janvier 1840``, or ``1925`` for a yearly publication.
    label: str
    year: int
    #: Day of publication; ``None`` when the label does not give a day.
    date: date | None
    #: What the label gives: ``day``, ``month``, ``year``, or ``unknown``.
    precision: DatePrecision
    #: Why the day cannot be trusted (the label and the service give two days): ``date``
    #: is then ``None`` and ``precision`` ``unknown``. ``None`` for nearly every issue.
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class IssueList:
    """Every issue of a periodical, compared with the total the service announces."""

    issues: tuple[Issue, ...]
    #: ``totalIssues``; ``None`` when the service does not give it.
    announced: int | None

    def __iter__(self) -> Iterator[Issue]:
        return iter(self.issues)

    def __len__(self) -> int:
        return len(self.issues)

    @property
    def arks(self) -> tuple[str, ...]:
        """The issues, ready for :meth:`Gallica.corpus`."""
        return tuple(dict.fromkeys(issue.ark for issue in self.issues))

    @property
    def complete(self) -> bool | None:
        """Whether there are as many issues as announced; ``None`` when unknown."""
        return None if self.announced is None else len(self.issues) == self.announced


@dataclass(frozen=True, slots=True)
class Periodical:
    """A periodical title, whose issues are resolved through the Issues service."""

    _gallica: Gallica = field(repr=False, compare=False)
    ark: str

    def years(self) -> tuple[int, ...]:
        """Return the years for which Gallica lists issues."""
        return self._gallica._issue_years(self.ark)[0]

    def issues(self, year: int) -> tuple[Issue, ...]:
        """Return every issue listed for ``year``, in service order."""
        return self._gallica._issues_for_year(self.ark, year)

    def all_issues(self) -> IssueList:
        """Return every issue of every year, and whether the count is the one announced.

        One request for the years, then one per year.
        """
        years, announced = self._gallica._issue_years(self.ark)
        return IssueList(tuple(issue for year in years for issue in self.issues(year)), announced)

    def issues_on(self, when: date) -> tuple[Issue, ...]:
        """Return all issues published on one day (several editions are possible).

        An issue dated only by its month or year is never among them: find it with
        :meth:`issues`. When no issue has that day but some of the year have a day that
        cannot be trusted (:attr:`Issue.problem`), raises
        :class:`~gallica.GallicaResponseError` rather than say that there is none.
        """
        return self._gallica._issues_on(self.ark, when)

    def issue(self, when: date) -> Issue | None:
        """Return the issue published on ``when``, or ``None`` when there is none.

        Raises :class:`~gallica.GallicaAmbiguousIssueError` when several issues share
        that day; use :meth:`issues_on` to get all of them.
        """
        return self._gallica._issue_for_date(self.ark, when)
