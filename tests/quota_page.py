"""Reads the quotas out of the public page of the BnF, to compare them with the table of
the SDK (``gallica.quotas``) without copying that table."""

from __future__ import annotations

import html
import re

#: What the page says of each operation, and the buckets it covers.
_OPERATIONS = {
    r"plafond commun de (\d+) requêtes par minute": ("global",),
    r"Recherche SRU : (\d+) requêtes": ("search",),
    r"Categories : (\d+) requêtes": ("categories",),
    r"Images précalculées : (\d+) requêtes": ("image_precomputed",),
    r"Texte brut d'un document complet : (\d+) requêtes": ("text_document",),
    r"Texte brut d'une vue : (\d+) requêtes": ("text_view",),
    r"RequestDigitalElement : (\d+) requêtes": ("alto",),
    r"Transformation d'image : (\d+) requêtes": ("iiif_image",),
    r"info\.json \) : (\d+) requêtes": ("iiif_info",),
}
_PRESENTATION = r"Chaque opération ci-dessous dispose d'un quota de (\d+) requêtes par minute(.*?)Ces quotas"
#: The resource of each IIIF Presentation operation, as the page names it.
_RESOURCES = {
    "manifest.json": "iiif_manifest",
    "structure/toc.json": "iiif_toc",
    "supplementing.json": "iiif_supplementing",
    "epub": "iiif_epub",
    "daisy": "iiif_daisy",
    "alto.xml": "iiif_alto",
    "olr.xml": "iiif_olr",
}
_VOLUME = r"Volume transféré par l'API IIIF Image v3 : (\d+) Mo par minute"


def page_text(page: str) -> str:
    """The words of an HTML page, separated by single spaces."""
    page = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", page)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).replace("’", "'").split())


def _one(pattern: str, text: str) -> re.Match[str]:
    found = list(re.finditer(pattern, text, re.DOTALL))
    if len(found) != 1:
        raise AssertionError(f"the page changed: read it again ({pattern!r}: {len(found)} times)")
    return found[0]


def read_quotas(text: str) -> tuple[dict[str, int], int]:
    """Requests per minute by bucket, and bytes of IIIF images per minute."""
    quotas = {
        bucket: int(_one(pattern, text)[1])
        for pattern, buckets in _OPERATIONS.items()
        for bucket in buckets
    }
    limit, table = _one(_PRESENTATION, text).groups()
    for resource, bucket in _RESOURCES.items():
        _one(rf"(?<!\S){re.escape(resource)}(?!\S)", table)
        quotas[bucket] = int(limit)
    return quotas, int(_one(_VOLUME, text)[1]) * 1_000_000
