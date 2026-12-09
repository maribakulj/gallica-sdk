"""IIIF Presentation 3 manifests: canvases, rights and attribution (pure parser).

Only what the SDK relies on is typed; the whole JSON stays available on the
manifest (``raw_json``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

#: Order in which the languages of a IIIF language map are preferred.
LANGUAGE_PREFERENCE = ("fr", "none", "en")
_VIEW_RE = re.compile(r"/f(\d+)/canvas$")


class IIIFFormatError(ValueError):
    """The manifest does not have the expected IIIF Presentation 3 structure."""


@dataclass(frozen=True, slots=True)
class IIIFCanvas:
    id: str
    #: View number read from the canvas id (``…/f<n>/canvas``), ``None`` otherwise.
    view: int | None
    label: tuple[str, ...]
    width: int | None
    height: int | None
    duration: float | None
    #: IIIF Image service of the painted image, when there is one.
    image_service: str | None


@dataclass(frozen=True, slots=True)
class Rights:
    """What the manifest says about reuse and attribution.

    Technical access is not permission to reuse: read the statement and Gallica's
    terms of use.
    """

    #: ``rights``: a RightsStatements.org or Creative Commons URI.
    uri: str | None
    #: ``requiredStatement``: label and text to display with the resource.
    statement_label: str | None
    statement: tuple[str, ...]
    #: ``provider`` labels (``BNF Gallica``…).
    providers: tuple[str, ...]

    @property
    def attribution(self) -> str | None:
        """The required statement as one line, or ``None``."""
        return " ; ".join(self.statement) or None


def language_values(value: object) -> tuple[str, ...]:
    """Values of a IIIF language map, in the preferred language."""
    if not isinstance(value, Mapping) or not value:
        return ()
    for language in (*LANGUAGE_PREFERENCE, *value.keys()):
        items = value.get(language)
        if isinstance(items, list) and all(isinstance(item, str) for item in items):
            return tuple(items)
    raise IIIFFormatError("language map values must be lists of strings")


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _image_service(canvas: Mapping[str, object]) -> str | None:
    for page in _list(canvas.get("items")):
        if not isinstance(page, Mapping):
            continue
        for annotation in _list(page.get("items")):
            if not isinstance(annotation, Mapping) or annotation.get("motivation") != "painting":
                continue
            body = annotation.get("body")
            services = body.get("service") if isinstance(body, Mapping) else None
            for service in _list(services):
                if isinstance(service, Mapping) and isinstance(service.get("id"), str):
                    return str(service["id"])
    return None


def read_canvas(index: int, item: object) -> IIIFCanvas:
    """Check and read one v3 canvas: ``id``, and positive size or duration."""
    if not isinstance(item, Mapping) or item.get("type") != "Canvas":
        raise IIIFFormatError(f"item {index} is not a Canvas")
    identifier = item.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise IIIFFormatError(f"canvas {index} lacks an id")
    width, height, duration = item.get("width"), item.get("height"), item.get("duration")
    has_size = _positive_int(width) and _positive_int(height)
    has_duration = (
        isinstance(duration, int | float)
        and not isinstance(duration, bool)
        and math.isfinite(duration)
        and duration > 0
    )
    if not (has_size or has_duration):
        raise IIIFFormatError(
            f"canvas {index} has neither positive width and height nor a duration"
        )
    match = _VIEW_RE.search(identifier)
    return IIIFCanvas(
        id=identifier,
        view=int(match[1]) if match else None,
        label=language_values(item.get("label")),
        width=width if has_size and isinstance(width, int) else None,
        height=height if has_size and isinstance(height, int) else None,
        duration=float(duration) if has_duration else None,  # type: ignore[arg-type]
        image_service=_image_service(item),
    )


def read_rights(manifest: Mapping[str, object]) -> Rights:
    uri = manifest.get("rights")
    if uri is not None and not isinstance(uri, str):
        raise IIIFFormatError("rights is not a URI")
    statement = manifest.get("requiredStatement")
    label: tuple[str, ...] = ()
    value: tuple[str, ...] = ()
    if statement is not None:
        if not isinstance(statement, Mapping):
            raise IIIFFormatError("requiredStatement is not an object")
        label = language_values(statement.get("label"))
        value = language_values(statement.get("value"))
    providers: list[str] = []
    for agent in _list(manifest.get("provider")):
        if isinstance(agent, Mapping):
            providers.extend(language_values(agent.get("label")))
    return Rights(
        uri=uri or None,
        statement_label=" ; ".join(label) or None,
        statement=value,
        providers=tuple(providers),
    )
