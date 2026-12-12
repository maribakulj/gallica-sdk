"""Replay of real responses captured from the BnF API gateway (see PROVENANCE.json)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

import httpx
from fake_images import jpeg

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


class WithoutOcr(Replay):
    """``bpt6k5738219s`` as the gateway answers for a document without OCR (observed in
    December 2026): ``hasContent=false``, ``nqamoyen`` 0.0, HTTP 500 for
    the ALTO of every view and an empty text.

    ``alto`` and ``text`` change the answer for some views, ``quality`` the notice:
    services that disagree. An ALTO status of 200 serves the captured file.
    """

    def __init__(
        self,
        *,
        alto: int | Mapping[int, int] = 500,
        text: Mapping[int, httpx.Response] | None = None,
        quality: str = "0.0",
    ) -> None:
        super().__init__()
        self.alto, self.text, self.quality = alto, text or {}, quality

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "RequestDigitalElement" in path:
            self.requested.append(request.url)
            view = int(request.url.params["Deb"])
            status = self.alto if isinstance(self.alto, int) else self.alto.get(view, 500)
            if status != 200:
                return httpx.Response(status, json={"status": status})
            xml = (FIXTURES / "alto_prod.xml").read_bytes()  # captured for view 10
            xml = xml.replace(b"00000010", b"%08d" % view)
            return httpx.Response(200, content=xml, headers={"Content-Type": "text/xml"})
        if (page := re.search(r"/f([0-9]+)", path)) and "texte" in path:
            self.requested.append(request.url)
            return self.text.get(int(page[1])) or httpx.Response(200, content=b"")
        response = super().__call__(request)
        if response.status_code != 200 or "xml" not in response.headers.get("Content-Type", ""):
            return response
        body = response.content.replace(b"<hasContent>true", b"<hasContent>false")
        quality = f"<nqamoyen>{self.quality}".encode()
        body = re.sub(rb"<nqamoyen>[0-9.]+", quality, body)
        return httpx.Response(200, content=body, headers={"Content-Type": "text/xml"})

    @property
    def asked(self) -> list[str]:
        """The ALTO and text requests, in order: ``alto:1``, ``text:187``..."""
        found = []
        for url in self.requested:
            if "RequestDigitalElement" in url.path:
                found.append(f"alto:{url.params['Deb']}")
            elif "texte" in url.path and (page := re.search(r"/f([0-9]+)", url.path)):
                found.append(f"text:{page[1]}")
        return found


class WithImages(Replay):
    """The captured responses, and a drawn JPEG of the width asked for."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if match := re.search(r"/full/([0-9]+),/0/default\.jpg$", request.url.path):
            self.requested.append(request.url)
            return httpx.Response(
                200, content=jpeg(int(match[1]), 1400), headers={"Content-Type": "image/jpeg"}
            )
        return super().__call__(request)


class AnyView(Replay):
    """The captured responses, served for any view of ``bpt6k5738219s``: ALTO, text,
    ``info.json``, IIIF ``alto.xml`` and drawn images, to count what an operation asks."""

    # Captured for view 10: file, then what names the view in it.
    PER_VIEW = (
        ("RequestDigitalElement", "alto_prod.xml", b"00000010", b"%08d"),
        (".texteBrut", "text_view.txt", b"", b""),
        ("/info.json", "iiif_info.json", b"/f10", b"/f%d"),
        ("/alto.xml", "iiif_alto.xml", b"/f10/", b"/f%d/"),
    )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        found = re.search(r"/f([0-9]+)", path)
        view = int(request.url.params.get("Deb") or (found[1] if found else 0))
        if match := re.search(r"/(full|[0-9,]+)/([0-9]+),/0/default\.jpg$", path):
            self.requested.append(request.url)
            return httpx.Response(
                200, content=jpeg(int(match[2]), 1400), headers={"Content-Type": "image/jpeg"}
            )
        for marker, name, old, new in self.PER_VIEW:
            if marker in path and view:
                self.requested.append(request.url)
                body = (FIXTURES / name).read_bytes()
                body = body.replace(old, new % view) if old else body
                content_type = next(str(i["content_type"]) for i in PROVENANCE if i["file"] == name)
                return httpx.Response(200, content=body, headers={"Content-Type": content_type})
        return super().__call__(request)
