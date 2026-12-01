from __future__ import annotations

import re
from dataclasses import dataclass

_ARK_RE = re.compile(
    r"^(?:(?:https?://gallica\.bnf\.fr/)?ark:/12148/)?"
    r"(?P<id>[A-Za-z0-9]+)(?P<qualifier>[/.?#][^\s]*)?$"
)
_VIEW_RE = re.compile(r"/f([1-9][0-9]*)(?:\.item)?$")


@dataclass(frozen=True, slots=True)
class GallicaIdentifier:
    """Syntactic document identifier with its opaque qualifier preserved.

    Parsing does not establish that the resource or qualifier exists.
    """

    ark: str
    qualifier: str | None = None

    @property
    def uri(self) -> str:
        return f"ark:/12148/{self.ark}{self.qualifier or ''}"

    @property
    def view(self) -> int | None:
        """View number only for an unambiguous single-view selector."""
        match = _VIEW_RE.fullmatch(self.qualifier or "")
        return int(match.group(1)) if match is not None else None


def parse_identifier(value: str) -> GallicaIdentifier:
    """Parse a bare identifier, ARK URI or canonical Gallica URL losslessly."""
    match = _ARK_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError(f"Invalid Gallica ARK: {value!r}")
    return GallicaIdentifier(match.group("id"), match.group("qualifier"))


def normalize_ark(value: str) -> str:
    """Normalize an unqualified document ARK; never silently drop selectors."""
    identifier = parse_identifier(value)
    if identifier.qualifier is not None:
        raise ValueError(
            "qualified Gallica ARK is not a document identifier; "
            "use parse_identifier() and explicitly select the document or view"
        )
    return identifier.ark


def ark_uri(value: str) -> str:
    """Return a canonical unqualified document ARK URI."""
    return f"ark:/12148/{normalize_ark(value)}"
