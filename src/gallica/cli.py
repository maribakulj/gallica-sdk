"""Command line: one JSON envelope per call, documented exit codes (docs/cli.md)."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import traceback
import warnings
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn, get_args

from ._version import __version__
from .agent import capabilities
from .client import Gallica
from .corpus import Corpus, CorpusLockedError, CorpusStatusReport
from .exceptions import GallicaError, GallicaIdentityError
from .export import ExportError, ExportReport, export_bag, export_csv
from .geometry import Evidence
from .identity import IdentityEvidence
from .limiting import SQLiteLimiterBackend
from .models import (
    Categories,
    DocumentMetadata,
    IIIFImageInfo,
    IIIFPresentationManifest,
    Pagination,
    SearchResults,
    TocDocument,
)
from .periodical import DatePrecision
from .schema import JSON_SCHEMA_DIALECT, to_json, type_schema
from .transport import RateLimiter, Transport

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

#: Capabilities without a command, and why: the parity test checks that every
#: capability has a command or a reason here (roadmap G).
NOT_IN_CLI: dict[str, str] = {
    "document": "a handle: every document command takes the ARK",
    "periodical": "a handle: years and issues take the ARK",
    "corpus": "a handle: corpus commands take the directory",
    "document_page": "a handle: page commands take the view",
    "search_all": "an unbounded walk: use search with --start-record, or the Python API",
    "document_text": "deprecated by the BnF: use text, view by view",
    "document_search_text": "positions are given per view by evidence",
    "document_search_text_all": "an unbounded walk: use evidence per view, or the Python API",
    "page_alto": "a whole page of words and boxes: the Python API or the corpus",
    "page_iiif_alto": "the same words as page_alto: the Python API",
    "document_fetch_metadata": "bytes as received: the Python API gives them",
    "document_fetch_pagination": "bytes as received: the Python API gives them",
    "document_fetch_iiif_manifest": "bytes as received: the Python API gives them",
    "page_fetch_text": "bytes as received: the Python API gives them",
    "page_fetch_alto": "bytes as received: the Python API gives them",
    "page_fetch_image": "bytes as received: the Python API gives them",
    "page_tiles": "regions for Page.image, which gives bytes: the Python API",
    "page_image": "bytes: the Python API or the corpus store them",
    "page_precomputed_image": "bytes: the Python API stores them",
    "search_results_write_jsonl": "writes a file from Python results",
    "periodical_all_issues": "a walk over every year: the Python API",
    "periodical_issues_on": "issues gives every issue of a year",
    "periodical_issue": "issues gives every issue of a year",
    "corpus_fetch": "a long download: the Python API reports per document",
    "corpus_fetch_iter": "a long download: the Python API reports per document",
}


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
    return to_json(value, raw=raw)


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


class UsageError(ValueError):
    """The command line itself is wrong: unknown command, missing or invalid argument."""


class _Parser(argparse.ArgumentParser):
    """Reports its errors as exceptions, so that they get the same envelope as others."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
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
    search.add_argument(
        "--ungrouped",
        action="store_true",
        help="One result per document instead of one per group (volumes, issues).",
    )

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
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        return _fail(exc, EXIT_USAGE, pretty=False)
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
                with _open(strict=bool(args.strict)) as gallica:
                    gateway = gallica.routes.base_url
                    data = _run(gallica, args)
    except GallicaIdentityError as exc:
        return _fail(exc, EXIT_IDENTITY, pretty=pretty)
    except GallicaError as exc:
        return _fail(exc, EXIT_RETRYABLE if exc.retryable else EXIT_ERROR, pretty=pretty)
    except (TypeError, ValueError) as exc:
        return _fail(exc, EXIT_USAGE, pretty=pretty)
    except (ExportError, CorpusLockedError, OSError, sqlite3.Error) as exc:
        return _fail(exc, EXIT_ERROR, pretty=pretty)
    except Exception as exc:  # noqa: BLE001 - the envelope is a promise: no error escapes it
        traceback.print_exc(file=sys.stderr)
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


#: Where the pacing is shared: a file, or ``off`` for this process only.
LIMITER_VARIABLE = "GALLICA_LIMITER"


def _limiter_path() -> Path | None:
    """The file that shares the pacing between the commands of one user: otherwise each
    command would start anew, and a shell loop would send requests without any pacing."""
    chosen = os.environ.get(LIMITER_VARIABLE, "").strip()
    if chosen:
        return None if chosen.lower() == "off" else Path(chosen)
    variable = "LOCALAPPDATA" if os.name == "nt" else "XDG_STATE_HOME"
    base = os.environ.get(variable, "")
    # The XDG specification says to ignore a relative path.
    state = Path(base) if Path(base).is_absolute() else Path.home() / ".local" / "state"
    return state / "gallica-sdk" / "limiter.sqlite"


@contextmanager
def _open(*, strict: bool) -> Iterator[Gallica]:
    """A client whose pacing is shared with the other commands of this user."""
    backend: SQLiteLimiterBackend | None = None
    try:
        path = _limiter_path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            backend = SQLiteLimiterBackend(path)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        warnings.warn(
            f"the pacing is not shared with the other commands: {exc} "
            f"(set {LIMITER_VARIABLE} to a writable file, or to off)",
            stacklevel=2,
        )
    try:
        limiter = None if backend is None else RateLimiter(backend=backend)
        transport = Transport(limiter=limiter)
        try:
            yield Gallica(transport=transport, strict=strict)
        finally:
            transport.close()
    finally:
        if backend is not None:
            backend.close()


def _fail(exc: BaseException, code: int, *, pretty: bool) -> int:
    print(f"gallica: {type(exc).__name__}: {exc}", file=sys.stderr)
    _dump(_error_payload(exc), pretty=pretty)
    return code


def _run(gallica: Gallica, args: argparse.Namespace) -> object:
    command = args.command
    if command == "search":
        return gallica.search(
            args.query,
            start_record=args.start_record,
            maximum_records=args.limit,
            collapsing=not args.ungrouped,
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
                {
                    "ark": issue.ark,
                    "label": issue.label,
                    "date": issue.date.isoformat() if issue.date else None,
                    "precision": issue.precision,
                }
                for issue in periodical.issues(args.year)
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


# Output schema -------------------------------------------------------------------

_ARK = {"type": "string"}


def _object(**properties: Mapping[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _data_schemas(defs: dict[str, object]) -> dict[str, dict[str, object]]:
    """The schema of ``data`` for each command."""
    integer: dict[str, object] = {"type": "integer"}
    string: dict[str, object] = {"type": "string"}
    return {
        "capabilities": {"type": "array", "items": {"type": "object"}},
        "search": type_schema(SearchResults, defs),
        "categories": type_schema(Categories, defs),
        "metadata": type_schema(DocumentMetadata, defs),
        "page-count": _object(ark=_ARK, page_count=integer),
        "pagination": type_schema(Pagination, defs),
        "toc": type_schema(TocDocument, defs),
        "iiif-manifest": type_schema(IIIFPresentationManifest, defs),
        "iiif-info": type_schema(IIIFImageInfo, defs),
        "text": _object(ark=_ARK, view=integer, text=string),
        "evidence": _object(
            ark=_ARK,
            view=integer,
            query=string,
            evidence={"type": "array", "items": type_schema(Evidence, defs)},
        ),
        "years": _object(ark=_ARK, years={"type": "array", "items": integer}),
        "issues": _object(
            ark=_ARK,
            year=integer,
            issues={
                "type": "array",
                "items": _object(
                    ark=_ARK,
                    label={"type": "string"},
                    date={"type": ["string", "null"], "format": "date"},
                    precision={"enum": list(get_args(DatePrecision))},
                ),
            },
        ),
        "export": type_schema(ExportReport, defs),
        "export-csv": type_schema(ExportReport, defs),
        "corpus-status": type_schema(CorpusStatusReport, defs),
    }


def output_schema() -> dict[str, object]:
    """JSON Schema (2020-12) of everything the command line prints on stdout."""
    defs: dict[str, object] = {}
    data = _data_schemas(defs)
    identity = {"anyOf": [{"type": "null"}, type_schema(IdentityEvidence, defs)]}
    nullable_string = {"type": ["string", "null"]}
    success = {
        "type": "object",
        "required": ["ok", "command", "data", "identity", "provenance", "warnings"],
        "properties": {
            "ok": {"const": True},
            "command": {"enum": list(COMMANDS)},
            "data": {},
            "identity": identity,
            "provenance": _object(
                sdk_version={"type": "string"},
                gateway=nullable_string,
                retrieved_at={"type": "string", "format": "date-time"},
            ),
            "warnings": {"type": "array", "items": {"type": "string"}},
        },
        "additionalProperties": False,
        "allOf": [
            {
                "if": {"properties": {"command": {"const": command}}},
                "then": {"properties": {"data": schema}},
            }
            for command, schema in data.items()
        ],
    }
    failure = _object(
        ok={"const": False},
        error=_object(
            type={"type": "string"},
            message={"type": "string"},
            retryable={"type": "boolean"},
            status={"type": ["integer", "null"]},
            reference=nullable_string,
            not_before={"anyOf": [{"type": "null"}, {"type": "string", "format": "date-time"}]},
        ),
    )
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "title": "Output of the gallica command line",
        "oneOf": [{"$ref": "#/$defs/success"}, {"$ref": "#/$defs/failure"}],
        "$defs": {"success": success, "failure": failure, **defs},
    }


def mcp_tools() -> list[dict[str, object]]:
    """Tool descriptors (name, description, input schema) for an MCP server that runs
    the commands: one per command, read from the argument parser."""
    tools: list[dict[str, object]] = []
    subparsers = next(
        action
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    helps = {choice.dest: choice.help for choice in subparsers._choices_actions}
    for name, parser in subparsers.choices.items():
        properties: dict[str, object] = {}
        required: list[str] = []
        for action in parser._actions:
            if isinstance(action, argparse._HelpAction):
                continue
            schema: dict[str, object]
            if isinstance(action, argparse._StoreTrueAction):
                schema = {"type": "boolean", "default": False}
            elif action.type in (int, _positive_int, _bounded_records):
                schema = {"type": "integer", "minimum": 1}
                if action.type is _bounded_records:
                    schema["maximum"] = 50
            else:
                schema = {"type": "string"}
            if action.choices is not None:
                schema["enum"] = list(action.choices)
            if action.default not in (None, False, argparse.SUPPRESS):
                schema["default"] = action.default
            if action.help:
                schema["description"] = action.help
            properties[action.dest] = schema
            if action.required or not action.option_strings:
                required.append(action.dest)
        tools.append(
            {
                "name": f"gallica_{name.replace('-', '_')}",
                "description": helps.get(name) or name,
                "capability": COMMANDS[name],
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            }
        )
    return tools
