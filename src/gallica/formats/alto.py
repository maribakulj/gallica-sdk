"""ALTO: check the structure and geometry of an OCR page, and read it.

Well-formed XML whose root is called ``alto`` is not enough. :func:`read_alto`
requires a known ALTO namespace, exactly one ``Page`` with positive dimensions,
unique ``ID`` attributes, non-negative coordinates inside the page and word
confidences (``WC``) between 0 and 1. It returns an :class:`AltoPage`: the blocks,
lines and words in the order of the file, and what the page says about itself
(identifiers, measurement unit, OCR date and software).
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import pairwise

#: ALTO namespaces accepted: the BnF production variant and the Library of Congress
#: versions 1 to 4.
ALTO_NAMESPACES = frozenset(
    {
        "http://bibnum.bnf.fr/ns/alto_prod",
        "http://schema.ccs-gmbh.com/ALTO",
        "http://www.loc.gov/standards/alto/ns-v2#",
        "http://www.loc.gov/standards/alto/ns-v3#",
        "http://www.loc.gov/standards/alto/ns-v4#",
    }
)
#: Relative tolerance for boxes that slightly exceed the page.
GEOMETRY_TOLERANCE = 0.01
_GEOMETRY = ("HPOS", "VPOS", "WIDTH", "HEIGHT")
_BOXES = frozenset(
    {
        "PrintSpace",
        "TextBlock",
        "TextLine",
        "String",
        "SP",
        "HYP",
        "Illustration",
        "GraphicalElement",
        "ComposedBlock",
        "TopMargin",
        "BottomMargin",
        "LeftMargin",
        "RightMargin",
    }
)


class AltoFormatError(ValueError):
    """The payload is not a usable ALTO page."""


@dataclass(frozen=True, slots=True)
class AltoBox:
    """A rectangle in the units of the page (:attr:`AltoPage.measurement_unit`)."""

    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class AltoWord:
    """One ``String``: what is printed between two spaces of a line."""

    #: ``CONTENT``: the characters recognized on this line, hyphen included when the
    #: producer puts it there (the BnF does).
    text: str
    #: ``SUBS_CONTENT``: the whole word, when a line break cuts it in two.
    full_text: str | None = None
    #: 1 or 2 for the first and second half of a cut word (``SUBS_TYPE``).
    part: int | None = None
    #: ``WC``: the OCR software's own confidence, from 0 to 1. It is not an accuracy
    #: rate, and two programs do not compute it alike.
    confidence: float | None = None
    box: AltoBox | None = None
    alto_id: str | None = None


@dataclass(frozen=True, slots=True)
class AltoLine:
    words: tuple[AltoWord, ...]
    box: AltoBox | None = None
    alto_id: str | None = None
    #: ``HYP``: the hyphen that ends the line.
    hyphen: str | None = None
    #: Whether a space follows each word (``SP``), in the order of :attr:`words`.
    spaces: tuple[bool, ...] = field(default=(), repr=False)

    @property
    def text(self) -> str:
        """The line as printed, its hyphen written once."""
        return self._text(self.words, self.spaces) + self._missing_hyphen()

    def _missing_hyphen(self) -> str:
        if not self.hyphen or not self.words or self.words[-1].text.endswith(_HYPHENS):
            return ""
        return self.hyphen

    @staticmethod
    def _text(words: tuple[AltoWord, ...], spaces: tuple[bool, ...]) -> str:
        pairs = zip(words, spaces, strict=True)
        return "".join(word.text + (" " if space else "") for word, space in pairs).strip()


@dataclass(frozen=True, slots=True)
class AltoBlock:
    """One ``TextBlock``."""

    lines: tuple[AltoLine, ...]
    box: AltoBox | None = None
    alto_id: str | None = None


#: Characters that end a word cut by a line break: hyphen-minus, soft hyphen, not sign
#: (OCR software writes it for a hyphen), hyphen, non-breaking hyphen.
_HYPHENS = ("-", "\u00ad", "\u00ac", "\u2010", "\u2011")


@dataclass(frozen=True, slots=True)
class AltoPage:
    """The OCR of one view.

    Blocks come in the order of the file, which is the order the OCR software chose:
    on a newspaper page, columns may follow one another in an unexpected order.
    """

    #: The XML. The SDK only corrects an encoding declaration that the content contradicts.
    xml: bytes = field(repr=False)
    namespace: str
    #: ``alto/@ID`` (``alto.<number>`` at the BnF), ``None`` when absent.
    alto_id: str | None
    #: ``sourceImageInformation/fileName`` (``000000NN.tif`` at the BnF).
    file_name: str | None
    #: ``Page/@ID`` (``PAG_000000NN`` at the BnF).
    page_id: str | None
    #: ``pixel`` at the BnF; ``mm10`` and ``inch1200`` exist in the standard.
    measurement_unit: str | None
    width: float
    height: float
    #: ``processingDateTime``: when the OCR was made, as written in the file.
    processing_date: str | None
    #: Name and version of the OCR software, as written in the file.
    software: str | None
    blocks: tuple[AltoBlock, ...] = field(repr=False)

    @property
    def lines(self) -> tuple[AltoLine, ...]:
        return tuple(line for block in self.blocks for line in block.lines)

    @property
    def words(self) -> tuple[AltoWord, ...]:
        return tuple(word for line in self.lines for word in line.words)

    @property
    def mean_confidence(self) -> float | None:
        """Mean of the word confidences; ``None`` when no word has one."""
        values = [word.confidence for word in self.words if word.confidence is not None]
        return sum(values) / len(values) if values else None

    def text(self, *, join_hyphens: bool = True) -> str:
        """The text, one line per line and a blank line between blocks.

        With ``join_hyphens``, a word cut by a line break is written whole on the first
        line, as the file gives it (``SUBS_CONTENT``); a word whose second half is not on
        the page stays as printed. Without it, every line is as printed.
        """
        if not join_hyphens:
            return _join(tuple(line.text for line in block.lines) for block in self.blocks)
        words = self.words
        joined = {
            index
            for index, (first, second) in enumerate(pairwise(words))
            if first.part == 1
            and second.part == 2
            and first.full_text
            and first.full_text == second.full_text
        }
        position = 0
        blocks: list[tuple[str, ...]] = []
        for block in self.blocks:
            lines = []
            for line in block.lines:
                end = position + len(line.words)
                kept: list[str] = []
                for index, (word, space) in enumerate(
                    zip(line.words, line.spaces, strict=True), start=position
                ):
                    if index - 1 in joined:
                        continue
                    text = str(word.full_text) if index in joined else word.text
                    kept.append(text + (" " if space else ""))
                hyphen = "" if end - 1 in joined else line._missing_hyphen()
                lines.append("".join(kept).strip() + hyphen)
                position = end
            blocks.append(tuple(lines))
        return _join(blocks)


def _join(blocks: Iterator[tuple[str, ...]] | list[tuple[str, ...]]) -> str:
    """Lines and blocks left without text are not written."""
    texts = ("\n".join(line for line in lines if line) for lines in blocks)
    return "\n\n".join(text for text in texts if text)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]  # pragma: no mutate


def _number(element: ET.Element, name: str) -> float | None:
    raw = element.attrib.get(name)
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise AltoFormatError(f"{_local(element.tag)}/@{name} is not a number: {raw!r}") from exc
    if not math.isfinite(value):
        raise AltoFormatError(f"{_local(element.tag)}/@{name} is not finite")
    return value


def _box(element: ET.Element) -> AltoBox | None:
    """The box of an element that gives all four values."""
    x, y, width, height = (_number(element, name) for name in _GEOMETRY)
    if x is None or y is None or width is None or height is None:
        return None
    return AltoBox(x, y, width, height)


def _read_line(element: ET.Element) -> AltoLine:
    words: list[AltoWord] = []
    spaces: list[bool] = []
    hyphen: str | None = None
    for child in element:
        name = _local(child.tag)
        if name == "String":
            part = {"HypPart1": 1, "HypPart2": 2}.get(child.attrib.get("SUBS_TYPE", ""))
            words.append(
                AltoWord(
                    text=child.attrib.get("CONTENT", ""),
                    full_text=child.attrib.get("SUBS_CONTENT") if part else None,
                    part=part,
                    confidence=_number(child, "WC"),
                    box=_box(child),
                    alto_id=child.attrib.get("ID"),
                )
            )
            spaces.append(False)
        elif name == "SP" and spaces:
            spaces[-1] = True
        elif name == "HYP":
            hyphen = child.attrib.get("CONTENT") or "-"
    if words and not any(_local(child.tag) == "SP" for child in element):
        spaces = [True] * (len(words) - 1) + [False]  # a producer that writes no SP
    return AltoLine(
        words=tuple(words),
        box=_box(element),
        alto_id=element.attrib.get("ID"),
        hyphen=hyphen,
        spaces=tuple(spaces),
    )


def _software(root: ET.Element) -> str | None:
    for element in root.iter():
        if _local(element.tag) == "processingSoftware":
            values = {_local(child.tag): (child.text or "").strip() for child in element}
            named = (values.get("softwareName"), values.get("softwareVersion"))
            return " ".join(value for value in named if value) or None
    return None


def read_alto(content: bytes) -> AltoPage:
    """Parse and check an ALTO page; raise :class:`AltoFormatError`."""
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise AltoFormatError("not valid XML") from exc
    if _local(root.tag).lower() != "alto":
        raise AltoFormatError(f"unexpected root {_local(root.tag)!r}")
    tag = root.tag
    namespace = tag[1:].split("}", 1)[0] if tag.startswith("{") else ""  # pragma: no mutate
    if namespace not in ALTO_NAMESPACES:
        raise AltoFormatError(f"unknown ALTO namespace {namespace or '<none>'!r}")
    pages = [element for element in root.iter() if _local(element.tag) == "Page"]
    if len(pages) != 1:
        raise AltoFormatError(f"{len(pages)} Page elements instead of one")
    page = pages[0]
    width, height = _number(page, "WIDTH"), _number(page, "HEIGHT")
    if width is None or height is None or width <= 0 or height <= 0:
        raise AltoFormatError("Page has no positive WIDTH and HEIGHT")

    seen: set[str] = set()
    file_name = unit = processing_date = None
    max_x, max_y = width * (1 + GEOMETRY_TOLERANCE), height * (1 + GEOMETRY_TOLERANCE)
    for element in root.iter():
        name = _local(element.tag)
        identifier = element.attrib.get("ID")
        if identifier is not None:
            if identifier in seen:
                raise AltoFormatError(f"duplicate ID {identifier!r}")
            seen.add(identifier)
        if name == "fileName" and file_name is None:
            file_name = (element.text or "").strip() or None
        elif name == "MeasurementUnit" and unit is None:
            unit = (element.text or "").strip() or None
        elif name == "processingDateTime" and processing_date is None:
            processing_date = (element.text or "").strip() or None
        if name not in _BOXES:
            continue
        values = {key: _number(element, key) for key in _GEOMETRY}
        for key, value in values.items():
            if value is not None and value < 0:
                raise AltoFormatError(f"{name}/@{key} is negative")
        x, y = values["HPOS"] or 0.0, values["VPOS"] or 0.0
        if x + (values["WIDTH"] or 0.0) > max_x or y + (values["HEIGHT"] or 0.0) > max_y:
            raise AltoFormatError(
                f"{name} {identifier or ''} lies outside the page".replace("  ", " ")
            )
        confidence = _number(element, "WC")
        if confidence is not None and not 0 <= confidence <= 1:
            raise AltoFormatError(f"{name}/@WC is outside [0, 1]")
    blocks = tuple(
        AltoBlock(
            lines=tuple(_read_line(line) for line in block if _local(line.tag) == "TextLine"),
            box=_box(block),
            alto_id=block.attrib.get("ID"),
        )
        for block in root.iter()
        if _local(block.tag) == "TextBlock"
    )
    return AltoPage(
        xml=content,
        namespace=namespace,
        alto_id=root.attrib.get("ID"),
        file_name=file_name,
        page_id=page.attrib.get("ID"),
        measurement_unit=unit,
        width=width,
        height=height,
        processing_date=processing_date,
        software=_software(root),
        blocks=blocks,
    )
