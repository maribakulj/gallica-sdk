"""Capture real responses from the BnF API gateway as offline test fixtures.

Run rarely and by hand: ``python scripts/capture_gateway_fixtures.py sru_search.xml`` (the
names of :data:`CAPTURES`; ``--all`` takes them all again). Requests are sequential and
spaced; the script records URL, status, media type, size and SHA-256 of every capture in
``tests/fixtures/gateway/PROVENANCE.json``. A passing incident never replaces a fixture.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "tests" / "fixtures" / "gateway"
BASE = "https://openapi.bnf.fr"
SPACING_SECONDS = 3.0
USER_AGENT = "gallica-sdk-fixtures (+https://github.com/maribakulj/gallica-sdk)"

DOC = "bpt6k5738219s"
IMAGES_DOC = "btv1b8427279v"
PERIODICAL = "cb344551004"
SOUND_DOC = "bpt6k127780h"

CAPTURES: tuple[tuple[str, str, dict[str, str] | None], ...] = (
    (
        "sru_search.xml",
        f"{BASE}/recherche/sru/gallica/1.0.0/sru",
        {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": 'dc.title all "Etretat"',
            "startRecord": "1",
            "maximumRecords": "3",
        },
    ),
    (
        "sru_invalid_query.json",
        f"{BASE}/recherche/sru/gallica/1.0.0/sru",
        {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": 'dc.title all "',
            "startRecord": "1",
            "maximumRecords": "1",
        },
    ),
    (
        # Press issues: SRU cites the title's list of issues (cb…/date) as dc:identifier.
        "sru_fascicules.xml",
        f"{BASE}/recherche/sru/gallica/1.0.0/sru",
        {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": 'dc.type all "fascicule" and gallicapublication_date>="1880" '
            'and gallicapublication_date<"1890"',
            "startRecord": "1",
            "maximumRecords": "3",
        },
    ),
    (
        # Partners' records: an OAI identifier of their repository as uri, no ARK.
        "sru_partenaires.xml",
        f"{BASE}/recherche/sru/gallica/1.0.0/sru",
        {
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": 'dc.type all "monographie" not provenance adj "bnf.fr"',
            "startRecord": "1",
            "maximumRecords": "3",
        },
    ),
    ("categories.json", f"{BASE}/recherche/sru/gallica/1.0.0/categories", {"SRU": '(dc.title all "Etretat")'}),
    ("oairecord.xml", f"{BASE}/document/oaidc/gallica/1.0.0/OAIRecord", {"ark": f"ark:/12148/{DOC}"}),
    # A record (two sides) with its sleeve: images of ranks 3-4, requested as f1-f2; TEI id padded.
    ("sound_pagination.xml", f"{BASE}/document/pagination/gallica/1.0.0/Pagination", {"ark": f"ark:/12148/{SOUND_DOC}"}),
    ("sound_toc.xml", f"{BASE}/document/tdm/gallica/1.0.0/Toc", {"ark": f"ark:/12148/{SOUND_DOC}"}),
    ("sound_manifest.json", f"{BASE}/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{SOUND_DOC}/manifest.json", None),
    ("sound_info_f1.json", f"{BASE}/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{SOUND_DOC}/f1/info.json", None),
    ("sound_info_f3.json", f"{BASE}/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{SOUND_DOC}/f3/info.json", None),
    # Widths and heights of -1: this document answered real sizes the day before.
    ("pagination_unknown_sizes.xml", f"{BASE}/document/pagination/gallica/1.0.0/Pagination", {"ark": "ark:/12148/bpt6k906190w"}),
    ("pagination.xml", f"{BASE}/document/pagination/gallica/1.0.0/Pagination", {"ark": f"ark:/12148/{DOC}"}),
    ("toc.xml", f"{BASE}/document/tdm/gallica/1.0.0/Toc", {"ark": f"ark:/12148/{DOC}"}),
    ("issues_years.xml", f"{BASE}/date/periodique/gallica/1.0.0/Issues", {"ark": f"ark:/12148/{PERIODICAL}/date"}),
    (
        "issues_1840.xml",
        f"{BASE}/date/periodique/gallica/1.0.0/Issues",
        {"ark": f"ark:/12148/{PERIODICAL}/date", "date": "1840"},
    ),
    (
        "content_search_occurrences.xml",
        f"{BASE}/occurence/texte/gallica/1.0.0/ContentSearch",
        {"ark": f"ark:/12148/{DOC}", "query": "falaises"},
    ),
    (
        "content_search_positions.xml",
        f"{BASE}/position/texte/gallica/1.0.0/ContentSearch",
        {"ark": f"ark:/12148/{DOC}", "query": "Etretat", "page": "10"},
    ),
    ("text_view.txt", f"{BASE}/texte/brut/gallica/1.0.0/ark:/12148/{DOC}/f10.texteBrut", None),
    ("text_view_missing.txt", f"{BASE}/texte/brut/gallica/1.0.0/ark:/12148/{DOC}/f99999.texteBrut", None),
    (
        "alto_prod.xml",
        f"{BASE}/texte/ocr/gallica/1.0.0/RequestDigitalElement",
        {"O": DOC, "E": "ALTO", "Deb": "10"},
    ),
    (
        "alto_hyphens.xml",
        f"{BASE}/texte/ocr/gallica/1.0.0/RequestDigitalElement",
        {"O": DOC, "E": "ALTO", "Deb": "60"},
    ),
    ("iiif_info.json", f"{BASE}/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{DOC}/f10/info.json", None),
    ("iiif_image.jpg", f"{BASE}/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{DOC}/f10/full/200,/0/default.jpg", None),
    (
        "iiif_manifest.json",
        f"{BASE}/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{IMAGES_DOC}/manifest.json",
        None,
    ),
    (
        "iiif_alto.xml",
        f"{BASE}/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{DOC}/f10/alto.xml",
        None,
    ),
    ("precomputed_thumbnail.jpg", f"{BASE}/image/gallica/1.0.0/ark:/12148/{IMAGES_DOC}/f1.thumbnail", None),
)


#: Incidents of the moment: what they answer is not a fixture.
TRANSIENT = (429, 502, 503, 504)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    known = [name for name, _, _ in CAPTURES]
    parser.add_argument("names", nargs="*", metavar="NAME", help="fixtures to capture")
    parser.add_argument("--all", action="store_true", help="capture every fixture again")
    args = parser.parse_args(argv)
    if bool(args.names) == args.all:
        parser.error("give the fixtures to capture, or --all")
    if unknown := sorted(set(args.names) - set(known)):
        parser.error(f"not in CAPTURES: {', '.join(unknown)}")
    captures = [capture for capture in CAPTURES if args.all or capture[0] in args.names]

    provenance = OUTPUT / "PROVENANCE.json"
    records = {record["file"]: record for record in json.loads(provenance.read_text("utf-8"))}
    failed = False
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60, follow_redirects=True) as client:
        for index, (name, url, params) in enumerate(captures):
            if index:
                time.sleep(SPACING_SECONDS)
            response = client.get(url, params=params)
            if response.status_code in TRANSIENT:
                print(f"{name}: HTTP {response.status_code}, kept as it was", file=sys.stderr)
                failed = True
                continue
            (OUTPUT / name).write_bytes(response.content)
            record = {
                "file": name,
                "url": str(response.url),
                "status": response.status_code,
                "content_type": response.headers.get("Content-Type"),
                "size": len(response.content),
                "sha256": hashlib.sha256(response.content).hexdigest(),
                "captured_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            records[name] = record
            print(name, record["status"], record["content_type"], record["size"], file=sys.stderr)
    ordered = sorted(records.values(), key=lambda record: known.index(record["file"]))
    provenance.write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
