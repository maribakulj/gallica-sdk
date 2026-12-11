"""Export a corpus as a BagIt bag whose payload is an RO-Crate, or as a CSV table
(roadmap F8).

The bag follows BagIt 1.0 (RFC 8493); its ``data/`` directory is an RO-Crate 1.1
("Bagged RO-Crate") and stays a corpus directory: the files and the responses they come
from, ``runs.jsonl`` (what was asked, when, from which search), the journal with what
failed and what does not exist, the same as a CSV table, and ``ro-crate-metadata.json``.
``Corpus.status`` says of the bag what it said of the corpus: whoever receives it knows
what is not in it. Every file is checked against the journal (size and SHA-256) before
it is copied.

Both exports carry, for each document, its title, the rights and source of its notice
(``dc:rights``, ``dc:source``, free text), and, when the corpus holds its IIIF manifest,
the rights URI and the statement to display. They are passed on, never summarized.
"""

from __future__ import annotations

import csv
import errno
import hashlib
import io
import json
import os
import shutil
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, get_args

from ._version import __version__
from .corpus import (
    JOURNAL_NAME,
    RUNS_NAME,
    ArtifactState,
    CorpusArtifactRecord,
    CorpusStatusReport,
    _directory_lock,
    _read_lines,
    _stored_record,
    corpus_status,
)
from .formats.iiif import IIIFFormatError, Rights, read_rights
from .routes import ARK_NAAN, permalink

BAGIT_VERSION = "1.0"
CSV_NAME = "artifacts.csv"
RO_CRATE_VERSION = "1.1"
_PROJECT_URL = "https://github.com/maribakulj/gallica-sdk"
_CHUNK = 1 << 20
_ALGORITHMS = ("sha256", "sha512")
_STATES: tuple[ArtifactState, ...] = get_args(ArtifactState)


class ExportError(RuntimeError):
    """The corpus cannot be exported as it is; nothing was written at the destination."""


@dataclass(frozen=True, slots=True)
class ExportReport:
    path: str
    #: Corpus artifacts in the bag (the journal and the RO-Crate metadata excluded).
    artifacts: int
    #: Bytes of the corpus artifacts and of the responses kept beside them.
    payload_bytes: int
    #: Whether the corpus holds everything that exists of what its last plan asked for;
    #: ``None`` when it has no plan (``runs.jsonl`` missing).
    complete: bool | None = None
    #: Artifacts of the plan whose last attempt failed, and never attempted.
    failed: int = 0
    missing: int = 0
    #: Documents whose IIIF manifest is not in the corpus: their rights are known only by
    #: the free text of the notice.
    without_rights_statement: int = 0


def _corpus_root(corpus: str | Path) -> Path:
    """The corpus directory; an export never creates it (the lock would)."""
    root = Path(corpus)
    if not (root / JOURNAL_NAME).is_file():
        raise ExportError(f"{root} is not a corpus directory (no {JOURNAL_NAME})")
    return root


@contextmanager
def _reading(root: Path) -> Iterator[None]:
    """Lock the corpus while it is read; a directory that cannot be written to (archive,
    read-only share) needs no lock, and every file is checked anyway."""
    lock = _directory_lock(root)
    try:
        lock.__enter__()
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOLCK, errno.ENOTSUP):
            raise
        yield
        return
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


@dataclass(slots=True)
class _Journal:
    """The journal reduced to its last word on each artifact."""

    stored: dict[str, CorpusArtifactRecord] = field(default_factory=dict)
    #: Failures later than the stored copy, if any.
    failures: dict[str, dict[str, Any]] = field(default_factory=dict)
    absences: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    def lines(self) -> Iterator[dict[str, Any]]:
        for path in sorted(self.stored):
            record = self.stored[path]
            yield {"event": "stored", "ark": record.ark, "artifact": asdict(record)}
        for path in sorted(self.failures):
            yield self.failures[path]
        for key in sorted(self.absences):
            yield self.absences[key]


def _read_journal(path: Path) -> _Journal:
    journal = _Journal()
    for line in _read_lines(path):
        ark = str(line.get("ark"))
        failure, absence = line.get("failure"), line.get("absence")
        if (record := _stored_record(json.dumps(line))) is not None:
            journal.stored[record.path] = record
            journal.failures.pop(record.path, None)
            journal.absences.pop((record.ark, record.kind), None)
        elif line.get("event") == "failed" and isinstance(failure, dict):
            journal.failures[str(failure.get("path"))] = line
        elif line.get("event") == "absent" and isinstance(absence, dict):
            journal.absences[ark, str(absence.get("kind"))] = line
        elif line.get("event") == "rejected":
            # Refused by the checks of a later version, and asked again: its file is not
            # exported unless a new one was stored since.
            journal.stored.pop(str(line.get("path")), None)
    return journal


def _partial(target: Path) -> Path:
    """Where the export is built before it is renamed; never over an existing one, which
    may be another export under way."""
    partial = target.with_name(f".{target.name}.partial")
    if partial.exists():
        raise ExportError(
            f"{partial} exists: another export is under way, or one was killed; "
            "in that case delete it and start again"
        )
    return partial


def _safe_relative(path: str) -> PurePosixPath:
    relative = PurePosixPath(path)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
        or "\\" in path
    ):
        raise ExportError(f"journal path {path!r} is not a plain relative path")
    return relative


def _files(record: CorpusArtifactRecord) -> Iterator[tuple[str, int, str]]:
    """The files of an artifact: itself, and its response when it is kept beside."""
    yield record.path, record.size, record.sha256
    if record.received_path not in (None, record.path):
        yield str(record.received_path), record.received_size or 0, str(record.received_sha256)


def _copy_checked(
    source: Path, target: Path, path: str, expected_size: int, sha256: str
) -> dict[str, str]:
    digests = {name: hashlib.new(name) for name in _ALGORITHMS}
    size = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        reader = source.open("rb")
    except FileNotFoundError as exc:
        raise ExportError(f"{path} is in the journal but missing") from exc
    with reader, target.open("xb") as writer:
        while chunk := reader.read(_CHUNK):
            size += len(chunk)
            for digest in digests.values():
                digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    sums = {name: digest.hexdigest() for name, digest in digests.items()}
    if size != expected_size or sums["sha256"] != sha256:
        raise ExportError(f"{path} differs from the journal (size or SHA-256)")
    return sums


def _write_payload(target: Path, content: bytes) -> dict[str, str]:
    target.write_bytes(content)
    return {name: hashlib.new(name, content).hexdigest() for name in _ALGORITHMS}


def _json_lines(lines: Iterable[dict[str, Any]]) -> bytes:
    return "".join(
        json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n" for line in lines
    ).encode("utf-8")


def _manifest(entries: Iterable[tuple[str, dict[str, str]]], algorithm: str) -> bytes:
    # RFC 8493 § 2.1.3: "checksum filepath", one per line, filepath percent-encoding
    # only for CR, LF and %, which journal paths never contain.
    return "".join(f"{sums[algorithm]}  {path}\n" for path, sums in entries).encode("utf-8")


#: Columns of the CSV export: one row per stored or failed artifact, and one per kind of
#: artifact a document does not have.
CSV_COLUMNS = (
    "ark",
    "kind",
    "view",
    "width",
    "outcome",
    "error",
    "path",
    "media_type",
    "size",
    "sha256",
    "received_path",
    "received_sha256",
    "transformation",
    "identity",
    "source_url",
    "retrieved_at",
    "run_id",
    "version",
    "title",
    "rights_uri",
    "required_statement",
    "dc_rights",
    "dc_source",
)


@dataclass(frozen=True, slots=True)
class _DocumentInfo:
    title: str | None = None
    #: ``dc:rights`` and ``dc:source`` of the notice: free text, with its language.
    dc_rights: tuple[str, ...] = ()
    dc_source: tuple[str, ...] = ()
    #: ``rights`` and ``requiredStatement`` of the IIIF manifest.
    rights: Rights | None = None


def _document_info(
    root: Path, records: Iterable[CorpusArtifactRecord]
) -> dict[str, _DocumentInfo]:
    """Title, rights and source of each document, from its stored notice and manifest
    when they are intact (same SHA-256 as recorded)."""
    notices: dict[str, dict[str, object]] = {}
    languages: dict[str, dict[str, object]] = {}
    rights: dict[str, Rights] = {}
    for record in records:
        if record.kind not in ("metadata", "iiif-manifest"):
            continue
        try:
            content = (root / _safe_relative(record.path)).read_bytes()
            if hashlib.sha256(content).hexdigest() != record.sha256:
                continue
            payload = json.loads(content)
            if record.kind == "iiif-manifest":
                rights[record.ark] = read_rights(payload)
            elif isinstance(payload["fields"], dict):
                notices[record.ark] = payload["fields"]
                languages[record.ark] = dict(payload.get("languages") or {})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IIIFFormatError):
            continue

    def values(ark: str, name: str) -> tuple[str, ...]:
        raw = notices.get(ark, {}).get(name) or []
        return tuple(str(value) for value in raw) if isinstance(raw, list) else ()

    def tagged(ark: str, name: str) -> tuple[str, ...]:
        """The values followed by their language: ``domaine public [fre]``."""
        tags = languages.get(ark, {}).get(name)
        found = values(ark, name)
        if not isinstance(tags, list) or len(tags) != len(found):
            return found
        return tuple(
            f"{value} [{tag}]" if tag else value for value, tag in zip(found, tags, strict=True)
        )

    return {
        ark: _DocumentInfo(
            title=next(iter(values(ark, "title")), None),
            dc_rights=tagged(ark, "rights"),
            dc_source=tagged(ark, "source"),
            rights=rights.get(ark),
        )
        for ark in notices.keys() | rights.keys()
    }


def _cell(value: str) -> str:
    """Free text for a spreadsheet: a leading ``=``, ``+``, ``-``, ``@``, tab or return
    would make it a formula, so it is preceded by an apostrophe (OWASP, CSV injection)."""
    return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _csv(journal: _Journal, info: dict[str, _DocumentInfo]) -> bytes:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, CSV_COLUMNS, restval="", lineterminator="\n")
    writer.writeheader()

    def write(ark: str, row: dict[str, object]) -> None:
        document = info.get(ark, _DocumentInfo())
        rights = document.rights
        writer.writerow(
            {
                "ark": ark,
                **{name: value for name, value in row.items() if value is not None},
                "title": _cell(document.title or ""),
                "rights_uri": _cell((rights.uri if rights else None) or ""),
                "required_statement": _cell(" | ".join(rights.statement) if rights else ""),
                "dc_rights": _cell(" | ".join(document.dc_rights)),
                "dc_source": _cell(" | ".join(document.dc_source)),
            }
        )

    for _, record in sorted(journal.stored.items()):
        row = {name: value for name, value in asdict(record).items() if name in CSV_COLUMNS}
        write(record.ark, {**row, **_place(record.parameters)})
    for path, line in sorted(journal.failures.items()):
        failure = line["failure"]
        write(
            str(line.get("ark")),
            {
                "kind": failure.get("kind"),
                **_place(failure.get("parameters")),
                "outcome": "failed",
                "error": _cell(f"{failure.get('error_type')}: {failure.get('message')}"),
                "path": path,
                "run_id": failure.get("run_id"),
            },
        )
    for (ark, kind), line in sorted(journal.absences.items()):
        absence = line["absence"]
        write(
            ark,
            {
                "kind": kind,
                "outcome": "absent",
                "error": f"{absence.get('reason')}: {absence.get('evidence')}",
                "run_id": absence.get("run_id"),
            },
        )
    return stream.getvalue().encode("utf-8")


def _place(parameters: object) -> dict[str, object]:
    if not isinstance(parameters, dict):
        return {}
    return {name: parameters.get(name) for name in ("view", "width")}


def _one_or_many(ids: list[str]) -> object:
    """JSON-LD value: a single reference, or a list when there are several."""
    refs = [{"@id": identifier} for identifier in ids]
    return refs[0] if len(refs) == 1 else refs


def _file_entity(record: CorpusArtifactRecord) -> Iterator[dict[str, object]]:
    beside = record.received_path not in (None, record.path)
    common: dict[str, object] = {"about": {"@id": permalink(record.ark)}}
    entity: dict[str, object] = {
        "@id": record.path,
        "@type": "File",
        "name": f"{record.kind} of {record.ark}",
        # The media type without parameters (``text/plain``, not ``…; charset``).
        "encodingFormat": record.media_type.split(";")[0].strip(),
        "contentSize": str(record.size),
        "dateCreated": record.retrieved_at,
        **common,
    }
    if beside:
        entity["isBasedOn"] = {"@id": str(record.received_path)}
        received_type = record.headers.get("content-type", record.media_type)
        yield {
            "@id": str(record.received_path),
            "@type": "File",
            "name": f"{record.kind} of {record.ark}, response as received",
            "encodingFormat": received_type.split(";")[0].strip(),
            "contentSize": str(record.received_size),
            "contentUrl": record.source_url,
            "dateCreated": record.retrieved_at,
            **common,
        }
    else:
        entity["contentUrl"] = record.source_url
    yield entity


def _run_entities(runs: list[dict[str, Any]], journal: _Journal) -> Iterator[dict[str, object]]:
    """One ``CreateAction`` per run, and one ``SoftwareApplication`` per SDK version."""
    results: dict[str | None, list[str]] = {}
    sources: dict[str | None, set[str]] = {}
    for path, record in sorted(journal.stored.items()):
        results.setdefault(record.run_id, []).append(path)
        sources.setdefault(record.run_id, set()).add(record.ark)
    finished = {line.get("run_id"): line for line in runs if line.get("event") == "finished"}
    versions: set[str] = set()
    for line in runs:
        run_id = line.get("run_id")
        if line.get("event") != "started" or run_id not in results:
            continue  # a run that stored nothing still in the corpus: see runs.jsonl
        version = str(line.get("sdk_version"))
        versions.add(version)
        end = finished.get(run_id)
        status = "CompletedActionStatus" if end else "FailedActionStatus"
        yield {
            "@id": f"#run-{run_id}",
            "@type": "CreateAction",
            "name": "Retrieval through the BnF API gateway",
            "description": f"Plan, selection and pacing: run_id {run_id} in {RUNS_NAME}.",
            "instrument": {"@id": f"#gallica-sdk-{version}"},
            "object": _one_or_many([permalink(ark) for ark in sorted(sources[run_id])]),
            "result": _one_or_many(results[run_id]),
            "startTime": line.get("at"),
            **({"endTime": end.get("at")} if end else {}),
            "actionStatus": {"@id": f"http://schema.org/{status}"},
        }
    for version in sorted(versions):
        yield {
            "@id": f"#gallica-sdk-{version}",
            "@type": "SoftwareApplication",
            "name": "gallica-sdk",
            "version": version,
            "url": _PROJECT_URL,
        }


def _completeness(status: CorpusStatusReport) -> str:
    """One sentence for whoever receives the bag."""
    if status.plan is None:
        return "Completeness unknown: the corpus has no plan."
    counts = ", ".join(
        f"{status.count(state)} {state}"
        for state in _STATES
        if status.count(state)
    )
    word = "Complete" if status.complete else "Incomplete"
    return f"{word} against plan {status.plan_id}: {counts or 'nothing expected'}."


def _ro_crate(
    journal: _Journal,
    runs: list[dict[str, Any]],
    *,
    title: str,
    description: str,
    license_url: str,
    author: str | None,
    publisher: str | None,
    today: str,
    info: dict[str, _DocumentInfo],
    completeness: str,
) -> bytes:
    records = [record for _, record in sorted(journal.stored.items())]
    documents = sorted({record.ark for record in records})
    tables = [JOURNAL_NAME, CSV_NAME, *([RUNS_NAME] if runs else [])]
    files = [entity for record in records for entity in _file_entity(record)]
    root: dict[str, object] = {
        "@id": "./",
        "@type": "Dataset",
        "name": title,
        "description": description,
        "datePublished": today,
        "hasPart": [{"@id": name} for name in tables] + [{"@id": file["@id"]} for file in files],
        "about": _one_or_many([permalink(ark) for ark in documents]),
        "license": {"@id": license_url},
        "additionalProperty": {"@id": "#completeness"},
    }
    contextual: list[dict[str, object]] = [
        {
            "@id": "#completeness",
            "@type": "PropertyValue",
            "name": "completeness",
            "value": completeness,
        }
    ]
    if author is not None:
        root["author"] = {"@id": "#author"}
        contextual.append({"@id": "#author", "@type": "Person", "name": author})
    if publisher is not None:
        root["publisher"] = {"@id": "#publisher"}
        contextual.append({"@id": "#publisher", "@type": "Organization", "name": publisher})
    graph: list[dict[str, object]] = [
        {
            "@id": "ro-crate-metadata.json",
            "@type": "CreativeWork",
            "conformsTo": {"@id": f"https://w3id.org/ro/crate/{RO_CRATE_VERSION}"},
            "about": {"@id": "./"},
        },
        root,
        {
            "@id": JOURNAL_NAME,
            "@type": "File",
            "name": "Journal of the artifacts",
            "description": "One JSON line per artifact stored, failed or known not to exist: "
            "request, source URL, retrieval time, size, SHA-256, identity (see docs/corpus.md).",
            "encodingFormat": "application/x-ndjson",
        },
        {
            "@id": CSV_NAME,
            "@type": "File",
            "name": "Table of the artifacts",
            "description": "The journal as a table, failures and absences included, with the "
            "title, rights and source of each document.",
            "encodingFormat": "text/csv",
        },
    ]
    if runs:
        graph.append(
            {
                "@id": RUNS_NAME,
                "@type": "File",
                "name": "Runs",
                "description": "One JSON line when a run starts (plan, search the documents come "
                "from, pacing, SDK version) and one when it ends.",
                "encodingFormat": "application/x-ndjson",
            }
        )
    graph.extend(files)
    licenses = {license_url}
    for ark in documents:
        document = info.get(ark, _DocumentInfo())
        entity: dict[str, object] = {
            "@id": permalink(ark),
            "@type": "CreativeWork",
            "name": document.title or ark,
            "identifier": f"ark:/{ARK_NAAN}/{ark}",
        }
        rights = document.rights
        if rights is not None and rights.uri:
            entity["license"] = {"@id": rights.uri}
            licenses.add(rights.uri)
        if rights is not None and rights.statement:
            entity["creditText"] = " | ".join(rights.statement)
        # The notice's own words (often one statement per language), under its own terms:
        # "domaine public" there does not say what the manifest's rights URI says.
        if document.dc_rights:
            entity["dcRights"] = list(document.dc_rights)
        if document.dc_source:
            entity["dcSource"] = list(document.dc_source)
        graph.append(entity)
    graph.extend(_run_entities(runs, journal))
    graph.extend(contextual)
    graph.extend({"@id": url, "@type": "CreativeWork", "name": url} for url in sorted(licenses))
    # creditText is a schema.org term younger than the RO-Crate 1.1 context, dcRights and
    # dcSource are Dublin Core: added by their IRI (RO-Crate 1.1, "Extending RO-Crate").
    context: list[object] = [
        f"https://w3id.org/ro/crate/{RO_CRATE_VERSION}/context",
        {
            "creditText": "http://schema.org/creditText",
            "dcRights": "http://purl.org/dc/elements/1.1/rights",
            "dcSource": "http://purl.org/dc/elements/1.1/source",
        },
    ]
    payload = {"@context": context, "@graph": graph}
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"


def _report(
    target: Path,
    journal: _Journal,
    status: CorpusStatusReport,
    info: dict[str, _DocumentInfo],
) -> ExportReport:
    documents = {record.ark for record in journal.stored.values()}
    return ExportReport(
        path=str(target),
        artifacts=len(journal.stored),
        payload_bytes=sum(size for r in journal.stored.values() for _, size, _ in _files(r)),
        complete=None if status.plan is None else status.complete,
        failed=status.count("failed"),
        missing=status.count("missing"),
        without_rights_statement=sum(
            1 for ark in documents if (known := info.get(ark)) is None or known.rights is None
        ),
    )


def export_bag(
    corpus: str | Path,
    destination: str | Path,
    *,
    title: str,
    description: str,
    license_url: str,
    author: str | None = None,
    publisher: str | None = None,
) -> ExportReport:
    """Write the stored artifacts of ``corpus`` as a BagIt bag holding an RO-Crate.

    ``destination`` must not exist. The bag is built next to it and renamed into
    place, so a failed export leaves nothing at ``destination``. ``license_url`` is
    required by RO-Crate 1.1: the rights of Gallica documents vary (see the
    ``rights`` of their IIIF manifest), so the SDK does not guess it; give the one
    that applies to the corpus. An incomplete corpus is exported too: the bag says what
    failed or is missing, and so does the report. ``author`` (a person) and ``publisher``
    (an organization) name who made the corpus; they are recorded only when given.
    """
    if not title.strip() or not description.strip() or not license_url.strip():
        raise ValueError("title, description and license_url must not be empty")
    root = _corpus_root(corpus)
    target = Path(destination)
    if target.exists():
        raise ExportError(f"{target} already exists")
    partial = _partial(target)
    today = datetime.now(UTC).date().isoformat()
    with _reading(root):
        journal = _read_journal(root / JOURNAL_NAME)
        if not journal.stored:
            raise ExportError(f"{root} has no stored artifact to export")
        status = corpus_status(root)
        try:
            data = partial / "data"
            data.mkdir(parents=True)
            entries: list[tuple[str, dict[str, str]]] = []
            for _, record in sorted(journal.stored.items()):
                for path, size, sha256 in _files(record):
                    relative = _safe_relative(path)
                    sums = _copy_checked(root / relative, data / relative, path, size, sha256)
                    entries.append((f"data/{relative.as_posix()}", sums))
            info = _document_info(root, journal.stored.values())
            runs = list(_read_lines(root / RUNS_NAME))
            crate = _ro_crate(
                journal,
                runs,
                title=title,
                description=description,
                license_url=license_url,
                author=author,
                publisher=publisher,
                today=today,
                info=info,
                completeness=_completeness(status),
            )
            written = {
                JOURNAL_NAME: _json_lines(journal.lines()),
                CSV_NAME: _csv(journal, info),
                "ro-crate-metadata.json": crate,
            }
            if runs:
                written[RUNS_NAME] = _json_lines(runs)
            for name, content in written.items():
                entries.append((f"data/{name}", _write_payload(data / name, content)))
            entries.sort()
            report = _report(target, journal, status, info)
            oxum_bytes = report.payload_bytes + sum(len(content) for content in written.values())
            tags: list[tuple[str, dict[str, str]]] = []
            tag_files = {
                "bagit.txt": (
                    f"BagIt-Version: {BAGIT_VERSION}\nTag-File-Character-Encoding: UTF-8\n"
                ),
                "bag-info.txt": (
                    f"Bagging-Date: {today}\n"
                    f"Bag-Software-Agent: gallica-sdk/{__version__} <{_PROJECT_URL}>\n"
                    f"External-Description: {' '.join(title.split())}\n"
                    f"Internal-Sender-Description: {_completeness(status)}\n"
                    f"Payload-Oxum: {oxum_bytes}.{len(entries)}\n"
                ),
            }
            for name, text in tag_files.items():
                tags.append((name, _write_payload(partial / name, text.encode("utf-8"))))
            for algorithm in _ALGORITHMS:
                name = f"manifest-{algorithm}.txt"
                tags.append((name, _write_payload(partial / name, _manifest(entries, algorithm))))
            for algorithm in _ALGORITHMS:
                (partial / f"tagmanifest-{algorithm}.txt").write_bytes(
                    _manifest(sorted(tags), algorithm)
                )
            partial.rename(target)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
    return report


def export_csv(corpus: str | Path, destination: str | Path) -> ExportReport:
    """Write the artifacts of ``corpus`` as one CSV table (columns :data:`CSV_COLUMNS`):
    stored, failed or known not to exist, with the title, rights and source of each
    document.

    No file is copied: the table describes the corpus in place. Each file is checked
    against the journal (size and SHA-256) first; ``destination`` is written
    atomically and must not exist.
    """
    root = _corpus_root(corpus)
    target = Path(destination)
    if target.exists():
        raise ExportError(f"{target} already exists")
    with _reading(root):
        journal = _read_journal(root / JOURNAL_NAME)
        if not journal.stored:
            raise ExportError(f"{root} has no stored artifact to export")
        for record in journal.stored.values():
            for name, size, sha256 in _files(record):
                try:
                    content = (root / _safe_relative(name)).read_bytes()
                except OSError as exc:
                    raise ExportError(f"{name} is missing") from exc
                if len(content) != size or hashlib.sha256(content).hexdigest() != sha256:
                    raise ExportError(f"{name} does not match its journal record")
        info = _document_info(root, journal.stored.values())
        table = _csv(journal, info)
        report = _report(target, journal, corpus_status(root), info)
        partial = _partial(target)
        try:
            partial.write_bytes(table)
            partial.rename(target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    return report
