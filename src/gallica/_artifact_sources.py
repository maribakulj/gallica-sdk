"""Canonical request builders shared by transport calls and corpus provenance."""
from __future__ import annotations

from urllib.parse import quote

from .ark import ark_uri, normalize_ark

BASE_URL = "https://gallica.bnf.fr"


def metadata_request(ark: str) -> tuple[str, dict[str, str]]:
    return f"{BASE_URL}/services/OAIRecord", {"ark": normalize_ark(ark)}


def text_url(ark: str, *, start_view: int | None = None, nviews: int | None = None) -> str:
    root = f"{BASE_URL}/ark:/12148/{normalize_ark(ark)}"
    if start_view is None:
        return f"{root}.texteBrut"
    if start_view < 1:
        raise ValueError("start_view must be >= 1")
    if nviews is None or nviews < 1:
        raise ValueError("nviews must be >= 1 when start_view is provided")
    return f"{root}/f{start_view}n{nviews}.texteBrut"


def alto_request(ark: str, view: int) -> tuple[str, dict[str, str]]:
    return (
        f"{BASE_URL}/RequestDigitalElement",
        {"O": normalize_ark(ark), "E": "ALTO", "Deb": str(view)},
    )


def image_url(ark: str, view: int, *, width: int, fmt: str) -> str:
    size = f"{width},"
    return (
        f"{BASE_URL}/iiif/{ark_uri(ark)}/f{view}/full/"
        f"{quote(size, safe=',!^')}/0/native.{fmt}"
    )
