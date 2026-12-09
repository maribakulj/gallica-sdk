"""ALTO: check the structure and geometry of an OCR page, read its identifiers.

Well-formed XML whose root is called ``alto`` is not enough. :func:`read_alto`
requires a known ALTO namespace, exactly one ``Page`` with positive dimensions,
unique ``ID`` attributes, non-negative coordinates inside the page and word
confidences (``WC``) between 0 and 1. It returns what the page says about itself:
the identifiers used to check identity, the measurement unit, the OCR date and
counts.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass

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
class AltoPage:
    namespace: str
    #: ``alto/@ID`` (``alto.<number>`` at the BnF), ``None`` when absent.
    alto_id: str | None
    #: ``sourceImageInformation/fileName`` (``000000NN.tif`` at the BnF).
    file_name: str | None
    #: ``Page/@ID`` (``PAG_000000NN`` at the BnF).
    page_id: str | None
    measurement_unit: str | None
    width: float
    height: float
    processing_date: str | None
    blocks: int
    lines: int
    words: int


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
    blocks = lines = words = 0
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
        blocks += name == "TextBlock"
        lines += name == "TextLine"
        words += name == "String"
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
    return AltoPage(
        namespace=namespace,
        alto_id=root.attrib.get("ID"),
        file_name=file_name,
        page_id=page.attrib.get("ID"),
        measurement_unit=unit,
        width=width,
        height=height,
        processing_date=processing_date,
        blocks=blocks,
        lines=lines,
        words=words,
    )
