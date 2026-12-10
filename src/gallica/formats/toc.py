"""Tables of contents served as TEI (pure parser, roadmap E6).

A Gallica TOC is a TEI ``table`` whose rows hold a title (``seg``) and a link
(``xref``) to the image of the page: ``from="FOREIGN (5738219/000014.TIF)"``
designates view 14; the text of the link (``1``) is the printed page number.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_TARGET_RE = re.compile(r"FOREIGN\s*\(\s*(\d+)/0*(\d+)\.[A-Za-z0-9]+\s*\)")
_ID_RE = re.compile(r"tdm\.(\d+)")


class TocFormatError(ValueError):
    """The TEI table of contents cannot be read."""


@dataclass(frozen=True, slots=True)
class TocEntry:
    title: str
    #: Printed page number as given by the link text (``"1"``, ``"XII"``).
    page_label: str | None
    #: View the entry points to, read from the image name of the link.
    view: int | None
    #: Depth of the entry in the table (1 for top-level ``div0``).
    level: int
    #: ``seg/@n`` (``int.000001``).
    entry_id: str | None


@dataclass(frozen=True, slots=True)
class TeiToc:
    #: Numeric part of ``text/@id`` (``tdm.5738219``): the ARK number of the document.
    document_number: str | None
    #: Numeric document part of every link target (``5738219`` in ``5738219/000014.TIF``).
    target_numbers: tuple[str, ...]
    entries: tuple[TocEntry, ...]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]  # pragma: no mutate


def _text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


def _rows(root: ET.Element) -> list[tuple[ET.Element, int]]:
    """Every ``row`` in document order, with its level (no recursion: a hostile file
    may be nested deeper than Python's stack)."""
    found: list[tuple[ET.Element, int]] = []
    pending = [(child, 1) for child in reversed(root)]
    while pending:
        element, depth = pending.pop()
        name = _local(element.tag)
        if name == "row":
            found.append((element, depth))
            continue
        if re.fullmatch(r"div\d", name):
            depth = int(name[3]) + 1
        pending.extend((child, depth) for child in reversed(element))
    return found


def read_tei_toc(root: ET.Element) -> TeiToc:
    """Read the entries of a parsed TEI table of contents."""
    if _local(root.tag) not in {"TEI.2", "TEI"}:
        raise TocFormatError(f"unexpected XML root {_local(root.tag)!r}")
    document_number: str | None = None
    for element in root.iter():
        if _local(element.tag) == "text":
            match = _ID_RE.fullmatch(element.get("id", ""))  # pragma: no mutate
            document_number = match[1] if match else None
            break
    entries: list[TocEntry] = []
    numbers: list[str] = []
    for row, depth in _rows(root):
        seg = next((e for e in row.iter() if _local(e.tag) == "seg"), None)
        xref = next((e for e in row.iter() if _local(e.tag) == "xref"), None)
        title = _text(seg) if seg is not None else ""
        if seg is None or not title:
            continue
        view: int | None = None
        label: str | None = None
        if xref is not None:
            label = _text(xref) or None
            match = _TARGET_RE.fullmatch((xref.get("from") or "").strip())  # pragma: no mutate
            if match:
                numbers.append(match[1])
                view = int(match[2])
                if view < 1:
                    raise TocFormatError(f"entry {title!r} points to view {view}")
        entries.append(
            TocEntry(
                title=title,
                page_label=label,
                view=view,
                level=depth,
                entry_id=seg.get("n"),
            )
        )
    return TeiToc(document_number, tuple(numbers), tuple(entries))
