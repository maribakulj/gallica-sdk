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
import json
import os
import shutil
from collections.abc import Iterable, Iterator, Mapping
from collections.abc import Set as AbstractSet
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import groupby
from operator import itemgetter
from pathlib import Path, PurePosixPath
from typing import Any

from ._version import __version__
from .corpus import (
    JOURNAL_NAME,
    RUNS_NAME,
    CorpusArtifactRecord,
    CorpusStatusWalk,
    _directory_lock,
    _LastWord,
    _read_lines,
    corpus_status_iter,
)
from .formats.iiif import IIIFFormatError, Rights, read_rights
from .routes import ARK_NAAN, permalink

BAGIT_VERSION = "1.0"
CSV_NAME = "artifacts.csv"
CRATE_NAME = "ro-crate-metadata.json"
RO_CRATE_VERSION = "1.1"
_PROJECT_URL = "https://github.com/maribakulj/gallica-sdk"
_CHUNK = 1 << 20
_ALGORITHMS = ("sha256", "sha512")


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


class _Digesting:
    """A file being written, with its size and checksums."""

    def __init__(self, path: Path) -> None:
        self._stream = path.open("xb")
        self._digests = {name: hashlib.new(name) for name in _ALGORITHMS}
        self.size = 0

    def write(self, text: str) -> None:
        content = text.encode("utf-8")
        self.size += len(content)
        for digest in self._digests.values():
            digest.update(content)
        self._stream.write(content)

    def line(self, value: object) -> None:
        self.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")

    def finish(self) -> dict[str, str]:
        """Write to disk, close, and give the checksums."""
        self._stream.flush()
        os.fsync(self._stream.fileno())
        self._stream.close()
        return {name: digest.hexdigest() for name, digest in self._digests.items()}

    def close(self) -> None:
        self._stream.close()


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


def _document_info(root: Path, records: Iterable[CorpusArtifactRecord]) -> _DocumentInfo:
    """Title, rights and source of one document, from its stored notice and manifest when
    they are intact (same SHA-256 as recorded)."""
    notice: dict[str, object] = {}
    languages: dict[str, object] = {}
    rights: Rights | None = None
    for record in records:
        if record.kind not in ("metadata", "iiif-manifest"):
            continue
        try:
            content = (root / _safe_relative(record.path)).read_bytes()
            if hashlib.sha256(content).hexdigest() != record.sha256:
                continue
            payload = json.loads(content)
            if record.kind == "iiif-manifest":
                rights = read_rights(payload)
            elif isinstance(payload["fields"], dict):
                notice = payload["fields"]
                languages = dict(payload.get("languages") or {})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IIIFFormatError):
            continue

    def values(name: str) -> tuple[str, ...]:
        raw = notice.get(name) or []
        return tuple(str(value) for value in raw) if isinstance(raw, list) else ()

    def tagged(name: str) -> tuple[str, ...]:
        """The values followed by their language: ``domaine public [fre]``."""
        tags = languages.get(name)
        found = values(name)
        if not isinstance(tags, list) or len(tags) != len(found):
            return found
        return tuple(
            f"{value} [{tag}]" if tag else value for value, tag in zip(found, tags, strict=True)
        )

    return _DocumentInfo(
        title=next(iter(values("title")), None),
        dc_rights=tagged("rights"),
        dc_source=tagged("source"),
        rights=rights,
    )


def _cell(value: str, spreadsheet_safe: bool) -> str:
    """Free text of the table, as the notice gives it. ``spreadsheet_safe``: a leading
    ``=``, ``+``, ``-``, ``@``, tab or return would make it a formula in a spreadsheet, so
    it is preceded by an apostrophe (OWASP, CSV injection)."""
    if spreadsheet_safe and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


@dataclass(frozen=True, slots=True)
class _Document:
    """What the journal and the files say of one document."""

    ark: str
    stored: list[CorpusArtifactRecord]
    failures: list[dict[str, Any]]
    absences: list[dict[str, Any]]
    info: _DocumentInfo

    def lines(self) -> Iterator[dict[str, Any]]:
        """Its part of the journal of the bag."""
        for record in self.stored:
            yield {"event": "stored", "ark": record.ark, "artifact": asdict(record)}
        yield from self.failures
        yield from self.absences


def _documents(root: Path, journal: _LastWord) -> Iterator[_Document]:
    for ark in journal.arks():
        stored = journal.stored(ark)
        yield _Document(
            ark, stored, journal.failures(ark), journal.absences(ark), _document_info(root, stored)
        )


class _Table:
    """The CSV table, written document by document: stored, then failed, then absent."""

    def __init__(self, stream: _Digesting, *, spreadsheet_safe: bool = False) -> None:
        self._writer = csv.DictWriter(stream, CSV_COLUMNS, restval="", lineterminator="\n")
        self._spreadsheet_safe = spreadsheet_safe
        self._writer.writeheader()

    def add(self, document: _Document) -> None:
        info = document.info
        rights = info.rights
        common = {
            "ark": document.ark,
            "title": self._cell(info.title or ""),
            "rights_uri": self._cell((rights.uri if rights else None) or ""),
            "required_statement": self._cell(" | ".join(rights.statement) if rights else ""),
            "dc_rights": self._cell(" | ".join(info.dc_rights)),
            "dc_source": self._cell(" | ".join(info.dc_source)),
        }
        for row in self._rows(document):
            known = {name: value for name, value in row.items() if value is not None}
            self._writer.writerow({**known, **common})

    def _cell(self, value: str) -> str:
        return _cell(value, self._spreadsheet_safe)

    def _rows(self, document: _Document) -> Iterator[dict[str, object]]:
        for record in document.stored:
            row = {name: value for name, value in asdict(record).items() if name in CSV_COLUMNS}
            yield {**row, **_place(record.parameters)}
        for line in document.failures:
            failure = line["failure"]
            yield {
                "kind": failure.get("kind"),
                **_place(failure.get("parameters")),
                "outcome": "failed",
                "error": self._cell(f"{failure.get('error_type')}: {failure.get('message')}"),
                "path": failure.get("path"),
                "run_id": failure.get("run_id"),
            }
        for line in document.absences:
            absence = line["absence"]
            yield {
                "kind": absence.get("kind"),
                "outcome": "absent",
                "error": f"{absence.get('reason')}: {absence.get('evidence')}",
                "run_id": absence.get("run_id"),
            }


def _place(parameters: object) -> dict[str, object]:
    if not isinstance(parameters, dict):
        return {}
    return {name: parameters.get(name) for name in ("view", "width")}


def _references(ids: Iterable[str]) -> Iterator[dict[str, str]]:
    return ({"@id": identifier} for identifier in ids)


class _Graph:
    """``ro-crate-metadata.json``, written one entity at a time (JSON-LD gives their order
    no meaning): the properties that name every file are iterators, never lists."""

    def __init__(self, stream: _Digesting) -> None:
        # creditText is a schema.org term younger than the RO-Crate 1.1 context, dcRights
        # and dcSource are Dublin Core: added by their IRI ("Extending RO-Crate").
        context: list[object] = [
            f"https://w3id.org/ro/crate/{RO_CRATE_VERSION}/context",
            {
                "creditText": "http://schema.org/creditText",
                "dcRights": "http://purl.org/dc/elements/1.1/rights",
                "dcSource": "http://purl.org/dc/elements/1.1/source",
            },
        ]
        self._stream = stream
        self._separator = "\n"
        stream.write(f'{{"@context": {json.dumps(context)}, "@graph": [')

    def add(self, entity: Mapping[str, object]) -> None:
        write = self._stream.write
        write(f"{self._separator}{{")
        self._separator = ",\n"
        for number, (name, value) in enumerate(entity.items()):
            write(f"{', ' if number else ''}{json.dumps(name)}: ")
            if isinstance(value, Iterator):
                self._add_references(value)
            else:
                write(json.dumps(value, ensure_ascii=False))
        write("}")

    def _add_references(self, values: Iterator[object]) -> None:
        """A single reference alone, several as a list."""
        first = json.dumps(next(values, None), ensure_ascii=False)
        second = next(values, None)
        if second is None:
            self._stream.write(first)
            return
        self._stream.write(f"[{first}, {json.dumps(second, ensure_ascii=False)}")
        for value in values:
            self._stream.write(f", {json.dumps(value, ensure_ascii=False)}")
        self._stream.write("]")

    def finish(self) -> None:
        self._stream.write("\n]}\n")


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


def _document_entity(document: _Document) -> dict[str, object]:
    info, rights = document.info, document.info.rights
    entity: dict[str, object] = {
        "@id": permalink(document.ark),
        "@type": "CreativeWork",
        "name": info.title or document.ark,
        "identifier": f"ark:/{ARK_NAAN}/{document.ark}",
    }
    if rights is not None and rights.uri:
        entity["license"] = {"@id": rights.uri}
    if rights is not None and rights.statement:
        entity["creditText"] = " | ".join(rights.statement)
    # The notice's own words (often one statement per language), under its own terms:
    # "domaine public" there does not say what the manifest's rights URI says.
    if info.dc_rights:
        entity["dcRights"] = list(info.dc_rights)
    if info.dc_source:
        entity["dcSource"] = list(info.dc_source)
    return entity


def _run_entities(
    runs: list[dict[str, Any]], journal: _LastWord
) -> Iterator[dict[str, object]]:
    """One ``CreateAction`` per run, and one ``SoftwareApplication`` per SDK version."""
    finished = {line.get("run_id"): line for line in runs if line.get("event") == "finished"}
    versions: set[str] = set()
    for line in runs:
        run_id = str(line.get("run_id"))
        if line.get("event") != "started" or next(journal.stored_by(run_id), None) is None:
            continue  # a run that stored nothing still in the corpus: see runs.jsonl
        version = str(line.get("sdk_version"))
        versions.add(version)
        end = finished.get(run_id)
        status = "CompletedActionStatus" if end else "FailedActionStatus"
        arks = (ark for ark, _ in groupby(journal.stored_by(run_id), key=itemgetter(0)))
        yield {
            "@id": f"#run-{run_id}",
            "@type": "CreateAction",
            "name": "Retrieval through the BnF API gateway",
            "description": f"Plan, selection and pacing: run_id {run_id} in {RUNS_NAME}.",
            "instrument": {"@id": f"#gallica-sdk-{version}"},
            "object": _references(permalink(ark) for ark in arks),
            "result": _references(path for _, path in journal.stored_by(run_id)),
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


def _completeness(status: CorpusStatusWalk) -> str:
    """One sentence for whoever receives the bag."""
    if status.plan is None:
        return "Completeness unknown: the corpus has no plan."
    counts = ", ".join(f"{count} {state}" for state, count in status.counts.items() if count)
    word = "Complete" if status.complete else "Incomplete"
    return f"{word} against plan {status.plan_id}: {counts or 'nothing expected'}."


#: The tables of the crate: name, title, description, media type.
_TABLES = (
    (
        JOURNAL_NAME,
        "Journal of the artifacts",
        ("One JSON line per artifact stored, failed or known not to exist: request, source "
        "URL, retrieval time, size, SHA-256, identity (see docs/corpus.md)."),
        "application/x-ndjson",
    ),
    (
        CSV_NAME,
        "Table of the artifacts",
        ("The journal as a table, failures and absences included, with the title, rights and "
        "source of each document."),
        "text/csv",
    ),
    (
        RUNS_NAME,
        "Runs",
        ("One JSON line when a run starts (plan, search the documents come from, pacing, SDK "
        "version) and one when it ends."),
        "application/x-ndjson",
    ),
)


def _finish_graph(
    graph: _Graph,
    journal: _LastWord,
    runs: list[dict[str, Any]],
    *,
    title: str,
    description: str,
    license_url: str,
    author: str | None,
    publisher: str | None,
    today: str,
    completeness: str,
    licenses: AbstractSet[str],
) -> None:
    """Everything but the files and the documents, which are already written."""
    tables = [table for table in _TABLES if runs or table[0] != RUNS_NAME]

    def files() -> Iterator[str]:
        for name, *_ in tables:
            yield name
        for ark in journal.arks():
            for record in journal.stored(ark):
                for path, _, _ in _files(record):
                    yield path

    def documents() -> Iterator[str]:
        return (permalink(ark) for ark in journal.arks() if journal.stored(ark))

    root: dict[str, object] = {
        "@id": "./",
        "@type": "Dataset",
        "name": title,
        "description": description,
        "datePublished": today,
        "hasPart": _references(files()),
        "about": _references(documents()),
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
    graph.add(root)
    for name, label, about, media_type in tables:
        graph.add(
            {
                "@id": name,
                "@type": "File",
                "name": label,
                "description": about,
                "encodingFormat": media_type,
            }
        )
    for entity in _run_entities(runs, journal):
        graph.add(entity)
    for entity in contextual:
        graph.add(entity)
    for url in sorted(licenses | {license_url}):
        graph.add({"@id": url, "@type": "CreativeWork", "name": url})


@dataclass(slots=True)
class _Tally:
    """The counts of an export, document by document."""

    artifacts: int = 0
    payload_bytes: int = 0
    without_rights_statement: int = 0

    def add(self, document: _Document) -> None:
        self.artifacts += len(document.stored)
        self.payload_bytes += sum(size for r in document.stored for _, size, _ in _files(r))
        if document.stored and document.info.rights is None:
            self.without_rights_statement += 1

    def report(self, target: Path, status: CorpusStatusWalk) -> ExportReport:
        return ExportReport(
            path=str(target),
            artifacts=self.artifacts,
            payload_bytes=self.payload_bytes,
            complete=None if status.plan is None else status.complete,
            failed=status.counts["failed"],
            missing=status.counts["missing"],
            without_rights_statement=self.without_rights_statement,
        )


def _whole_status(root: Path) -> CorpusStatusWalk:
    """The status of the corpus, its counts complete."""
    walk = corpus_status_iter(root)
    for _ in walk:
        pass
    return walk


def _open_journal(root: Path) -> _LastWord:
    journal = _LastWord(root / JOURNAL_NAME)
    if not journal.has_stored():
        journal.close()
        raise ExportError(f"{root} has no stored artifact to export")
    return journal


def export_bag(
    corpus: str | Path,
    destination: str | Path,
    *,
    title: str,
    description: str,
    license_url: str,
    author: str | None = None,
    publisher: str | None = None,
    spreadsheet_safe: bool = False,
) -> ExportReport:
    """Write the stored artifacts of ``corpus`` as a BagIt bag holding an RO-Crate.

    ``destination`` must not exist. The bag is built next to it and renamed into
    place, so a failed export leaves nothing at ``destination``. ``license_url`` is
    required by RO-Crate 1.1: the rights of Gallica documents vary (see the
    ``rights`` of their IIIF manifest), so the SDK does not guess it; give the one
    that applies to the corpus. An incomplete corpus is exported too: the bag says what
    failed or is missing, and so does the report. ``author`` (a person) and ``publisher``
    (an organization) name who made the corpus; they are recorded only when given.
    ``spreadsheet_safe`` is that of :func:`export_csv`, for the table of the bag.
    """
    if not title.strip() or not description.strip() or not license_url.strip():
        raise ValueError("title, description and license_url must not be empty")
    root = _corpus_root(corpus)
    target = Path(destination)
    if target.exists():
        raise ExportError(f"{target} already exists")
    partial = _partial(target)
    today = datetime.now(UTC).date().isoformat()
    with _reading(root), closing(_open_journal(root)) as journal:
        status = _whole_status(root)
        runs = list(_read_lines(root / RUNS_NAME))
        open_files: list[_Digesting] = []

        def create(path: Path) -> _Digesting:
            open_files.append(_Digesting(path))
            return open_files[-1]

        try:
            data = partial / "data"
            data.mkdir(parents=True)
            tags: list[tuple[str, dict[str, str]]] = []
            # RFC 8493 § 2.1.3: "checksum filepath", one per line, filepath
            # percent-encoding only for CR, LF and %, which journal paths never contain.
            manifests = {name: create(partial / f"manifest-{name}.txt") for name in _ALGORITHMS}
            files = octets = 0

            def entry(path: str, size: int, sums: dict[str, str]) -> None:
                nonlocal files, octets
                files += 1
                octets += size
                for name, manifest in manifests.items():
                    manifest.write(f"{sums[name]}  data/{path}\n")

            written = {
                JOURNAL_NAME: create(data / JOURNAL_NAME),
                CSV_NAME: create(data / CSV_NAME),
                CRATE_NAME: create(data / CRATE_NAME),
            }
            table = _Table(written[CSV_NAME], spreadsheet_safe=spreadsheet_safe)
            graph = _Graph(written[CRATE_NAME])
            graph.add(
                {
                    "@id": CRATE_NAME,
                    "@type": "CreativeWork",
                    "conformsTo": {"@id": f"https://w3id.org/ro/crate/{RO_CRATE_VERSION}"},
                    "about": {"@id": "./"},
                }
            )
            tally = _Tally()
            licenses: set[str] = set()
            for document in _documents(root, journal):
                for record in document.stored:
                    for path, size, sha256 in _files(record):
                        relative = _safe_relative(path)
                        sums = _copy_checked(root / relative, data / relative, path, size, sha256)
                        entry(relative.as_posix(), size, sums)
                    for entity in _file_entity(record):
                        graph.add(entity)
                for line in document.lines():
                    written[JOURNAL_NAME].line(line)
                table.add(document)
                tally.add(document)
                if document.stored:
                    graph.add(_document_entity(document))
                if document.info.rights is not None and document.info.rights.uri:
                    licenses.add(document.info.rights.uri)
            _finish_graph(
                graph,
                journal,
                runs,
                title=title,
                description=description,
                license_url=license_url,
                author=author,
                publisher=publisher,
                today=today,
                completeness=_completeness(status),
                licenses=licenses,
            )
            graph.finish()
            if runs:
                written[RUNS_NAME] = create(data / RUNS_NAME)
                for line in runs:
                    written[RUNS_NAME].line(line)
            for name, stream in written.items():
                entry(name, stream.size, stream.finish())
            tag_files = {
                "bagit.txt": (
                    f"BagIt-Version: {BAGIT_VERSION}\nTag-File-Character-Encoding: UTF-8\n"
                ),
                "bag-info.txt": (
                    f"Bagging-Date: {today}\n"
                    f"Bag-Software-Agent: gallica-sdk/{__version__} <{_PROJECT_URL}>\n"
                    f"External-Description: {' '.join(title.split())}\n"
                    f"Internal-Sender-Description: {_completeness(status)}\n"
                    f"Payload-Oxum: {octets}.{files}\n"
                ),
            }
            for name, text in tag_files.items():
                tag = create(partial / name)
                tag.write(text)
                tags.append((name, tag.finish()))
            for name, manifest in manifests.items():
                tags.append((f"manifest-{name}.txt", manifest.finish()))
            for name in _ALGORITHMS:
                tag = create(partial / f"tagmanifest-{name}.txt")
                for path, sums in sorted(tags):
                    tag.write(f"{sums[name]}  {path}\n")
                tag.finish()
            partial.rename(target)
        except BaseException:
            for stream in open_files:  # Windows deletes no open file
                stream.close()
            shutil.rmtree(partial, ignore_errors=True)
            raise
    return tally.report(target, status)


def export_csv(
    corpus: str | Path, destination: str | Path, *, spreadsheet_safe: bool = False
) -> ExportReport:
    """Write the artifacts of ``corpus`` as one CSV table (columns :data:`CSV_COLUMNS`):
    stored, failed or known not to exist, with the title, rights and source of each
    document.

    No file is copied: the table describes the corpus in place. Each file is checked
    against the journal (size and SHA-256) first; ``destination`` is written
    atomically and must not exist.

    Titles, rights and sources are written as the notice gives them. With
    ``spreadsheet_safe``, one that starts with ``=``, ``+``, ``-`` or ``@`` is preceded by
    an apostrophe, so that a spreadsheet does not run it as a formula; the exact values
    stay in ``metadata.json``.
    """
    root = _corpus_root(corpus)
    target = Path(destination)
    if target.exists():
        raise ExportError(f"{target} already exists")
    with _reading(root), closing(_open_journal(root)) as journal:
        partial = _partial(target)
        tally = _Tally()
        table_file = _Digesting(partial)
        try:
            table = _Table(table_file, spreadsheet_safe=spreadsheet_safe)
            for document in _documents(root, journal):
                for record in document.stored:
                    for name, size, sha256 in _files(record):
                        _check(root / _safe_relative(name), name, size, sha256)
                table.add(document)
                tally.add(document)
            table_file.finish()
            report = tally.report(target, _whole_status(root))
            partial.rename(target)
        except BaseException:
            table_file.close()
            partial.unlink(missing_ok=True)
            raise
    return report


def _check(file: Path, name: str, size: int, sha256: str) -> None:
    try:
        with file.open("rb") as stream:
            found = hashlib.file_digest(stream, "sha256").hexdigest()
            length = stream.tell()
    except OSError as exc:
        raise ExportError(f"{name} is missing") from exc
    if length != size or found != sha256:
        raise ExportError(f"{name} does not match its journal record")
