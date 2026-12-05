from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from ._checks import check_date

if TYPE_CHECKING:
    from .client import Gallica
    from .document import Document


@dataclass(frozen=True, slots=True)
class Periodical:
    """A periodical title, whose issues are resolved through the Issues service."""

    _gallica: Gallica = field(repr=False, compare=False)
    ark: str

    def years(self) -> tuple[int, ...]:
        """Return the years for which Gallica lists issues."""
        return self._gallica._issue_years(self.ark)

    def issues(self, year: int) -> tuple[tuple[date, Document], ...]:
        """Return every ``(date, issue)`` listed for ``year``, in service order."""
        return tuple(
            (when, self._gallica.document(ark))
            for when, ark in self._gallica._issues_for_year(self.ark, year)
        )

    def issues_on(self, when: date) -> tuple[Document, ...]:
        """Return all issues published on one date (several editions are possible)."""
        when = check_date("when", when)
        return tuple(document for day, document in self.issues(when.year) if day == when)

    def issue(self, when: date) -> Document | None:
        """Return the issue published on ``when``, or ``None`` when there is none.

        Raises :class:`~gallica.GallicaError` when several issues share that date;
        use :meth:`issues_on` to get all of them.
        """
        issue_ark = self._gallica._issue_for_date(self.ark, when)
        if issue_ark is None:
            return None
        return self._gallica.document(issue_ark)
