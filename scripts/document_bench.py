"""Documentary bench (roadmap, chantier A3): about sixty public documents, by strata.

Four steps; ``.github/workflows/banc.yml`` runs the network ones from a public network:

``select``
    Draw the documents of each stratum of ``bench/strata.json`` at random in the public
    SRU, with the seed written in the result; add the ARKs chosen by hand, and write
    ``bench/documents.csv``.
``observe``
    For each document, request its artifacts through the SDK (metadata, pagination,
    table of contents, IIIF manifest; text, ALTO and ``info.json`` of sample views),
    record the *issue* of each one (``ok``, ``empty``, ``transient`` or the error type)
    with its identity status, and compare services that know nothing of each other.
``propose``
    Turn an observation into an oracle to review. An artifact that met a passing
    incident (``transient``) is refused: an outage is not an expected issue.
``check``
    Compare an observation with the oracle, and count the cross-checks that hold.

The oracle is an observation reviewed by a person who knows the collections
(``reviewed`` in the file); until then comparing with it detects drift, not truth. The
cross-checks need no oracle: the image server and the pagination must give the same
size, the manifest as many canvases as the pagination has views, the ALTO the words of
the plain text. Where two services disagree, one of them, or the SDK, is wrong.
Requests go through the SDK and its default pacing (90 % of the published quotas).
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from gallica import Gallica, GallicaError
from gallica.identity import IdentityEvidence, alto_identity

T = TypeVar("T")

#: ``drawn``: ``<seed>:<rank>/<results of the query>``.
CSV_FIELDS = ("ark", "stratum", "title", "source", "query", "drawn")
DEFAULT_SEED = 20261210
#: Artifacts whose response gives the whole ARK. The ALTO and the TEI table only give its
#: number (``partial`` at best), the text nothing.
NAMES_THE_ARK = {"metadata", "pagination", "manifest", "info"}
#: Incidents of the moment: they say nothing of the document.
TRANSIENT = "transient"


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


#: Records read around each rank drawn, and ranks drawn at most for one document.
DRAW_PAGE = 10
MAX_DRAWS = 8


def select(gallica: Gallica, strata: list[dict[str, Any]], *, seed: int) -> list[dict[str, str]]:
    """Rows of ``documents.csv``: the hand-picked ARKs, then those drawn in the SRU.

    Each document is drawn on its own: a rank at random among all the results of the
    query, then the first record from there that fits the stratum. The first results of
    the SRU would be a sample of its relevance ranking. The same seed draws the same
    ranks, and the same documents as long as the index does not change.
    """
    rows: list[dict[str, str]] = []
    chosen: set[str] = set()

    def add(ark: str, stratum: str, title: str, source: str, query: str, drawn: str) -> None:
        chosen.add(ark)
        values = (ark, stratum, title, source, query, drawn)
        rows.append(dict(zip(CSV_FIELDS, values, strict=True)))

    for stratum in strata:
        name, query = stratum["id"], stratum.get("query")
        for ark in stratum.get("arks", []):
            add(ark, name, "", "manuel", "", "")
        missing = stratum["count"] - len(stratum.get("arks", []))
        if missing <= 0 or not query:
            continue
        # One generator per stratum: completing a stratum does not redraw the others.
        draw = random.Random(f"{seed}:{name}")
        taken = 0
        try:
            total = gallica.search(query, maximum_records=1, collapsing=False).total
        except GallicaError as exc:
            print(f"{name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        for _ in range(missing * MAX_DRAWS if total else 0):
            if taken == missing:
                break
            start = draw.randint(1, total)
            try:
                page = gallica.search(
                    query, start_record=start, maximum_records=DRAW_PAGE, collapsing=False
                )
            except GallicaError as exc:
                print(f"{name}, rank {start}: {type(exc).__name__}: {exc}", file=sys.stderr)
                continue
            found = next(
                (
                    item
                    for item in page.records
                    if item.ark
                    and item.ark not in chosen
                    and picks(stratum.get("pick"), item.ocr_quality)
                ),
                None,
            )
            if found is not None and found.ark is not None:
                rank = f"{seed}:{found.position}/{total}"
                add(found.ark, name, (found.title or "")[:120], "sru", query, rank)
                taken += 1
        if taken < missing:
            print(f"{name}: {taken} of {missing} found", file=sys.stderr)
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
                "issue": TRANSIENT if exc.retryable else type(exc).__name__,
                "status": getattr(exc, "status_code", None),
            }
            return None
        self.artifacts[name] = {"issue": "ok"}
        return value

    def note(self, name: str, **values: Any) -> None:
        self.artifacts[name].update(values)


def sample_views(image_views: int) -> tuple[int, ...]:
    """The first view, the middle one and one at random (the same at each observation)."""
    if image_views <= 0:
        return ()
    drawn = random.Random(f"{DEFAULT_SEED}:{image_views}").randint(1, image_views)
    return tuple(sorted({1, (image_views + 1) // 2, drawn}))


def _words(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", unicodedata.normalize("NFC", text).lower()))


def same_words(left: str, right: str) -> bool | None:
    """Whether two texts share at least 95 % of their words, whatever their order;
    ``None`` under twenty words, where one difference would decide."""
    one, two = _words(left), _words(right)
    longest = max(one.total(), two.total())
    return None if longest < 20 else (one & two).total() >= 0.95 * longest


def same_proportions(one: tuple[float, float], two: tuple[float, float]) -> bool:
    """Whether two sizes have the same shape, to one hundredth."""
    return abs(one[0] * two[1] / (one[1] * two[0]) - 1) <= 0.01


def observe_document(
    gallica: Gallica, ark: str, views: Iterable[int] | None = None
) -> dict[str, Any]:
    """Issue and identity of every artifact of one document, and what the services say
    of each other (``checks``: name → whether it holds)."""
    record = _Recorder()
    checks: dict[str, bool] = {}
    document = gallica.document(ark)

    metadata = record.run("metadata", document.metadata)
    if metadata is not None:
        record.note("metadata", identity=_identity(metadata.identity))

    pagination = record.run("pagination", document.pagination)
    dimensions: dict[int, tuple[int, int]] = {}
    if pagination is not None:
        record.note(
            "pagination",
            identity=_identity(pagination.identity),
            image_views=pagination.image_views,
            audio_views=pagination.audio_views,
            has_toc=pagination.has_toc,
            has_content=pagination.has_content,
            anomalies=list(pagination.anomalies),
        )
        # Counted in the bytes, without the parser of the SDK.
        listed = len(re.findall(rb"<ordre>\s*\d+\s*</ordre>", pagination.raw_content))
        checks["pagination: pages read = <ordre> in the response"] = (
            len(pagination.pages) == listed or bool(pagination.anomalies)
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
            checks["manifest: canvases = views of the pagination"] = canvases == announced

    if views is None:
        views = sample_views(pagination.image_views) if pagination is not None else ()
    for view in views:
        page = document.page(view)
        text = record.run(f"text:{view}", page.text)
        if text is not None:
            record.note(f"text:{view}", issue="ok" if text.strip() else "empty", identity=None)

        info = record.run(f"info:{view}", page.iiif_info)
        if info is not None:
            record.note(f"info:{view}", identity=_identity(info.identity))
            if view in dimensions:
                checks[f"info:{view}: size = pagination"] = dimensions[view] == (
                    info.width,
                    info.height,
                )

        alto = record.run(f"alto:{view}", page.alto)
        outcome = record.artifacts[f"alto:{view}"]["issue"]
        # A refusal (403) says nothing of the existence of the OCR.
        undecided = outcome in (TRANSIENT, "GallicaAccessError")
        if pagination is not None and pagination.has_content is not None and not undecided:
            checks[f"alto:{view}: served = hasContent"] = (alto is not None) == (
                pagination.has_content
            )
        if alto is None:
            continue
        evidence = alto_identity(alto.alto_id, alto.file_name, alto.page_id, ark, view)
        record.note(f"alto:{view}", identity=_identity(evidence), words=len(alto.words))
        if info is not None:
            checks[f"alto:{view}: proportions = info.json"] = same_proportions(
                (alto.width, alto.height), (info.width, info.height)
            )
        if text is not None:
            same = same_words(text, " ".join(word.text for word in alto.words))
            if same is not None:
                checks[f"alto:{view}: words = plain text"] = same
    return {"ark": ark, "artifacts": record.artifacts, "checks": checks}


def _incidents(observed: dict[str, Any]) -> int:
    return sum(got["issue"] == TRANSIENT for got in observed["artifacts"].values())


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
    # An incident of the first pass is often over by now (502 on images, observed).
    for ark in [ark for ark, observed in documents.items() if _incidents(observed)]:
        again = observe_document(gallica, ark)
        print(f"{ark}: observed again, {_incidents(again)} incidents left", file=sys.stderr)
        if _incidents(again) < _incidents(documents[ark]):
            documents[ark] = {**again, "strata": documents[ark]["strata"]}
    return {
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "documents": documents,
    }


# Oracle and check ------------------------------------------------------------


def propose(observation: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """An oracle to review, and the artifacts left out because of a passing incident."""
    documents: dict[str, Any] = {}
    refused: list[str] = []
    for ark, observed in observation["documents"].items():
        kept = {}
        for name, got in observed["artifacts"].items():
            if got["issue"] == TRANSIENT:
                refused.append(f"{ark} {name}")
            else:
                kept[name] = dict(got)
        documents[ark] = {"strata": observed.get("strata", []), "artifacts": kept}
    oracle = {"reviewed": False, "observed_at": observation["observed_at"], "documents": documents}
    return oracle, refused


def check(
    oracle: dict[str, Any] | None,
    observation: dict[str, Any],
    explained: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The rates of § 6, every difference with the oracle (when there is one), and every
    cross-check that fails, apart from those whose cause is known (``explained``:
    ``"<ark> <check>"`` → reason). ``undecided``: passing incidents, to observe again."""
    explained = explained or {}
    differences: list[str] = []
    undecided: list[str] = []
    compared = conforming = 0
    for ark, expected in (oracle or {"documents": {}})["documents"].items():
        observed = observation["documents"].get(ark)
        if observed is None:
            differences.append(f"{ark}: not observed")
            continue
        for name, want in expected["artifacts"].items():
            got = observed["artifacts"].get(name)
            if got is not None and got["issue"] == TRANSIENT:
                undecided.append(f"{ark} {name}")
                continue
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

    identities: Counter[str] = Counter()
    unnamed: list[str] = []
    failed: list[str] = []
    checks = 0
    for ark, observed in observation["documents"].items():
        for name, got in observed["artifacts"].items():
            if got["issue"] != "ok" or got.get("identity") is None:
                continue
            identities[got["identity"]] += 1
            if name.split(":")[0] in NAMES_THE_ARK and got["identity"] != "verified":
                unnamed.append(f"{ark} {name}: {got['identity']}")
        for name, holds in observed.get("checks", {}).items():
            checks += 1
            if not holds:
                failed.append(f"{ark} {name}")
    return {
        "reviewed": bool((oracle or {}).get("reviewed")),
        "issues_conforming": conforming / compared if compared else None,
        "compared": compared,
        "identities": dict(identities),
        "not_verified": unnamed,
        "cross_checks_holding": (checks - len(failed)) / checks if checks else None,
        "cross_checks": checks,
        "cross_checks_failed": [name for name in failed if name not in explained],
        "cross_checks_explained": {name: explained[name] for name in failed if name in explained},
        "incidents": sum(_incidents(observed) for observed in observation["documents"].values()),
        "undecided": undecided,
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
    one.add_argument("--seed", type=int, default=DEFAULT_SEED)
    oracle_command = commands.add_parser("propose")
    oracle_command.add_argument("--observation", type=Path, required=True)
    oracle_command.add_argument("--output", type=Path, default=Path("bench/oracle.json"))
    three = commands.add_parser("check")
    three.add_argument("--oracle", type=Path, default=Path("bench/oracle.json"))
    three.add_argument("--explained", type=Path, default=Path("bench/explained.json"))
    three.add_argument("--observation", type=Path, required=True)
    three.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    application = "gallica-sdk-bench (+https://github.com/maribakulj/gallica-sdk)"
    if args.command == "select":
        strata = json.loads(args.strata.read_text(encoding="utf-8"))["strata"]
        rows = select(Gallica(application=application), strata, seed=args.seed)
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
    observation = json.loads(args.observation.read_text(encoding="utf-8"))
    if args.command == "propose":
        proposed, refused = propose(observation)
        _write_json(args.output, proposed)
        for line in refused:
            print(f"left out, to observe again: {line}", file=sys.stderr)
        return 0
    oracle = json.loads(args.oracle.read_text(encoding="utf-8")) if args.oracle.exists() else None
    explained = (
        json.loads(args.explained.read_text(encoding="utf-8")) if args.explained.exists() else None
    )
    report = check(oracle, observation, explained)
    _write_json(args.output, report)
    lists = ("differences", "not_verified", "cross_checks_failed", "undecided")
    print(json.dumps({k: v for k, v in report.items() if k not in lists}), file=sys.stderr)
    for name in lists:
        for line in report[name]:
            print(f"{name}: {line}", file=sys.stderr)
    return 1 if report["differences"] else 0


if __name__ == "__main__":
    sys.exit(main())
