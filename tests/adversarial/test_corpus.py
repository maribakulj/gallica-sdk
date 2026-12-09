"""Corpus: resuming must not mix sources, and raw responses are kept as received."""

from __future__ import annotations

from pathlib import Path

import httpx

from gallica import Gallica, Transport

from ._support import known_defect

LATIN1_PAGINATION = (
    '<?xml version="1.0" encoding="ISO-8859-1"?><livre><structure><idUPN>bpt6k1</idUPN>'
    "<nbVueImages>1</nbVueImages></structure><pages><page><ordre>1</ordre>"
    "<numero>Préface</numero></page></pages></livre>"
).encode("latin-1")


class Gateway:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        if "Pagination" in request.url.path:
            return httpx.Response(200, content=LATIN1_PAGINATION, headers={"Content-Type": "text/xml"})
        return httpx.Response(200, content=b"bonjour", headers={"Content-Type": "text/plain"})


def _gallica(gateway: Gateway, base_url: str) -> Gallica:
    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(gateway)), intervals={})
    return Gallica(transport=transport, base_url=base_url)


def test_control_resume_from_the_same_gateway_sends_no_request(tmp_path: Path) -> None:
    gateway = Gateway()
    _gallica(gateway, "https://openapi.bnf.fr").corpus(["bpt6k1"]).fetch(tmp_path, metadata=False, text=True, views=[1])
    sent = len(gateway.calls)
    _gallica(gateway, "https://openapi.bnf.fr").corpus(["bpt6k1"]).fetch(tmp_path, metadata=False, text=True, views=[1])
    assert len(gateway.calls) == sent


@known_defect("F4: the fingerprint ignores the gateway")
def test_resume_from_another_gateway_fetches_again(tmp_path: Path) -> None:
    gateway = Gateway()
    _gallica(gateway, "https://mirror-a.example").corpus(["bpt6k1"]).fetch(tmp_path, metadata=False, text=True, views=[1])
    sent = len(gateway.calls)
    _gallica(gateway, "https://mirror-b.example").corpus(["bpt6k1"]).fetch(tmp_path, metadata=False, text=True, views=[1])
    assert len(gateway.calls) > sent


@known_defect("P1/F3: the pagination is re-encoded instead of stored as received")
def test_pagination_is_stored_byte_for_byte(tmp_path: Path) -> None:
    gateway = Gateway()
    _gallica(gateway, "https://openapi.bnf.fr").corpus(["bpt6k1"]).fetch(tmp_path, metadata=False, text=True, views=[1])
    stored = next(tmp_path.rglob("pagination.xml")).read_bytes()
    assert stored == LATIN1_PAGINATION
