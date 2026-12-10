"""Documentary bench (roadmap, chantier A3): about sixty public documents, by strata.

Three steps, run by ``.github/workflows/banc.yml`` from a public network:

``select``
    Draw the documents of each stratum of ``bench/strata.json`` from the public
    SRU, add the ARKs chosen by hand, and write ``bench/documents.csv``.
``observe``
    For each document, request its artifacts through the SDK (metadata,
    pagination, table of contents, IIIF manifest; text, ALTO and ``info.json`` of
    sample views) and record the *issue* of each one (``ok``, ``empty`` or the
    error type) with its identity status and consistency checks.
``check``
    Compare an observation with the oracle (``bench/oracle.json``): every issue
    must match, and every artifact that carries an identity must be ``verified``.

The oracle is an observation reviewed by a person who knows the collections
(``reviewed`` in the file); until then the bench detects drift, not truth.
Requests go through the SDK and its default pacing (90 % of the published quotas).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from gallica import Gallica, GallicaError
from gallica.formats.alto import AltoFormatError, read_alto
from gallica.identity import IdentityEvidence, alto_identity

T = TypeVar("T")

CSV_FIELDS = ("ark", "stratum", "title", "source", "query")
#: Artifacts without any identity signal in their response.
NO_IDENTITY = {"text"}


def _identity(evidence: IdentityEvidence | None) -> str | None:
    return None if evidence is None else evidence.status.value


# Selection -------------------------------------------------------------------


def picks(rule: str | None, quality: float | None) -> bool:
    """Whether a search record fits the stratum's ``pick`` rule (OCR quality, 0-100)."""
    if rule == "ocr-high":
        return quality is not None and quality >= 90
    if rule == "ocr-none":
        return not quality
    if rule == "ocr-low":
        return quality is not None and 0 < quality < 70
    return True


def select(gallica: Gallica, strata: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Rows of ``documents.csv``: the hand-picked ARKs, then those drawn from the SRU."""
    rows: list[dict[str, str]] = []
    chosen: set[tuple[str, str]] = set()
    for stratum in strata:
        for ark in stratum.get("arks", []):
            rows.append(
                {"ark": ark, "stratum": stratum["id"], "title": "", "source": "manuel", "query": ""}
            )
            chosen.add((stratum["id"], ark))
        missing = stratum["count"] - len(stratum.get("arks", []))
        query = stratum.get("query")
        if missing <= 0 or not query:
            continue
        try:
            results = gallica.search(query, maximum_records=50)
        except GallicaError as exc:
            print(f"{stratum['id']}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        taken = 0
        for item in results.items:
            ark = item.ark or item.dublin_core.ark
            if not ark or (stratum["id"], ark) in chosen:
                continue
            if any(row["ark"] == ark for row in rows):
                continue
            if not picks(stratum.get("pick"), item.ocr_quality):
                continue
            rows.append(
                {
                    "ark": ark,
                    "stratum": stratum["id"],
                    "title": (item.dublin_core.title or "")[:120],
                    "source": "sru",
                    "query": query,
                }
            )
            chosen.add((stratum["id"], ark))
            taken += 1
            if taken == missing:
                break
        if taken < missing:
            print(f"{stratum['id']}: {taken} of {missing} found", file=sys.stderr)
    return rows


# Observation -----------------------------------------------------------------


class _Recorder:
    def __init__(self) -> None:
        self.artifacts: dict[str, dict[str, Any]] = {}

    def run(self, name: str, call: Callable[[], T]) -> T | None:
        try:
            value = call()
        except GallicaError as exc:
            self.artifacts[name] = {
                "issue": type(exc).__name__,
                "status": getattr(exc, "status_code", None),
            }
            return None
        self.artifacts[name] = {"issue": "ok"}
        return value

    def note(self, name: str, **values: Any) -> None:
        self.artifacts[name].update(values)


def sample_views(image_views: int) -> tuple[int, ...]:
    """The first view and the middle one (a single view when there is one)."""
    if image_views <= 0:
        return ()
    return tuple(sorted({1, (image_views + 1) // 2}))


def observe_document(
    gallica: Gallica, ark: str, views: Iterable[int] | None = None
) -> dict[str, Any]:
    """Issue, identity and consistency of every artifact of one document."""
    record = _Recorder()
    document = gallica.document(ark)

    metadata = record.run("metadata", document.metadata)
    if metadata is not None:
        record.note("metadata", identity=_identity(metadata.identity))

    pagination = record.run("pagination", document.pagination)
    dimensions: dict[int, tuple[int | None, int | None]] = {}
    if pagination is not None:
        record.note(
            "pagination",
            identity=_identity(pagination.identity),
            image_views=pagination.image_views,
            audio_views=pagination.audio_views,
            has_toc=pagination.has_toc,
        )
        dimensions = {
            page.view: (page.width, page.height)
            for page in pagination.pages
            if page.width is not None and page.height is not None
        }

    toc = record.run("toc", document.toc)
    if toc is not None:
        record.note("toc", identity=_identity(toc.identity), format=toc.format)

    manifest = record.run("manifest", document.iiif_manifest)
    if manifest is not None:
        canvases = len(manifest.canvases) if manifest.canvases else manifest.canvas_count
        record.note("manifest", identity=_identity(manifest.identity), canvases=canvases)
        if pagination is not None:
            # A sound view is a canvas too.
            announced = pagination.image_views + (pagination.audio_views or 0)
            record.note("manifest", canvases_match_views=canvases == announced)

    if views is None:
        views = sample_views(pagination.image_views) if pagination is not None else ()
    for view in views:
        page = document.page(view)
        text = record.run(f"text:{view}", page.text)
        if text is not None:
            record.note(f"text:{view}", issue="ok" if text.strip() else "empty", identity=None)

        alto = record.run(f"alto:{view}", page.alto)
        if alto is not None:
            try:
                parsed = read_alto(alto)
            except AltoFormatError as exc:
                record.note(f"alto:{view}", issue="AltoFormatError", detail=str(exc))
            else:
                evidence = alto_identity(
                    parsed.alto_id, parsed.file_name, parsed.page_id, ark, view
                )
                record.note(f"alto:{view}", identity=_identity(evidence), words=parsed.words)

        info = record.run(f"info:{view}", page.iiif_info)
        if info is not None:
            record.note(f"info:{view}", identity=_identity(info.identity))
            if view in dimensions:
                record.note(
                    f"info:{view}",
                    size_matches_pagination=dimensions[view] == (info.width, info.height),
                )
    return {"ark": ark, "artifacts": record.artifacts}


def observe(gallica: Gallica, rows: list[dict[str, str]]) -> dict[str, Any]:
    documents: dict[str, Any] = {}
    for row in rows:
        if row["ark"] in documents:
            documents[row["ark"]]["strata"].append(row["stratum"])
            continue
        observed = observe_document(gallica, row["ark"])
        observed["strata"] = [row["stratum"]]
        documents[row["ark"]] = observed
        print(f"{row['ark']}: {len(observed['artifacts'])} artifacts", file=sys.stderr)
    return {
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "documents": documents,
    }


# Check -----------------------------------------------------------------------


def check(oracle: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    """Compare an observation with the oracle; the two § 6 rates and every difference."""
    differences: list[str] = []
    compared = conforming = with_identity = verified = 0
    for ark, expected in oracle["documents"].items():
        observed = observation["documents"].get(ark)
        if observed is None:
            differences.append(f"{ark}: not observed")
            continue
        for name, want in expected["artifacts"].items():
            got = observed["artifacts"].get(name)
            compared += 1
            if got is None:
                differences.append(f"{ark} {name}: not observed")
                continue
            keys = ("issue", "identity")
            if all(got.get(key) == want.get(key) for key in keys):
                conforming += 1
            else:
                differences.append(
                    f"{ark} {name}: expected {[want.get(k) for k in keys]}, got {[got.get(k) for k in keys]}"
                )
        for name, got in observed["artifacts"].items():
            if got.get("issue") != "ok" or name.split(":")[0] in NO_IDENTITY:
                continue
            with_identity += 1
            verified += got.get("identity") == "verified"
    return {
        "reviewed": bool(oracle.get("reviewed")),
        "issues_conforming": conforming / compared if compared else None,
        "artifacts_verified": verified / with_identity if with_identity else None,
        "compared": compared,
        "with_identity": with_identity,
        "differences": differences,
    }


# Command line ------------------------------------------------------------------


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("select")
    one.add_argument("--strata", type=Path, default=Path("bench/strata.json"))
    one.add_argument("--output", type=Path, default=Path("bench/documents.csv"))
    two = commands.add_parser("observe")
    two.add_argument("--documents", type=Path, default=Path("bench/documents.csv"))
    two.add_argument("--output", type=Path, required=True)
    three = commands.add_parser("check")
    three.add_argument("--oracle", type=Path, default=Path("bench/oracle.json"))
    three.add_argument("--observation", type=Path, required=True)
    three.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    application = "gallica-sdk-bench (+https://github.com/maribakulj/gallica-sdk)"
    if args.command == "select":
        strata = json.loads(args.strata.read_text(encoding="utf-8"))["strata"]
        rows = select(Gallica(application=application), strata)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"{len(rows)} documents", file=sys.stderr)
        return 0
    if args.command == "observe":
        observation = observe(Gallica(application=application), _read_rows(args.documents))
        _write_json(args.output, observation)
        return 0
    oracle = json.loads(args.oracle.read_text(encoding="utf-8"))
    observation = json.loads(args.observation.read_text(encoding="utf-8"))
    report = check(oracle, observation)
    _write_json(args.output, report)
    print(json.dumps({k: v for k, v in report.items() if k != "differences"}), file=sys.stderr)
    for line in report["differences"]:
        print(line, file=sys.stderr)
    return 0 if not report["differences"] and report["artifacts_verified"] in (1.0, None) else 1


if __name__ == "__main__":
    sys.exit(main())
