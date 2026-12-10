"""Payloads meant to break the parsers end as typed errors."""

from __future__ import annotations

import httpx
import pytest

from gallica import GallicaRateLimitError, GallicaResponseError, RateLimiter, Transport
from gallica.formats._json import load_json
from gallica.transport import MAX_PAUSE_SECONDS, parse_retry_after

from ._support import DOC, client, respond

DEEP_JSON = b"[" * 100_000 + b"]" * 100_000


def test_json_nested_too_deeply() -> None:
    gallica = client(respond(DEEP_JSON, "application/json"))
    with pytest.raises(GallicaResponseError, match="not valid JSON"):
        gallica.categories("x")
    with pytest.raises(GallicaResponseError, match="not valid JSON"):
        gallica.document(DOC).iiif_manifest()
    with pytest.raises(GallicaResponseError):
        gallica.document(DOC).page(1).iiif_info()


@pytest.mark.parametrize("constant", [b"NaN", b"Infinity", b"-Infinity"])
def test_constants_that_are_not_json(constant: bytes) -> None:
    with pytest.raises(ValueError, match="is not JSON"):
        load_json(b'{"width": ' + constant + b"}")


def test_toc_nested_deeper_than_the_stack() -> None:
    row = '<row><cell><seg n="int.1">Titre</seg></cell></row>'
    body = "<TEI.2>" + "<list>" * 5_000 + row + "</list>" * 5_000 + "</TEI.2>"
    toc = client(respond(body.encode(), "text/xml")).document(DOC).toc()
    assert [(entry.title, entry.level) for entry in toc.entries] == [("Titre", 1)]


def test_absurd_retry_after_is_bounded() -> None:
    assert parse_retry_after("9" * 400) is None
    limiter = RateLimiter({}, image_bytes_per_minute=None)
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "9" * 15})
        )
    )
    with pytest.raises(GallicaRateLimitError):
        Transport(client=http, limiter=limiter).get("https://openapi.bnf.fr/a")
    assert limiter.pause_remaining() <= MAX_PAUSE_SECONDS
