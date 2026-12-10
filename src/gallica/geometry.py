"""Coordinates on a view, and documentary evidence (roadmap D6).

ALTO and ContentSearch give boxes in the coordinate space of the page they
describe; IIIF Image addresses regions in pixels of the full image; IIIF
Presentation targets regions of a canvas. :class:`Region` carries its space,
so a box is only moved to another space by an explicit, checked scaling.

:class:`Evidence` is what a full-text hit becomes: where it is (document, view,
region), how to see it (permalink, IIIF region URL, canvas fragment) and how far
the response can be trusted (identity status).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .formats.alto import AltoBox, AltoPage
from .identity import IdentityStatus
from .quotas import IIIF_MAX_SIDE

#: Largest relative difference of aspect ratio accepted when scaling a region.
ASPECT_TOLERANCE = 0.01


class GeometryError(ValueError):
    """A region cannot be placed in the requested coordinate space."""


@dataclass(frozen=True, slots=True)
class CoordinateSpace:
    width: float
    height: float
    #: ``pixel`` for the BnF's ALTO and for IIIF images.
    unit: str = "pixel"

    def __post_init__(self) -> None:
        if not (math.isfinite(self.width) and math.isfinite(self.height)):
            raise GeometryError("coordinate space sizes must be finite")
        if self.width <= 0 or self.height <= 0:
            raise GeometryError("coordinate space sizes must be positive")


@dataclass(frozen=True, slots=True)
class Region:
    x: float
    y: float
    width: float
    height: float
    space: CoordinateSpace

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.width, self.height)
        if not all(math.isfinite(value) for value in values):
            raise GeometryError("region values must be finite")
        if min(values) < 0:
            raise GeometryError("region values must be non-negative")
        if self.x + self.width > self.space.width or self.y + self.height > self.space.height:
            raise GeometryError("region lies outside its coordinate space")

    @classmethod
    def from_alto(cls, page: AltoPage, box: AltoBox) -> Region:
        """The region of a block, line or word, in the space of its ALTO page.

        A box may exceed the page by a rounding error (1 % at most, checked when the
        ALTO is read): it is cut at the edge.
        """
        space = CoordinateSpace(page.width, page.height, page.measurement_unit or "pixel")
        x, y = min(box.x, space.width), min(box.y, space.height)
        return cls(x, y, min(box.width, space.width - x), min(box.height, space.height - y), space)

    def padded(self, margin: float) -> Region:
        """The region with ``margin`` more on each side, cut at the edges of the page."""
        if not (math.isfinite(margin) and margin >= 0):
            raise GeometryError("margin must be finite and non-negative")
        x, y = max(self.x - margin, 0), max(self.y - margin, 0)
        right = min(self.x + self.width + margin, self.space.width)
        bottom = min(self.y + self.height + margin, self.space.height)
        return Region(x, y, right - x, bottom - y, self.space)

    def scaled_to(self, space: CoordinateSpace, *, tolerance: float = ASPECT_TOLERANCE) -> Region:
        """The same region in another space of the same page (another resolution).

        Refused when the two spaces do not have the same aspect ratio (within
        ``tolerance``): they would not describe the same surface.
        """
        if space.unit != self.space.unit:
            raise GeometryError(f"cannot scale {self.space.unit} to {space.unit}")
        source = self.space.width / self.space.height
        target = space.width / space.height
        if abs(source - target) / target > tolerance:
            raise GeometryError(
                f"aspect ratios differ: {self.space.width}x{self.space.height} "
                f"and {space.width}x{space.height}"
            )
        fx, fy = space.width / self.space.width, space.height / self.space.height
        # The clamps only absorb floating-point rounding: a region inside its space
        # scales to a region inside the target space.
        right = min((self.x + self.width) * fx, space.width)  # pragma: no mutate
        bottom = min((self.y + self.height) * fy, space.height)  # pragma: no mutate
        x, y = min(self.x * fx, right), min(self.y * fy, bottom)  # pragma: no mutate
        return Region(x=x, y=y, width=right - x, height=bottom - y, space=space)

    def pixel_box(self) -> tuple[int, int, int, int]:
        """The smallest whole-pixel box that covers the region, inside its space."""
        left, top = math.floor(self.x), math.floor(self.y)
        right = min(math.ceil(self.x + self.width), math.floor(self.space.width))
        bottom = min(math.ceil(self.y + self.height), math.floor(self.space.height))
        return left, top, max(right - left, 1), max(bottom - top, 1)

    @property
    def iiif_region(self) -> str:
        """IIIF Image region parameter ``x,y,w,h``."""
        return ",".join(str(value) for value in self.pixel_box())

    @property
    def iiif_size(self) -> str:
        """IIIF Image size ``w,`` for the region, within the published 1500 px limit."""
        _, _, width, height = self.pixel_box()
        scale = min(1.0, IIIF_MAX_SIDE / width, IIIF_MAX_SIDE / height)
        return f"{max(math.floor(width * scale), 1)},"

    @property
    def fragment(self) -> str:
        """Media fragment ``xywh=x,y,w,h`` (W3C), for a canvas target."""
        return "xywh=" + self.iiif_region


def tiles(space: CoordinateSpace, side: int = IIIF_MAX_SIDE) -> tuple[Region, ...]:
    """Regions of at most ``side`` pixels per side that cover an image exactly once,
    row by row."""
    width, height = math.floor(space.width), math.floor(space.height)
    return tuple(
        Region(x, y, min(side, width - x), min(side, height - y), space)
        for y in range(0, height, side)
        for x in range(0, width, side)
    )


@dataclass(frozen=True, slots=True)
class Evidence:
    """A located, checkable occurrence in a Gallica document."""

    ark: str
    view: int
    #: Region in the pixels of the view's full image.
    region: Region
    #: Identifier of the matched string in the ALTO (``PAG_00000010_ST000002``).
    alto_id: str | None
    #: The search terms the occurrence answers.
    query: str
    permalink: str
    #: IIIF Image URL of the region (within the published size limits).
    image_url: str
    #: IIIF Presentation canvas with the region fragment.
    canvas_target: str
    identity: IdentityStatus
    #: UTC time the response was received, ISO 8601.
    retrieved_at: str
