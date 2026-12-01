from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import Gallica
    from .document import Document


@dataclass(frozen=True, slots=True)
class Periodical:
    _gallica: Gallica
    ark: str

    def issue(self, when: date) -> Document | None:
        """Resolve a unique issue, return None for absence, or raise on ambiguity."""
        issue_ark = self._gallica._issue_for_date(self.ark, when)
        if issue_ark is None:
            return None
        return self._gallica.document(issue_ark)

    def issues(self, year: int) -> tuple[tuple[date, Document], ...]:
        """Enumerate distinct date/document pairs reported for the requested year."""
        return tuple(
            (when, self._gallica.document(ark))
            for when, ark in self._gallica._issues_for_year(self.ark, year)
        )

    def issues_on(self, when: date) -> tuple[Document, ...]:
        """Return all distinct issues reported for one date, in service order."""
        return tuple(document for day, document in self.issues(when.year) if day == when)
