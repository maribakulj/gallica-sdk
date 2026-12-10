"""IIIF Image 3 ``info.json``: the only version the gateway serves."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from gallica import Gallica, GallicaResponseError, IIIFImageInfo, Transport

INFO: dict[str, Any] = {
    "@context": "http://iiif.io/api/image/3/context.json",
    "id": "https://openapi.bnf.fr/image/iiif/gallica/1.0.0/image/v3/ark:/12148/bpt6k1/f1",
    "protocol": "http://iiif.io/api/image",
    "width": 900,
    "height": 1400,
    "profile": "level2",
}


def _read(payload: object, seen: list[str] | None = None) -> IIIFImageInfo:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(transport=Transport(client=client, intervals={}))
    return gallica.document("bpt6k1").page(1).iiif_info()


def test_info_is_read() -> None:
    seen: list[str] = []
    info = _read(INFO, seen)
    assert seen == [f"{INFO['id']}/info.json"]
    assert (info.width, info.height, info.profile) == (900, 1400, "level2")
    assert info.identifier == INFO["id"] and info.protocol == INFO["protocol"]
    assert info.context == (INFO["@context"],)
    assert json.loads(info.raw_json) == INFO
    extended = ["https://example.org/extension.json", "https://iiif.io/api/image/3/context.json"]
    assert _read({**INFO, "@context": extended}).context == tuple(extended)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"@context": "http://iiif.io/api/image/2/context.json"}, "does not declare the context"),
        ({"@context": None}, "does not declare the context"),
        ({"id": None}, "lacks a valid id"),
        ({"id": ""}, "lacks a valid id"),
        ({"width": 0}, "positive integer"),
        ({"height": True}, "positive integer"),
        ({"height": "1400"}, "positive integer"),
        ({"profile": ["level2"]}, "invalid profile"),
        ({"protocol": 3}, "invalid protocol"),
    ],
)
def test_anything_else_is_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(GallicaResponseError, match=message):
        _read({**INFO, **change})


def test_not_an_object() -> None:
    with pytest.raises(GallicaResponseError, match="not a JSON object"):
        _read([INFO])
