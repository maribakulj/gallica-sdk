"""Tables of contents served as TEI (pure parser, roadmap E6).

An entry holds a title (``seg``) and links (``xref``), in a ``row`` of a ``table`` for a
printed document, in a ``label`` or an ``item`` of a ``list`` for a sound recording.
``from="FOREIGN (5738219/000014.TIF)"`` designates view 14; the text of the link (``1``)
is the printed page number. An index entry may have several links.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass

_TARGET_RE = re.compile(r"FOREIGN\s*\(\s*(?:(\d+)/)?(0*(\d+)\.[A-Za-z0-9]+)\s*\)")
_ID_RE = re.compile(r"tdm\.(\d+)")
_ENTRIES = frozenset({"row", "item", "label"})


class TocFormatError(ValueError):
    """The TEI table of contents cannot be read."""


@dataclass(frozen=True, slots=True)
class TocTarget:
    """One link of an entry."""

    #: Text of the link: the printed page number (``"1"``, ``"XII"``), or ``"Ecouter"``.
    label: str | None
    #: View the link points to, read from the image name. ``None`` when the link does not
    #: name an image of the document in the usual form: in a sound recording, files are
    #: numbered by kind and their number is not the number of a view.
    view: int | None
    #: ``type`` of the link: ``image``, ``audio``; ``None`` when the table does not say.
    media: str | None
    #: Name of the file as written in the link (``000014.TIF``, ``000001.mp3``).
    file: str | None


@dataclass(frozen=True, slots=True)
class TocEntry:
    #: Empty when the table gives a link without a title.
    title: str
    #: Every link, in order: an index entry may point to several pages.
    targets: tuple[TocTarget, ...]
    #: Depth of the entry in the table (1 for top-level ``div0``).
    level: int
    #: Titles of the parts the entry is in, outermost first (``head``).
    section: tuple[str, ...]
    #: ``seg/@n`` (``int.000001``).
    entry_id: str | None

    @property
    def view(self) -> int | None:
        """The first view the entry points to."""
        return next((target.view for target in self.targets if target.view is not None), None)

    @property
    def page_label(self) -> str | None:
        """The text of the first link: the printed page number."""
        return self.targets[0].label if self.targets else None


@dataclass(frozen=True, slots=True)
class TeiToc:
    #: Numeric part of ``text/@id`` (``tdm.5738219``): the ARK number of the document.
    document_number: str | None
    #: Numeric document part of every link target (``5738219`` in ``5738219/000014.TIF``).
    target_numbers: tuple[str, ...]
    entries: tuple[TocEntry, ...]
    #: Links that belong to no entry the SDK knows how to read.
    unread_links: int


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]  # pragma: no mutate


def _text(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


def _entries(root: ET.Element) -> Iterator[tuple[ET.Element, int, tuple[str, ...]]]:
    """Every entry in document order, with its level and the titles of its parts (no
    recursion: a hostile file may be nested deeper than Python's stack)."""
    pending: list[tuple[ET.Element, int, tuple[str, ...]]] = [(root, 1, ())]
    while pending:
        element, depth, section = pending.pop()
        name = _local(element.tag)
        if name in _ENTRIES:
            yield element, depth, section
            depth += 1  # entries nested in this one
        elif re.fullmatch(r"div\d", name):
            depth = int(name[3]) + 1
            head = next((child for child in element if _local(child.tag) == "head"), None)
            title = _text(head) if head is not None else ""
            section = (*section, title) if title else section
        pending.extend((child, depth, section) for child in reversed(element))


def _own(entry: ET.Element) -> Iterator[ET.Element]:
    """The ``seg`` and ``xref`` of an entry, without those of the entries nested in it."""
    pending = list(reversed(entry))
    while pending:
        element = pending.pop()
        name = _local(element.tag)
        if name in ("seg", "xref"):
            yield element
        if name not in _ENTRIES:
            pending.extend(reversed(element))


def _target(xref: ET.Element) -> tuple[TocTarget, str | None]:
    """A link, and the number of the document it names."""
    match = _TARGET_RE.fullmatch((xref.get("from") or "").strip())  # pragma: no mutate
    number = match[1] if match else None
    target = TocTarget(
        label=_text(xref) or None,
        view=int(match[3]) if match and number else None,
        media=xref.get("type") or None,
        file=match[2] if match else None,
    )
    return target, number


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
    for entry, depth, section in _entries(root):
        own = list(_own(entry))
        segs = [element for element in own if _local(element.tag) == "seg"]
        title = " ".join(filter(None, map(_text, segs)))
        targets: list[TocTarget] = []
        for element in own:
            if _local(element.tag) != "xref":
                continue
            target, number = _target(element)
            if target.view == 0:
                raise TocFormatError(f"entry {title!r} points to view 0")
            targets.append(target)
            if number is not None:
                numbers.append(number)
        if not title and not targets:
            continue
        entry_id = next((seg.get("n") for seg in segs if seg.get("n")), None)
        entries.append(TocEntry(title, tuple(targets), depth, section, entry_id))
    links = sum(_local(element.tag) == "xref" for element in root.iter())
    return TeiToc(
        document_number=document_number,
        target_numbers=tuple(numbers),
        entries=tuple(entries),
        unread_links=links - sum(len(entry.targets) for entry in entries),
    )
