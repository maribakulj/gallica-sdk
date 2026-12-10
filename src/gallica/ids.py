"""Lossless references to Gallica resources: an ARK name and its qualifiers.

:func:`gallica.ark.normalize_ark` keeps only the ARK name. :class:`ResourceRef`
keeps everything a Gallica link says — view (``f10``), view range (``f1n10``),
format (``.item``, ``.texteBrut``, ``.thumbnail``…), periodical dates
(``/date``, ``/date1840``, ``/date184001``, ``/date18400102``), query string and
fragment — and gives it back unchanged, as an ``https`` permalink.

Gallica ARK names end with a NOID check character computed over the name
(alphabet ``0123456789bcdfghjkmnpqrstvwxz``): :func:`check_character_is_valid`
catches most typos before any request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ark import normalize_ark
from .routes import PERMALINK_BASE

NAAN = "12148"
_NOID_ALPHABET = "0123456789bcdfghjkmnpqrstvwxz"
_QUALIFIER_RE = re.compile(
    r"(?:/f(?P<view>\d+)(?:n(?P<count>\d+))?)?"
    r"(?:/date(?P<date>\d{4}(?:\d{2}){0,2})?(?P<dated>(?<=date)|(?<=\d)))?"
    r"(?P<suffix>\.[A-Za-z][^?#]*)?"
    r"(?P<query>\?[^#]*)?"
    r"(?P<fragment>#.*)?"
)


def noid_check_character(name_without_check: str) -> str:
    """Return the NOID check character of an ARK name without its last character."""
    total = sum(
        position * (_NOID_ALPHABET.index(char) if char in _NOID_ALPHABET else 0)
        for position, char in enumerate(name_without_check, start=1)
    )
    return _NOID_ALPHABET[total % len(_NOID_ALPHABET)]


def check_character_is_valid(name: str) -> bool:
    """Whether the last character of an ARK name is its NOID check character."""
    return len(name) > 1 and noid_check_character(name[:-1]) == name[-1]


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """A Gallica resource: an ARK name plus the qualifiers of the link it came from."""

    ark: str
    view: int | None = None
    #: ``n`` of ``f<view>n<count>``: number of views from ``view``.
    view_count: int | None = None
    #: ``True`` for ``/date`` (all years); the year or full date otherwise.
    date: str | bool | None = None
    #: Format suffix with its dot, and the options Gallica puts after it: ``.item``,
    #: ``.texteBrut``, ``.item.zoom``, ``.item.r=Etretat`` (the terms searched)…
    suffix: str | None = None
    #: Query string with its ``?``, kept as received.
    query: str | None = None
    #: Fragment with its ``#``, kept as received.
    fragment: str | None = None

    @classmethod
    def parse(cls, value: str, *, verify_check_character: bool = True) -> ResourceRef:
        """Parse a bare name, an ``ark:/12148/…`` URI or a Gallica or gateway URL."""
        ark = normalize_ark(value)
        if verify_check_character and not check_character_is_valid(ark):
            raise ValueError(
                f"{ark!r} does not end with its check character "
                f"({noid_check_character(ark[:-1])!r} expected): mistyped ARK?"
            )
        text = value.strip()
        rest = text[text.index(ark) + len(ark) :]
        match = _QUALIFIER_RE.fullmatch(rest)
        if match is None:
            raise ValueError(f"Unsupported qualifiers after the ARK: {rest!r}")
        date: str | bool | None = None
        if "/date" in rest:
            date = match["date"] or True
        return cls(
            ark=ark,
            view=int(match["view"]) if match["view"] else None,
            view_count=int(match["count"]) if match["count"] else None,
            date=date,
            suffix=match["suffix"],
            query=match["query"],
            fragment=match["fragment"],
        )

    @property
    def qualifiers(self) -> str:
        """Everything after the ARK name, as in the original link."""
        parts = []
        if self.view is not None:
            parts.append(f"/f{self.view}" + (f"n{self.view_count}" if self.view_count else ""))
        if self.date is not None:
            parts.append("/date" + ("" if self.date is True else str(self.date)))
        if self.suffix:
            parts.append(self.suffix)
        if self.query:
            parts.append(self.query)
        if self.fragment:
            parts.append(self.fragment)
        return "".join(parts)

    @property
    def uri(self) -> str:
        """``ark:/12148/<name>`` followed by the qualifiers."""
        return f"ark:/{NAAN}/{self.ark}{self.qualifiers}"

    def permalink(self) -> str:
        """The Gallica permalink of this resource."""
        return f"{PERMALINK_BASE}/{self.uri}"

    def __str__(self) -> str:
        return self.uri
