"""Command line: one JSON envelope per call, documented exit codes (docs/cli.md)."""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from datetime import UTC, date, datetime, timedelta
from enum import Enum

from ._version import __version__
from .agent import capabilities
from .client import Gallica
from .corpus import Corpus, CorpusLockedError
from .exceptions import GallicaError, GallicaIdentityError
from .export import ExportError, export_bag, export_csv
from .models import DublinCoreRecord, SearchResults

#: Exit codes, documented in docs/cli.md.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_RETRYABLE = 3
EXIT_IDENTITY = 4

#: CLI command → capability id (see :func:`gallica.capabilities`); ``None``: no request.
COMMANDS: dict[str, str | None] = {
    "capabilities": None,
    "search": "search",
    "categories": "categories",
    "metadata": "document_metadata",
    "page-count": "document_page_count",
    "pagination": "document_pagination",
    "toc": "document_toc",
    "iiif-manifest": "document_iiif_manifest",
    "iiif-info": "page_iiif_info",
    "text": "page_text",
    "evidence": "page_evidence",
    "years": "periodical_years",
    "issues": "periodical_issues",
    "export": None,
    "export-csv": None,
    "corpus-status": "corpus_status",
}

_RAW_FIELDS = frozenset({"raw_xml", "raw_json", "raw"})
#: Left out even with ``--raw``: bytes have no faithful JSON form, and
#: ``raw_content`` is the byte-exact copy of ``raw_xml``, which ``--raw`` gives.
_BYTES_FIELDS = frozenset({"raw_content"})
#: ``records`` duplicates ``items``, which adds position, ARK and extra data.
_DUPLICATES: dict[type, frozenset[str]] = {SearchResults: frozenset({"records"})}


def _bounded_records(value: str) -> int:
    parsed = int(value)
    if not 1 <= parsed <= 50:
        raise argparse.ArgumentTypeError("limit must be between 1 and 50")
    return parsed


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("value must be >= 1")
    return parsed


def _jsonable(value: object, *, raw: bool) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        if isinstance(value, DublinCoreRecord):
            return value.as_dict()
        skipped = _DUPLICATES.get(type(value), frozenset()) | _BYTES_FIELDS
        if not raw:
            skipped |= _RAW_FIELDS
        return {
            item.name: _jsonable(getattr(value, item.name), raw=raw)
            for item in fields(value)
            if item.name not in skipped
        }
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item, raw=raw) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item, raw=raw) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _dump(payload: object, *, pretty: bool) -> None:
    if pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True))


def _now() -> datetime:
    return datetime.now(UTC)


def _error_payload(exc: BaseException) -> dict[str, object]:
    retry_after = getattr(exc, "retry_after", None)
    not_before = None
    if isinstance(retry_after, (int, float)) and not isinstance(retry_after, bool):
        not_before = (_now() + timedelta(seconds=retry_after)).isoformat(timespec="seconds")
    return {
        "ok": False,
        "error": {
            "type": type(exc).__name__,
            "message": str(exc),
            "retryable": bool(getattr(exc, "retryable", False)),
            "status": getattr(exc, "status_code", None),
            "reference": getattr(exc, "reference", None),
            "not_before": not_before,
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gallica", description="Typed access to Gallica through the BnF API gateway."
    )
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output.")
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Include the responses as received (raw_xml, raw_json, raw).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Refuse responses that do not say which resource they are about (exit code 4).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("capabilities", help="Describe every public operation (no request).")

    search = subparsers.add_parser("search", help="Run one SRU search page.")
    search.add_argument("query")
    search.add_argument("--limit", type=_bounded_records, default=10)
    search.add_argument("--start-record", type=_positive_int, default=1)

    categories = subparsers.add_parser("categories", help="Fetch typed Categories refinements.")
    categories.add_argument("query")

    for name, help_text in (
        ("metadata", "Fetch typed metadata for one ARK."),
        ("page-count", "Fetch the number of image views for one ARK."),
        ("pagination", "Fetch the complete typed Pagination structure."),
        ("toc", "Fetch the table of contents (HTML or TEI, TEI entries read)."),
        ("iiif-manifest", "Fetch typed IIIF Presentation metadata."),
        ("years", "List the years of a periodical."),
    ):
        subparsers.add_parser(name, help=help_text).add_argument("ark")

    for name, help_text in (
        ("iiif-info", "Fetch typed IIIF Image info.json metadata of one view."),
        ("text", "Fetch the plain OCR text of one view."),
    ):
        view_command = subparsers.add_parser(name, help=help_text)
        view_command.add_argument("ark")
        view_command.add_argument("view", type=_positive_int)

    evidence = subparsers.add_parser(
        "evidence", help="Locate a query on one view: regions, IIIF URLs, permalinks."
    )
    evidence.add_argument("ark")
    evidence.add_argument("view", type=_positive_int)
    evidence.add_argument("query")

    issues = subparsers.add_parser("issues", help="List the issues of a periodical for one year.")
    issues.add_argument("ark")
    issues.add_argument("year", type=_positive_int)

    export = subparsers.add_parser(
        "export", help="Write a corpus as a BagIt bag holding an RO-Crate (no request)."
    )
    export.add_argument("corpus", help="Corpus directory written by Corpus.fetch.")
    export.add_argument("destination", help="Directory to create for the bag.")
    export.add_argument("--title", required=True)
    export.add_argument("--description", required=True)
    export.add_argument(
        "--license", required=True, dest="license_url", help="URL of the license of the corpus."
    )
    export.add_argument("--author", help="Person who made the corpus.")
    export.add_argument("--publisher", help="Organization that publishes the corpus.")

    table = subparsers.add_parser(
        "export-csv",
        help="Write the artifacts of a corpus as one CSV table, with rights (no request).",
    )
    table.add_argument("corpus", help="Corpus directory written by Corpus.fetch.")
    table.add_argument("destination", help="CSV file to create.")

    status = subparsers.add_parser(
        "corpus-status",
        help="Expected against stored artifacts of a corpus directory (no request).",
    )
    status.add_argument("corpus", help="Corpus directory written by Corpus.fetch.")
    status.add_argument(
        "--verify", action="store_true", help="Also check the SHA-256 of every stored file."
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    pretty = bool(args.pretty)
    retrieved_at = _now().isoformat(timespec="seconds")
    gateway: str | None = None
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            if args.command == "capabilities":
                data: object = capabilities()
            elif args.command == "export-csv":
                data = export_csv(args.corpus, args.destination)
            elif args.command == "corpus-status":
                data = Corpus.status(args.corpus, verify=bool(args.verify))
            elif args.command == "export":
                data = export_bag(
                    args.corpus,
                    args.destination,
                    title=args.title,
                    description=args.description,
                    license_url=args.license_url,
                    author=args.author,
                    publisher=args.publisher,
                )
            else:
                with Gallica(strict=bool(args.strict)) as gallica:
                    gateway = gallica.routes.base_url
                    data = _run(gallica, args)
    except GallicaIdentityError as exc:
        return _fail(exc, EXIT_IDENTITY, pretty=pretty)
    except GallicaError as exc:
        return _fail(exc, EXIT_RETRYABLE if exc.retryable else EXIT_ERROR, pretty=pretty)
    except (TypeError, ValueError) as exc:
        return _fail(exc, EXIT_USAGE, pretty=pretty)
    except (ExportError, CorpusLockedError) as exc:
        return _fail(exc, EXIT_ERROR, pretty=pretty)
    _dump(
        {
            "ok": True,
            "command": args.command,
            "data": _jsonable(data, raw=bool(args.raw)),
            "identity": _jsonable(getattr(data, "identity", None), raw=False),
            "provenance": {
                "sdk_version": __version__,
                "gateway": gateway,
                "retrieved_at": retrieved_at,
            },
            "warnings": [str(warning.message) for warning in caught],
        },
        pretty=pretty,
    )
    return EXIT_OK


def _fail(exc: BaseException, code: int, *, pretty: bool) -> int:
    print(f"gallica: {type(exc).__name__}: {exc}", file=sys.stderr)
    _dump(_error_payload(exc), pretty=pretty)
    return code


def _run(gallica: Gallica, args: argparse.Namespace) -> object:
    command = args.command
    if command == "search":
        return gallica.search(
            args.query, start_record=args.start_record, maximum_records=args.limit
        )
    if command == "categories":
        return gallica.categories(args.query)
    if command == "years":
        periodical = gallica.periodical(args.ark)
        return {"ark": periodical.ark, "years": list(periodical.years())}
    if command == "issues":
        periodical = gallica.periodical(args.ark)
        return {
            "ark": periodical.ark,
            "year": args.year,
            "issues": [
                {"date": when.isoformat(), "ark": issue.ark}
                for when, issue in periodical.issues(args.year)
            ],
        }
    document = gallica.document(args.ark)
    if command == "metadata":
        return document.metadata()
    if command == "page-count":
        return {"ark": document.ark, "page_count": document.page_count()}
    if command == "pagination":
        return document.pagination()
    if command == "toc":
        return document.toc()
    if command == "iiif-manifest":
        return document.iiif_manifest()
    page = document.page(args.view)
    if command == "iiif-info":
        return page.iiif_info()
    if command == "text":
        return {"ark": document.ark, "view": page.number, "text": page.text()}
    if command == "evidence":
        return {
            "ark": document.ark,
            "view": page.number,
            "query": args.query,
            "evidence": list(page.evidence(args.query)),
        }
    raise RuntimeError(f"unhandled command: {command}")


if __name__ == "__main__":
    raise SystemExit(main())
