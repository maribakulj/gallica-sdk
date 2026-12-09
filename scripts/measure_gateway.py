"""Measure, from a public network, the gateway behaviours the SDK relies on.

Run by ``.github/workflows/mesures.yml`` (by hand or monthly), never in ordinary CI.
About twenty sequential requests, spaced by ``SPACING_SECONDS``, well under the
published quotas. The script never provokes a 429. It writes a JSON report and a
Markdown summary comparing each observation with the public documentation of
api.bnf.fr (roadmap, chantier A4). Observations only: it does not fail on a
mismatch, it reports it.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import httpx

BASE = "https://openapi.bnf.fr"
SPACING_SECONDS = 5.0
USER_AGENT = "gallica-sdk-measurements (+https://github.com/maribakulj/gallica-sdk)"
DOC = "bpt6k5738219s"
VIEW = 10
IIIF = f"{BASE}/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{DOC}/f{VIEW}"
SOURCE = "https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica"
MAX_SIDE = 1500
MAX_PCT = 0.5


@dataclass
class Observation:
    name: str
    url: str
    status: int | None = None
    expected: Any = None
    observed: Any = None
    matches: bool | None = None
    headers: dict[str, str] = field(default_factory=dict)
    note: str = ""


def image_size(data: bytes) -> tuple[int, int] | None:
    """Return (width, height) of a JPEG, PNG or WebP payload, without decoding it."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return width, height
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8 " and len(data) >= 30:
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
        if chunk == b"VP8L" and len(data) >= 25:
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X" and len(data) >= 30:
            return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(
                data[27:30], "little"
            ) + 1
        return None
    if data[:2] != b"\xff\xd8":
        return None
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            index += 1 if marker == 0xFF else 2
            continue
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            return width, height
        length = struct.unpack(">H", data[index + 2 : index + 4])[0]
        index += 2 + length
    return None


def expected_size(
    native: tuple[int, int], requested: tuple[int, int], *, percent: bool = False
) -> tuple[int, int]:
    """Apply the published limits to a requested size.

    Every rendering is capped at 1500 px per side, proportionally. Sizes given as a
    percentage (``pct:n``, and ``max``, which the gateway treats as ``pct:50``) are
    also capped at 50 % of the native size.
    """
    width, height = requested
    scale = min(1.0, MAX_SIDE / width, MAX_SIDE / height)
    if percent:
        scale = min(scale, MAX_PCT * native[0] / width)
    return round(width * scale), round(height * scale)


INTERESTING_HEADERS = re.compile(
    r"^(etag|last-modified|cache-control|retry-after|x-ratelimit.*|ratelimit.*|content-type|age)$",
    re.IGNORECASE,
)


class Prober:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.first = True

    def get(self, url: str, params: dict[str, str] | None = None) -> httpx.Response | None:
        if not self.first:
            time.sleep(SPACING_SECONDS)
        self.first = False
        try:
            return self.client.get(url, params=params)
        except httpx.HTTPError as error:
            print(f"{url}: {type(error).__name__}: {error}", file=sys.stderr)
            return None


def _headers(response: httpx.Response | None) -> dict[str, str]:
    if response is None:
        return {}
    return {k.lower(): v for k, v in response.headers.items() if INTERESTING_HEADERS.match(k)}


def measure(prober: Prober) -> list[Observation]:
    observations: list[Observation] = []

    info_response = prober.get(f"{IIIF}/info.json")
    info: dict[str, Any] = {}
    if info_response is not None and info_response.status_code == 200:
        info = info_response.json()
    native = (int(info.get("width", 1252)), int(info.get("height", 2103)))
    observations.append(
        Observation(
            "info.json : bornes déclarées",
            f"{IIIF}/info.json",
            info_response.status_code if info_response is not None else None,
            expected="maxWidth/maxHeight/maxArea reflètent-ils 1500 px et 50 % ?",
            observed={
                k: info.get(k) for k in ("width", "height", "maxWidth", "maxHeight", "maxArea")
            },
            headers=_headers(info_response),
        )
    )

    cases = {
        "max": ("full/max/0/default.jpg", expected_size(native, native, percent=True)),
        "pct:100": ("full/pct:100/0/default.jpg", expected_size(native, native, percent=True)),
        "largeur native": (f"full/{native[0]},/0/default.jpg", expected_size(native, native)),
        "hauteur native": (f"full/,{native[1]}/0/default.jpg", expected_size(native, native)),
        "800 px de large": (
            "full/800,/0/default.jpg",
            expected_size(native, (800, round(800 * native[1] / native[0]))),
        ),
    }
    for label, (path, expected) in cases.items():
        response = prober.get(f"{IIIF}/{path}")
        observed = image_size(response.content) if response is not None else None
        observations.append(
            Observation(
                f"IIIF Image {label}",
                f"{IIIF}/{path}",
                response.status_code if response is not None else None,
                expected=list(expected),
                observed=list(observed) if observed else None,
                matches=observed is not None
                and all(abs(a - b) <= 1 for a, b in zip(observed, expected, strict=True)),
                headers=_headers(response),
                note=f"taille d'origine {native[0]}×{native[1]}",
            )
        )

    for size in ("thumbnail", "lowres", "medres", "highres"):
        url = f"{BASE}/image/gallica/1.0.0/ark:/12148/{DOC}/f{VIEW}.{size}"
        response = prober.get(url)
        observed = image_size(response.content) if response is not None else None
        observations.append(
            Observation(
                f"image précalculée {size}",
                url,
                response.status_code if response is not None else None,
                expected="dimensions non publiées",
                observed=list(observed) if observed else None,
                headers=_headers(response),
            )
        )

    url = f"{BASE}/document/pagination/gallica/1.0.0/Pagination"
    response = prober.get(url, {"ark": f"ark:/12148/{DOC}"})
    observations.append(
        Observation(
            "Pagination : indices de version",
            url,
            response.status_code if response is not None else None,
            expected="ETag ou Last-Modified ?",
            observed=sorted(_headers(response)),
            headers=_headers(response),
        )
    )

    sru = f"{BASE}/recherche/sru/gallica/1.0.0/sru"
    for collapsing in ("true", "false"):
        params = {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": 'dc.title all "Etretat"',
            "startRecord": "1",
            "maximumRecords": "2",
            "collapsing": collapsing,
        }
        response = prober.get(sru, params)
        observed: dict[str, Any] = {}
        if response is not None and response.status_code == 200:
            try:
                root = ET.fromstring(response.content)
                for element in root.iter():
                    tag = element.tag.rsplit("}", 1)[-1]
                    if tag in {
                        "numberOfRecords",
                        "numberOfRecordsDecollapser",
                        "recordPosition",
                        "nextRecordPosition",
                    }:
                        observed.setdefault(tag, []).append(element.text)
            except ET.ParseError as error:
                observed = {"erreur": str(error)}
        observations.append(
            Observation(
                f"SRU collapsing={collapsing}",
                str(httpx.URL(sru, params=params)),
                response.status_code if response is not None else None,
                expected="valeurs de collapsing non publiées ; recordPosition à partir de 1 ?",
                observed=observed,
                headers=_headers(response),
            )
        )
    return observations


def summary(observations: list[Observation], when: str) -> str:
    lines = [
        f"# Mesures de la passerelle ({when})",
        "",
        f"Comportements publiés : [{SOURCE}]({SOURCE}).",
        "",
        "| Mesure | Statut | Attendu | Observé | Conforme |",
        "|---|---|---|---|---|",
    ]
    for item in observations:
        verdict = {True: "oui", False: "**non**", None: "—"}[item.matches]
        lines.append(
            f"| {item.name} | {item.status} | {json.dumps(item.expected, ensure_ascii=False)} "
            f"| {json.dumps(item.observed, ensure_ascii=False)} | {verdict} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("mesures"))
    parser.add_argument("--ca-bundle", help="certificate bundle to verify TLS (default: certifi)")
    args = parser.parse_args(argv)
    verify: str | bool = args.ca_bundle or True
    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with httpx.Client(
        timeout=60, follow_redirects=False, verify=verify, headers={"User-Agent": USER_AGENT}
    ) as client:
        observations = measure(Prober(client))
    args.output.mkdir(parents=True, exist_ok=True)
    report = {
        "measured_at": when,
        "source": SOURCE,
        "observations": [asdict(o) for o in observations],
    }
    (args.output / "mesures.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    text = summary(observations, when)
    (args.output / "mesures.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
