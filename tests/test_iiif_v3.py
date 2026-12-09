"""IIIF Presentation 3: canvases, rights and attribution (roadmap D4, E8)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from gallica import Gallica, GallicaResponseError, Transport
from gallica.formats.iiif import IIIFFormatError, language_values, read_canvas, read_rights

MANIFEST: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "gateway" / "iiif_manifest.json").read_text(
        "utf-8"
    )
)
ARK = "btv1b8427279v"


def _manifest(payload: dict[str, Any]) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)), intervals={})
    return Gallica(transport=transport).document(ARK).iiif_manifest()


def test_real_manifest() -> None:
    manifest: Any = _manifest(MANIFEST)
    assert manifest.canvas_count == len(manifest.canvases) == 36
    first = manifest.canvases[0]
    assert (first.view, first.width, first.height, first.label) == (
        1,
        3402,
        4774,
        ("NP", "Portrait"),
    )
    assert first.image_service is not None and first.image_service.endswith(f"{ARK}/f1")
    rights = manifest.rights
    assert rights.uri == "http://rightsstatements.org/vocab/NoC-NC/1.0/"
    assert rights.statement_label == "Source"
    assert rights.attribution.startswith("Bibliothèque nationale de France")
    assert rights.providers == ("BNF Gallica",)


def test_canvases_out_of_order() -> None:
    payload = copy.deepcopy(MANIFEST)
    payload["items"][0], payload["items"][1] = payload["items"][1], payload["items"][0]
    with pytest.raises(GallicaResponseError, match="not views 1, 2, 3"):
        _manifest(payload)


@pytest.mark.parametrize(
    ("item", "message"),
    [
        (None, "item 0 is not a Canvas"),
        ({"type": "Canvas"}, "canvas 0 lacks an id"),
        ({"type": "Canvas", "id": "x", "width": 0, "height": 5}, "neither positive"),
        ({"type": "Canvas", "id": "x", "width": True, "height": 5}, "neither positive"),
        ({"type": "Canvas", "id": "x", "duration": float("nan")}, "neither positive"),
    ],
)
def test_invalid_canvases(item: object, message: str) -> None:
    with pytest.raises(IIIFFormatError, match=message):
        read_canvas(0, item)


def test_sound_canvas() -> None:
    canvas = read_canvas(
        0, {"type": "Canvas", "id": "https://x/ark:/12148/bpt6k1/f2/canvas", "duration": 61.5}
    )
    assert (canvas.view, canvas.width, canvas.height, canvas.duration, canvas.image_service) == (
        2,
        None,
        None,
        61.5,
        None,
    )


def test_language_preference() -> None:
    assert language_values({"en": ["Source"], "fr": ["Origine"]}) == ("Origine",)
    assert language_values({"en": ["Source"], "none": ["x"]}) == ("x",)
    assert language_values({"de": ["Quelle"]}) == ("Quelle",)
    assert language_values(None) == ()
    with pytest.raises(IIIFFormatError):
        language_values({"fr": "Source"})


def test_rights_absent_or_invalid() -> None:
    empty = read_rights({})
    assert (
        empty.uri,
        empty.statement_label,
        empty.statement,
        empty.providers,
        empty.attribution,
    ) == (
        None,
        None,
        (),
        (),
        None,
    )
    with pytest.raises(IIIFFormatError, match="rights is not a URI"):
        read_rights({"rights": 3})
    with pytest.raises(IIIFFormatError, match="requiredStatement is not an object"):
        read_rights({"requiredStatement": "Source"})


def test_messages() -> None:
    with pytest.raises(IIIFFormatError, match="^language map values must be lists of strings$"):
        language_values({"fr": [1]})
    with pytest.raises(IIIFFormatError, match="^rights is not a URI$"):
        read_rights({"rights": ["x"]})
    with pytest.raises(IIIFFormatError, match="^requiredStatement is not an object$"):
        read_rights({"requiredStatement": ["x"]})
    with pytest.raises(IIIFFormatError, match="^canvas 3 lacks an id$"):
        read_canvas(3, {"type": "Canvas", "id": 5, "width": 1, "height": 1})


def test_language_map_that_is_not_a_map() -> None:
    assert language_values("Source") == ()
    assert language_values([]) == ()


def test_smallest_sizes() -> None:
    canvas = read_canvas(0, {"type": "Canvas", "id": "c", "width": 1, "height": 1})
    assert (canvas.width, canvas.height, canvas.view) == (1, 1, None)
    assert read_canvas(0, {"type": "Canvas", "id": "c", "duration": 0.5}).duration == 0.5
    # A half-given size is not a size: neither dimension is kept.
    partial = read_canvas(0, {"type": "Canvas", "id": "c", "duration": 1, "height": 10})
    assert (partial.width, partial.height) == (None, None)
    partial = read_canvas(0, {"type": "Canvas", "id": "c", "duration": 1, "width": 10})
    assert (partial.width, partial.height) == (None, None)
    with pytest.raises(IIIFFormatError):
        read_canvas(0, {"type": "Canvas", "id": "c", "duration": 0})


def test_size_is_kept_only_when_complete() -> None:
    canvas = read_canvas(0, {"type": "Canvas", "id": "c", "duration": 5, "width": 10})
    assert (canvas.width, canvas.height, canvas.duration) == (None, None, 5.0)


def test_image_service_is_that_of_the_painting() -> None:
    painting = {"motivation": "painting", "body": {"service": ["junk", {"id": 3}, {"id": "S"}]}}
    item = {
        "type": "Canvas",
        "id": "c",
        "width": 1,
        "height": 1,
        "items": [
            "junk",
            {"items": "junk"},
            {
                "items": [
                    "junk",
                    {"motivation": "supplementing", "body": {"service": [{"id": "T"}]}},
                    painting,
                ]
            },
        ],
    }
    assert read_canvas(0, item).image_service == "S"
    item["items"] = [{"items": [{"motivation": "painting", "body": "text"}]}]
    assert read_canvas(0, item).image_service is None


def test_several_statement_labels() -> None:
    rights = read_rights(
        {"requiredStatement": {"label": {"fr": ["Source", "Origine"]}, "value": {"fr": ["BnF"]}}}
    )
    assert (rights.statement_label, rights.attribution) == ("Source ; Origine", "BnF")
