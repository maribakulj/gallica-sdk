"""IIIF Presentation 3 manifest: the only version the gateway serves (its canvases and
rights are in test_iiif_v3.py)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from gallica import Gallica, GallicaResponseError, IIIFPresentationManifest, Transport

BASE = "https://openapi.bnf.fr/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/btv1b1"
MANIFEST: dict[str, Any] = {
    "@context": ["http://iiif.io/api/presentation/3/context.json"],
    "id": f"{BASE}/manifest.json",
    "type": "Manifest",
    "items": [{"id": f"{BASE}/f1/canvas", "type": "Canvas", "width": 10, "height": 20}],
}


def _read(content: bytes, seen: list[str] | None = None) -> IIIFPresentationManifest:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, content=content, headers={"Content-Type": "application/json"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(transport=Transport(client=client, intervals={}))
    return gallica.document("btv1b1").iiif_manifest()


def test_manifest_is_read() -> None:
    seen: list[str] = []
    manifest = _read(json.dumps(MANIFEST).encode(), seen)
    assert seen == [MANIFEST["id"]]
    assert manifest.identifier == MANIFEST["id"]
    assert manifest.context == tuple(MANIFEST["@context"])
    assert manifest.canvas_count == len(manifest.canvases) == 1
    assert json.loads(manifest.raw_json) == MANIFEST


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"@context": "http://iiif.io/api/presentation/2/context.json"},
            "does not declare the context",
        ),
        ({"id": None}, "lacks a valid id"),
        ({"type": "Collection"}, "lacks its type"),
        ({"items": None}, "its items array"),
    ],
)
def test_anything_else_is_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(GallicaResponseError, match=message):
        _read(json.dumps({**MANIFEST, **change}).encode())


def test_not_a_manifest() -> None:
    for content, message in ((b'{"hello": "world"}', "context"), (b"[]", "object"), (b"{", "JSON")):
        with pytest.raises(GallicaResponseError, match=message):
            _read(content)
