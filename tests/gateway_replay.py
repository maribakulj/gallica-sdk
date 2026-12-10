"""Replay of real responses captured from the BnF API gateway (see PROVENANCE.json)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "gateway"
PROVENANCE = json.loads((FIXTURES / "PROVENANCE.json").read_text(encoding="utf-8"))


def _key(url: httpx.URL) -> tuple[str, frozenset[tuple[str, str]]]:
    # The service's defaults: a capture without them answers the same request (same totals
    # with and without collapsing=true, observed in December 2026).
    defaults = {("startRecord", "1"), ("collapsing", "true")}
    params = frozenset(item for item in url.params.multi_items() if item not in defaults)
    return url.path, params


def _by_url() -> dict[tuple[str, frozenset[tuple[str, str]]], dict[str, object]]:
    return {_key(httpx.URL(str(item["url"]))): item for item in PROVENANCE}


class Replay:
    """Serve recorded gateway responses and remember every requested URL."""

    def __init__(self) -> None:
        self.records = _by_url()
        self.requested: list[httpx.URL] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requested.append(request.url)
        record = self.records.get(_key(request.url))
        if record is None:
            return httpx.Response(599, text=f"no fixture for {request.url}")
        content = (FIXTURES / str(record["file"])).read_bytes()
        headers = {"Content-Type": str(record["content_type"])} if record["content_type"] else {}
        return httpx.Response(int(str(record["status"])), content=content, headers=headers)


