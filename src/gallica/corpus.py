"""Resumable download of Gallica documents into a local directory.

Layout of a corpus directory::

    runs.jsonl                 one line when a run starts (its plan) and one when it ends
    artifacts.jsonl            journal: one line per stored or failed artifact
    manifest.jsonl             one summary line per document and run
    documents/<ark>/oai_record.xml          the notice as received
    documents/<ark>/metadata.json           what the SDK reads in it
    documents/<ark>/iiif_manifest.json      (on request: rights and required statement)
    documents/<ark>/pagination.xml          (when text, ALTO or images are requested)
    documents/<ark>/pages/<view>/text.txt, text.received.txt
    documents/<ark>/pages/<view>/alto.xml, alto.received.xml
    documents/<ark>/pages/<view>/image-<width>.jpg

When the SDK changes what it received (line breaks of the plain text, a wrong
encoding declaration), the response is kept beside the result, byte for byte, with
its own SHA-256; otherwise the single file is the response itself.

Every file is written atomically (temporary file, ``fsync``, rename) and recorded
in the journal before the next request starts, so an interrupted run loses at most
the artifact in flight. Resume reuses a file only when its journal record matches
the request and the size and SHA-256 of its files.

Each run has a ``run_id`` (UUIDv7: ordered by time) carried by every line it
writes, and executes a *plan* (documents, artifacts, views, image width, gateway,
strict mode) identified by ``plan_id``, the SHA-256 of the plan in canonical JSON: two runs with
the same ``plan_id`` asked for the same thing. :meth:`Corpus.status` reads the
directory without network and says, document by document, what the last plan
expected and what is stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args

from ._checks import check_int
from ._version import __version__
from .ark import normalize_ark
from .exceptions import (
    GallicaError,
    GallicaHTTPError,
    GallicaRateLimitError,
    GallicaServerError,
)
from .formats.alto import AltoFormatError, AltoPage, read_alto
from .formats.image import ImageFormatError, read_image_header
from .identity import (
    IdentityEvidence,
    IdentityStatus,
    alto_identity,
    pagination_identity,
)
from .models import DocumentMetadata, SearchRecord, SearchResults
from .parsing import parse_oai_record, parse_pagination, read_iiif_manifest, read_oai_record
from .periodical import Issue
from .received import Fetched
from .search import SearchWalk

if TYPE_CHECKING:
    from .client import Gallica
    from .document import Document

CorpusStatus = Literal["success", "error", "skipped"]
#: What the dates of a document's artifacts prove (roadmap F5). The notice's datestamp
#: says nothing of the OCR or the images: no status claims that they did not change.
TemporalStatus = Literal["one-run", "same-notice", "notice-changed", "unknown"]
Revalidation = Literal["never", "if-changed"]
ArtifactKind = Literal["metadata", "iiif-manifest", "pagination", "text", "alto", "image"]
#: ``empty``: the service answered, with nothing in it (a view without OCR text).
ArtifactOutcome = Literal["stored", "empty"]

JOURNAL_NAME = "artifacts.jsonl"
MANIFEST_NAME = "manifest.jsonl"
RUNS_NAME = "runs.jsonl"
LOCK_NAME = ".corpus.lock"
#: SQLite index of the journal: a cache rebuilt from ``artifacts.jsonl`` when missing,
#: damaged or out of step; never exported, safe to delete.
INDEX_NAME = ".artifacts-index.sqlite"
# 3: the lines of the journal as they are.
_INDEX_SCHEMA = 3
_INDEX_HEAD = 4096
_INDEX_BATCH = 10_000
# 4: the response as received is stored beside what is derived from it.
_ARTIFACT_CONTRACT_VERSION = 4
# 5: absences, outcome, received files, OCR date and software.
_MANIFEST_VERSION = 5
# 2: strict mode and IIIF manifest.
_PLAN_VERSION = 2
_O_BINARY = getattr(os, "O_BINARY", 0)
_MEDIA_TYPES: dict[str, str] = {
    "metadata": "application/json",
    "iiif-manifest": "application/json",
    "pagination": "application/xml",
    "text": "text/plain; charset=utf-8",
    "alto": "application/xml",
    "image": "image/jpeg",
}


class CorpusLockedError(RuntimeError):
    """Another process is already writing to the corpus directory."""


@dataclass(frozen=True, slots=True)
class CorpusArtifactRecord:
    """Provenance of one stored artifact."""

    kind: ArtifactKind
    path: str
    fingerprint: str
    sha256: str
    size: int
    parameters: dict[str, object]
    sdk_version: str
    ark: str
    source_url: str
    media_type: str
    retrieved_at: str
    #: Run that stored the artifact (``None`` in journals written before 0.9).
    run_id: str | None = None
    #: OAI ``datestamp`` of the document as read in that run (``None`` when the run
    #: did not read the notice): what the artifact is a copy of.
    version: str | None = None
    #: ``stored``, or ``empty`` when the service answered with nothing in it.
    outcome: ArtifactOutcome = "stored"
    #: File holding the response as received: :attr:`path` itself when the SDK changed
    #: nothing, otherwise a file beside it.
    received_path: str | None = None
    received_sha256: str | None = None
    received_size: int | None = None
    #: What turned the response into :attr:`path` (``None``: nothing).
    transformation: str | None = None
    #: Identity status of the response, and what it names (see :mod:`gallica.identity`).
    identity: str | None = None
    identity_scopes: tuple[str, ...] = ()
    #: Encoding used to decode a text, and whether the response declared it.
    encoding: str | None = None
    encoding_declared: bool | None = None
    #: What an ALTO file says of its OCR: processing date and software, as written.
    ocr_date: str | None = None
    ocr_software: str | None = None
    #: ``etag``, ``last-modified`` and ``content-type`` of the response.
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CorpusArtifactFailure:
    """Why one requested artifact could not be stored."""

    kind: ArtifactKind
    path: str
    fingerprint: str
    parameters: dict[str, object]
    error_type: str
    message: str
    retryable: bool
    status_code: int | None
    sdk_version: str
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class CorpusAbsence:
    """Artifacts that do not exist at the BnF, as opposed to a failure to get them.

    Every service asked must agree: the pagination says that the document has no OCR, the
    notice gives it no OCR quality, and several views spread over the document have
    neither ALTO (HTTP 500) nor text. The pagination alone is not enough: it says so of
    some documents whose OCR is served (observed, December 2026). A refused access
    (HTTP 401 or 403) proves nothing: it is recorded as a failure, never as an absence.
    """

    ark: str
    kind: ArtifactKind
    #: ``no-ocr``: no OCR found, so neither text nor ALTO.
    reason: Literal["no-ocr"]
    #: What says so, e.g. ``"Pagination hasContent=false; notice nqamoyen=0; views 1, 5,
    #: 9: ALTO HTTP 500, no text"``.
    evidence: str
    #: Number of requested views concerned.
    views: int
    run_id: str | None = None
    #: When the gateway was asked (UTC, ISO 8601).
    checked_at: str | None = None
    #: Views whose ALTO and text were asked for.
    probed_views: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class CorpusItemResult:
    """Outcome of one document in one :meth:`Corpus.fetch` run."""

    ark: str
    status: CorpusStatus
    metadata_path: str | None = None
    text_paths: tuple[str, ...] = ()
    alto_paths: tuple[str, ...] = ()
    image_paths: tuple[str, ...] = ()
    artifacts: tuple[CorpusArtifactRecord, ...] = ()
    failure_details: tuple[CorpusArtifactFailure, ...] = ()
    error: str | None = None
    #: ``one-run`` when the artifacts come from one run; ``same-notice`` from several runs
    #: that read the same ``datestamp`` of the notice; ``notice-changed`` when they read
    #: different ones; ``unknown`` when one of them did not read it.
    temporal: TemporalStatus | None = None
    iiif_manifest_path: str | None = None
    #: What the document does not have (no OCR); not failures.
    absences: tuple[CorpusAbsence, ...] = ()

    @property
    def retryable(self) -> bool:
        """Whether at least one failed artifact may succeed on a later run."""
        return any(failure.retryable for failure in self.failure_details)


@dataclass(frozen=True, slots=True)
class CorpusReport:
    """Outcome of one :meth:`Corpus.fetch` run."""

    items: tuple[CorpusItemResult, ...]
    manifest_path: str
    journal_path: str
    run_id: str | None = None
    plan_id: str | None = None

    def __iter__(self) -> Iterator[CorpusItemResult]:
        return iter(self.items)

    @property
    def successes(self) -> tuple[CorpusItemResult, ...]:
        return tuple(item for item in self.items if item.status == "success")

    @property
    def failures(self) -> tuple[CorpusItemResult, ...]:
        return tuple(item for item in self.items if item.status == "error")

    @property
    def skipped(self) -> tuple[CorpusItemResult, ...]:
        """Documents whose requested artifacts were all reused from a previous run."""
        return tuple(item for item in self.items if item.status == "skipped")

    @property
    def retryable(self) -> tuple[CorpusItemResult, ...]:
        """Failed documents with at least one retryable artifact failure."""
        return tuple(item for item in self.failures if item.retryable)


@dataclass(frozen=True, slots=True)
class _ArtifactRequest:
    ark: str
    kind: ArtifactKind
    path: Path
    relative_path: str
    fingerprint: str
    parameters: dict[str, object]


def uuid7() -> str:
    """A UUID version 7 (RFC 9562): 48 bits of Unix milliseconds, then random bits."""
    milliseconds = time.time_ns() // 1_000_000
    value = (milliseconds & (2**48 - 1)) << 80 | secrets.randbits(80)
    value = value & ~(0xF << 76) | 0x7 << 76  # version
    value = value & ~(0x3 << 62) | 0x2 << 62  # variant
    return str(uuid.UUID(int=value))


def plan_id(plan: dict[str, Any]) -> str:
    """SHA-256 of a plan in canonical JSON (sorted keys, no spaces)."""
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _relative_path(ark: str, kind: str, view: int | None = None, width: int | None = None) -> str:
    """Path of an artifact in the corpus directory (POSIX, relative)."""
    if kind == "metadata":
        return f"documents/{ark}/metadata.json"
    if kind == "iiif-manifest":
        return f"documents/{ark}/iiif_manifest.json"
    if kind == "pagination":
        return f"documents/{ark}/pagination.xml"
    if kind == "text":
        return f"documents/{ark}/pages/{view}/text.txt"
    if kind == "alto":
        return f"documents/{ark}/pages/{view}/alto.xml"
    return f"documents/{ark}/pages/{view}/image-{width}.jpg"


#: Where the response goes when it is not the artifact itself.
_RECEIVED_NAMES = {
    "metadata": "oai_record.xml",
    "text": "text.received.txt",
    "alto": "alto.received.xml",
}


def _identity_of(kind: str, received: bytes, ark: str, view: int | None) -> IdentityEvidence | None:
    """Read a stored response again with the current validators; raise when refused."""
    if kind == "metadata":
        return read_oai_record(received, ark=ark)[1]
    elif kind == "pagination":
        return pagination_identity(_last_pagination(received).digital_id, ark)
    elif kind == "iiif-manifest":
        return read_iiif_manifest(received, ark=ark)[1]
    elif kind == "alto":
        page = read_alto(received)
        return alto_identity(page.alto_id, page.file_name, page.page_id, ark, view or 0)
    elif kind == "image":
        header = read_image_header(received)
        if header.format != "jpeg" or not header.complete:
            raise ValueError(f"not a complete JPEG ({header.format})")
    else:
        received.decode("utf-8")
    return None


#: The pagination just validated is read again at once for the number of views.
_last_pagination = lru_cache(maxsize=1)(parse_pagination)


def revalidate_content(kind: str, content: bytes, ark: str, view: int | None = None) -> str | None:
    """Check stored bytes again with the current validators; ``None`` when they pass,
    else the reason (roadmap F4). No request is made.

    ``content`` is the artifact (``text.txt``, ``alto.xml``…), except for ``metadata``:
    the OAI record as received.
    """
    try:
        evidence = _identity_of(kind, content, ark, view)
    except (GallicaError, AltoFormatError, ImageFormatError, ValueError) as exc:
        return f"{type(exc).__name__}: {exc}"
    if evidence is not None and evidence.status is IdentityStatus.CONTRADICTED:
        return f"it names another document or view ({', '.join(evidence.signals)})"
    return None


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)  # Python 3.11+ reads "Z"
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _read_intact(root: Path, record: CorpusArtifactRecord) -> tuple[bytes, bytes] | None:
    """The artifact and its response as received, when both match the journal."""

    def read(path: str, sha256: str, size: int | None) -> bytes | None:
        try:
            # Not Path.read_bytes: a resume reads two million files.
            with open(f"{root}/{path}", "rb", buffering=0) as stream:
                content = stream.read()
        except OSError:
            return None
        same = len(content) == size and hashlib.sha256(content).hexdigest() == sha256
        return content if same else None

    content = read(record.path, record.sha256, record.size)
    if content is None or record.received_path is None or record.received_sha256 is None:
        return None
    if record.received_path == record.path:
        return content, content
    received = read(record.received_path, record.received_sha256, record.received_size)
    return None if received is None else (content, received)


def _stored_datestamp(root: Path, record: CorpusArtifactRecord | None, ark: str) -> str | None:
    """The datestamp of the notice stored by an earlier run, if it is still intact."""
    stored = None if record is None else _read_intact(root, record)
    if stored is None:
        return None
    try:
        return parse_oai_record(stored[1], ark=ark).datestamp
    except GallicaError:
        return None


def temporal_status(records: Iterable[tuple[str | None, str | None]]) -> TemporalStatus:
    """What the ``(run_id, version)`` of the artifacts of one document prove."""
    records = list(records)
    if len({run_id for run_id, _ in records}) <= 1:
        return "one-run"
    versions = {version for _, version in records}
    if None in versions:
        return "unknown"
    return "same-notice" if len(versions) == 1 else "notice-changed"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@contextmanager
def _directory_lock(root: Path) -> Iterator[None]:
    """Hold an exclusive, non-blocking lock on ``root`` for the duration of a run."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK_NAME).open("a+b") as stream:
        if sys.platform == "win32":
            import msvcrt

            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise CorpusLockedError(f"{root} is being written by another process") from exc
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CorpusLockedError(f"{root} is being written by another process") from exc
            except OSError as exc:
                raise OSError(exc.errno, f"{root}: this file system has no file locks") from exc
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _fsync_directory(path: Path) -> None:
    """Persist directory entries where the platform and file system allow it."""
    if sys.platform == "win32":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass  # some network and container file systems refuse directory fsync
    finally:
        os.close(descriptor)


def _write_atomic(path: Path, content: bytes) -> None:
    """Replace ``path`` with ``content`` so that readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        # 0o666 lets the process umask decide the final permissions.
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o666)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    _fsync_directory(path.parent)


def _flat(value: CorpusArtifactRecord | CorpusArtifactFailure | CorpusAbsence) -> dict[str, object]:
    """``dataclasses.asdict`` without its deep copies, for objects written at once."""
    return {item.name: getattr(value, item.name) for item in fields(value)}


def _manifest_line(root: Path, item: CorpusItemResult) -> dict[str, object]:
    """One document of ``manifest.jsonl``, its paths relative to the corpus directory."""
    # What ``root / name`` puts before the name: nothing for ``.``. Not Path.relative_to:
    # a million paths.
    prefix = len(str(root / "x")) - 1

    def relative(path: str) -> str:
        return path[prefix:].replace(os.sep, "/")

    payload: dict[str, object] = {entry.name: getattr(item, entry.name) for entry in fields(item)}
    for name in ("metadata_path", "iiif_manifest_path"):
        path = getattr(item, name)
        payload[name] = None if path is None else relative(path)
    for name in ("text_paths", "alto_paths", "image_paths"):
        payload[name] = [relative(path) for path in getattr(item, name)]
    for name in ("artifacts", "failure_details", "absences"):
        payload[name] = [_flat(value) for value in getattr(item, name)]
    return payload


def _append_line(path: Path, payload: dict[str, object], *, sync: bool = True) -> None:
    """Append one JSON line and flush it to disk (``sync``: not just to the system); a
    torn last line is isolated."""
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                line = b"\n" + line
        stream.write(line)
        stream.flush()
        if sync:
            os.fsync(stream.fileno())


def _json_object(raw_line: bytes) -> dict[str, Any] | None:
    """One line of a journal, or ``None`` when it is torn or not an object."""
    try:
        payload = json.loads(raw_line)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _stored_record(raw_line: bytes | str) -> CorpusArtifactRecord | None:
    """The record of one ``stored`` journal line; ``None`` for anything else."""
    try:
        payload = json.loads(raw_line)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("event") != "stored":
        return None
    raw = payload.get("artifact")
    return _artifact_record(raw) if isinstance(raw, dict) else None


def _absence_key(ark: object, kind: object) -> str:
    """Key of an absence in the index; no artifact path looks like it."""
    return f"absent:{ark}/{kind}"


def _stored_absence(raw_line: bytes | str) -> dict[str, Any] | None:
    """The absence of one ``absent`` journal line; ``None`` for anything else."""
    try:
        payload = json.loads(raw_line)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("event") != "absent":
        return None
    raw = payload.get("absence")
    # Without ``probed_views``, the absence was concluded from too little: ask again.
    needed = ("checked_at", "evidence", "probed_views")
    return raw if isinstance(raw, dict) and all(raw.get(name) for name in needed) else None


def _artifact_record(raw: dict[str, Any]) -> CorpusArtifactRecord | None:
    try:
        parameters = raw["parameters"]
        if not isinstance(parameters, dict):
            return None
        return CorpusArtifactRecord(
            kind=raw["kind"],
            path=str(raw["path"]),
            fingerprint=str(raw["fingerprint"]),
            sha256=str(raw["sha256"]),
            size=int(raw["size"]),
            parameters=dict(parameters),
            sdk_version=str(raw["sdk_version"]),
            ark=str(raw["ark"]),
            source_url=str(raw["source_url"]),
            media_type=str(raw["media_type"]),
            retrieved_at=str(raw["retrieved_at"]),
            run_id=str(raw["run_id"]) if raw.get("run_id") is not None else None,
            version=str(raw["version"]) if raw.get("version") is not None else None,
            outcome="empty" if raw.get("outcome") == "empty" else "stored",
            received_path=raw.get("received_path"),
            received_sha256=raw.get("received_sha256"),
            received_size=raw.get("received_size"),
            transformation=raw.get("transformation"),
            identity=raw.get("identity"),
            identity_scopes=tuple(raw.get("identity_scopes") or ()),
            encoding=raw.get("encoding"),
            encoding_declared=raw.get("encoding_declared"),
            ocr_date=raw.get("ocr_date"),
            ocr_software=raw.get("ocr_software"),
            headers=dict(raw.get("headers") or {}),
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _load_journal(path: Path) -> dict[str, CorpusArtifactRecord]:
    """Return the latest stored record per relative path; unreadable lines are ignored."""
    known: dict[str, CorpusArtifactRecord] = {}
    if not path.is_file():
        return known
    with path.open("rb") as stream:
        for raw_line in stream:
            record = _stored_record(raw_line)
            if record is not None:
                known[record.path] = record
    return known


class _JournalIndex:
    """Latest stored record per path, kept in SQLite so memory does not grow with
    the corpus. The journal stays the only source of truth: the index records how
    many bytes of it it has read, and catches up, or starts again when the journal
    is not the one it read (its first bytes differ, or it is shorter)."""

    def __init__(self, root: Path) -> None:
        self._journal = root / JOURNAL_NAME
        self._path = root / INDEX_NAME
        try:
            self._db = self._connect()
        except sqlite3.DatabaseError:
            self._path.unlink(missing_ok=True)
            self._db = self._connect()
        self.catch_up()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, isolation_level=None)
        try:
            # A cache: losing its last writes costs a re-read of the journal, never data.
            db.execute("PRAGMA synchronous=OFF")
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value)")
            row = db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            if row is None or row[0] != _INDEX_SCHEMA:
                self._reset(db)
        except BaseException:
            db.close()
            raise
        return db

    @staticmethod
    def _reset(db: sqlite3.Connection) -> None:
        db.execute("BEGIN")
        db.execute("DROP TABLE IF EXISTS records")
        db.execute("CREATE TABLE records (path TEXT PRIMARY KEY, line TEXT)")
        db.execute("DELETE FROM meta")
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [("schema", _INDEX_SCHEMA), ("offset", 0), ("head", "")],
        )
        db.execute("COMMIT")

    def _meta(self, key: str) -> object:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def catch_up(self) -> None:
        """Index the journal lines written since the last call."""
        try:
            stream = self._journal.open("rb")
        except FileNotFoundError:
            if self._meta("offset") != 0:
                self._reset(self._db)
            return
        with stream:
            offset = self._meta("offset")
            head = stream.read(_INDEX_HEAD)
            known_head = self._meta("head")
            if (
                not isinstance(offset, int)
                or not isinstance(known_head, str)
                or offset > os.fstat(stream.fileno()).st_size
                or hashlib.sha256(head[: min(offset, _INDEX_HEAD)]).hexdigest()
                != (known_head or hashlib.sha256(b"").hexdigest())
            ):
                self._reset(self._db)
                offset = 0
            stream.seek(offset)
            # Absences read or lifted by these lines; the others are looked up one by one
            # (none after a reset), not all read again at each catch-up.
            changed: dict[str, bool] = {}
            indexed = offset > 0

            def is_absent(key: str) -> bool:
                if key in changed:
                    return changed[key]
                if not indexed:
                    return False
                query = "SELECT 1 FROM records WHERE path = ? AND line IS NOT NULL"
                return self._db.execute(query, (key,)).fetchone() is not None

            self._db.execute("BEGIN")
            try:
                rows: list[tuple[str, str | None]] = []
                for raw_line in stream:
                    if not raw_line.endswith(b"\n"):
                        break  # a line still being written, or torn: read again next time
                    offset += len(raw_line)
                    record = _stored_record(raw_line)
                    if record is not None:
                        rows.append((record.path, raw_line.decode("utf-8")))
                        key = _absence_key(record.ark, record.kind)
                        if is_absent(key):  # it exists after all
                            changed[key] = False
                            rows.append((key, None))
                    elif b'"absent"' in raw_line and (absence := _stored_absence(raw_line)):
                        key = _absence_key(absence.get("ark"), absence.get("kind"))
                        changed[key] = True
                        rows.append((key, raw_line.decode("utf-8")))
                    if len(rows) >= _INDEX_BATCH:
                        self._db.executemany("INSERT OR REPLACE INTO records VALUES (?, ?)", rows)
                        rows.clear()
                self._db.executemany("INSERT OR REPLACE INTO records VALUES (?, ?)", rows)
                digest = hashlib.sha256(head[: min(offset, _INDEX_HEAD)]).hexdigest()
                self._db.executemany(
                    "UPDATE meta SET value = ? WHERE key = ?",
                    [(offset, "offset"), (digest, "head")],
                )
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def get(self, path: str) -> CorpusArtifactRecord | None:
        row = self._db.execute("SELECT line FROM records WHERE path = ?", (path,)).fetchone()
        if row is None:
            return None
        return _stored_record(row[0])

    def absence(self, ark: str, kind: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT line FROM records WHERE path = ?", (_absence_key(ark, kind),)
        ).fetchone()
        if row is None or row[0] is None:
            return None
        return _stored_absence(row[0])

    def close(self) -> None:
        self._db.close()


class _LastWord:
    """The last line of the journal about each artifact, without keeping the journal in
    memory: a temporary SQLite table holds the place of each line, read again on demand.

    Unlike :class:`_JournalIndex`, it writes nothing in the corpus, which may be a
    read-only archive, and keeps the failures.
    """

    def __init__(self, journal: Path) -> None:
        self._stream = journal.open("rb")
        # An empty name: a private file that SQLite deletes with the connection.
        self._db = sqlite3.connect("", isolation_level=None)
        try:
            self._read()
        except BaseException:
            self.close()
            raise

    def _read(self) -> None:
        db = self._db
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        place = "at INTEGER NOT NULL, size INTEGER NOT NULL"
        for table, columns, key in (
            ("stored", f"ark TEXT, path TEXT, run TEXT, {place}", "ark, path"),
            ("failed", f"ark TEXT, path TEXT, {place}", "ark, path"),
            ("absent", f"ark TEXT, kind TEXT, {place}", "ark, kind"),
        ):
            db.execute(f"CREATE TABLE {table} ({columns}, PRIMARY KEY ({key})) WITHOUT ROWID")
        failed = absent = False  # most journals have neither: nothing to delete
        at = 0
        db.execute("BEGIN")
        for raw_line in self._stream:
            size = len(raw_line)
            if (record := _stored_record(raw_line)) is not None:
                name = (record.ark, record.path)
                db.execute(
                    "INSERT OR REPLACE INTO stored VALUES (?, ?, ?, ?, ?)",
                    (*name, record.run_id, at, size),
                )
                if failed:
                    db.execute("DELETE FROM failed WHERE ark = ? AND path = ?", name)
                if absent:
                    db.execute(
                        "DELETE FROM absent WHERE ark = ? AND kind = ?", (record.ark, record.kind)
                    )
            elif line := _json_object(raw_line):
                ark, event = str(line.get("ark")), line.get("event")
                failure, absence = line.get("failure"), line.get("absence")
                if event == "failed" and isinstance(failure, dict):
                    failed = True
                    row = (ark, str(failure.get("path")), at, size)
                    db.execute("INSERT OR REPLACE INTO failed VALUES (?, ?, ?, ?)", row)
                elif event == "absent" and isinstance(absence, dict):
                    absent = True
                    row = (ark, str(absence.get("kind")), at, size)
                    db.execute("INSERT OR REPLACE INTO absent VALUES (?, ?, ?, ?)", row)
                elif event == "rejected":
                    # Refused by the checks of a later version: not stored any more.
                    db.execute(
                        "DELETE FROM stored WHERE ark = ? AND path = ?", (ark, str(line.get("path")))
                    )
            at += size
        db.execute("COMMIT")

    def _lines(self, query: str, *values: str) -> list[bytes]:
        lines = []
        for at, size in self._db.execute(query, values).fetchall():
            self._stream.seek(at)
            lines.append(self._stream.read(size))
        return lines

    def arks(self) -> Iterator[str]:
        """Every document the journal speaks of, in order."""
        query = "SELECT ark FROM stored UNION SELECT ark FROM failed UNION SELECT ark FROM absent"
        return (str(ark) for (ark,) in self._db.execute(f"{query} ORDER BY ark"))

    def stored(self, ark: str) -> list[CorpusArtifactRecord]:
        lines = self._lines("SELECT at, size FROM stored WHERE ark = ? ORDER BY path", ark)
        return [record for line in lines if (record := _stored_record(line)) is not None]

    def failures(self, ark: str) -> list[dict[str, Any]]:
        """The failures later than the stored copy, if any: the lines of the journal."""
        lines = self._lines("SELECT at, size FROM failed WHERE ark = ? ORDER BY path", ark)
        return [line for raw in lines if (line := _json_object(raw))]

    def absences(self, ark: str) -> list[dict[str, Any]]:
        lines = self._lines("SELECT at, size FROM absent WHERE ark = ? ORDER BY kind", ark)
        return [line for raw in lines if (line := _json_object(raw))]

    def has_stored(self) -> bool:
        return self._db.execute("SELECT 1 FROM stored LIMIT 1").fetchone() is not None

    def stored_by(self, run_id: str) -> Iterator[tuple[str, str]]:
        """ARK and path of what a run stored and is still there."""
        self._db.execute("CREATE INDEX IF NOT EXISTS stored_by ON stored (run, ark, path)")
        query = "SELECT ark, path FROM stored WHERE run = ? ORDER BY ark, path"
        return iter(self._db.execute(query, (run_id,)))

    def close(self) -> None:
        self._db.close()
        self._stream.close()


ArtifactState = Literal["stored", "empty", "absent", "failed", "damaged", "missing"]
#: States that need no further request.
_SETTLED = ("stored", "empty", "absent")


@dataclass(frozen=True, slots=True)
class CorpusArtifactState:
    """What the directory holds for one artifact the last plan expects."""

    kind: ArtifactKind
    path: str
    #: ``stored`` (files present, sizes as recorded), ``empty`` (the same, with nothing in
    #: it: a view without OCR text), ``absent`` (the document has no OCR, as a run
    #: found: see :class:`CorpusAbsence`), ``failed`` (last attempt failed),
    #: ``damaged`` (recorded, but the file is absent or altered) or ``missing``
    #: (never attempted, or attempted by an interrupted run).
    state: ArtifactState
    #: Error type of the last failure (``state == "failed"``).
    error_type: str | None = None
    retryable: bool | None = None
    #: Run that wrote the last line about this artifact.
    run_id: str | None = None
    #: OAI ``datestamp`` read by that run, for a stored artifact.
    version: str | None = None

    @property
    def settled(self) -> bool:
        """Stored, empty or known not to exist: nothing more to ask for."""
        return self.state in _SETTLED


@dataclass(frozen=True, slots=True)
class CorpusDocumentStatus:
    ark: str
    artifacts: tuple[CorpusArtifactState, ...]
    #: See :attr:`CorpusItemResult.temporal`.
    temporal: TemporalStatus = "one-run"

    def count(self, state: ArtifactState) -> int:
        return sum(artifact.state == state for artifact in self.artifacts)

    @property
    def complete(self) -> bool:
        """Every expected artifact is stored, empty or known not to exist."""
        return all(artifact.settled for artifact in self.artifacts)


@dataclass(frozen=True, slots=True)
class CorpusStatusReport:
    """Expected against stored, read from the directory without network (roadmap F6)."""

    #: Plan of the last run, and its identifier; ``None`` before the first run.
    plan_id: str | None
    plan: dict[str, Any] | None
    #: Runs started in this directory, oldest first, and whether each one finished.
    runs: tuple[tuple[str, bool], ...]
    documents: tuple[CorpusDocumentStatus, ...]
    #: Where the documents of the last run come from (query, search report); ``None``
    #: when the run was given a list of ARKs.
    selection: dict[str, Any] | None = None

    @property
    def complete(self) -> bool:
        return all(document.complete for document in self.documents)

    def count(self, state: ArtifactState) -> int:
        return sum(document.count(state) for document in self.documents)


class CorpusStatusWalk(Iterator[CorpusDocumentStatus]):
    """The status of a corpus one document at a time (:meth:`Corpus.status_iter`).

    The plan and the runs are known at once; :attr:`counts` and :attr:`complete` speak of
    the documents given so far, so of the whole corpus once the walk is over.
    """

    def __init__(
        self,
        plan: dict[str, Any] | None,
        runs: tuple[tuple[str, bool], ...],
        selection: dict[str, Any] | None,
        results: Iterator[CorpusDocumentStatus],
    ) -> None:
        #: See :class:`CorpusStatusReport`.
        self.plan_id = None if plan is None else plan_id(plan)
        self.plan = plan
        self.runs = runs
        self.selection = selection
        self.counts: dict[ArtifactState, int] = dict.fromkeys(get_args(ArtifactState), 0)
        self.complete = True
        self._results = results

    def __iter__(self) -> CorpusStatusWalk:
        return self

    def __next__(self) -> CorpusDocumentStatus:
        document = next(self._results)
        for artifact in document.artifacts:
            self.counts[artifact.state] += 1
        self.complete = self.complete and document.complete
        return document


def _sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_lines(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open("rb") as stream:
        for raw_line in stream:
            if line := _json_object(raw_line):
                yield line


#: Times an artifact is asked for again after a pause the gateway asked for.
_ATTEMPTS_AFTER_PAUSE = 3


def _ocr_probes(views: int) -> tuple[int, ...]:
    """The views asked to know whether a document has OCR: first, middle and last."""
    return tuple(sorted({1, (views + 1) // 2, views}))


@dataclass(frozen=True, slots=True)
class _NoOcr:
    """What shows that a document has no OCR."""

    evidence: str
    checked_at: str
    probed_views: tuple[int, ...]


class _LongPause(Exception):
    """The gateway asked for a longer pause than the run accepts: stop it."""

    def __init__(self, error: GallicaRateLimitError) -> None:
        super().__init__(str(error))
        self.error = error


def corpus_status(output: str | Path, *, verify: bool = False) -> CorpusStatusReport:
    """Compare what the last plan of a corpus directory expects with what it holds.

    No request is made. A stored file is checked for presence and size, and with
    ``verify`` for its SHA-256 too. Page-level artifacts are expected for the views
    the stored pagination contains; a requested view it does not contain is counted
    as ``failed`` (``ViewNotFound``), as :meth:`Corpus.fetch` records it.

    Every artifact is in the report: for a very large corpus, see
    :func:`corpus_status_iter`.
    """
    walk = corpus_status_iter(output, verify=verify)
    documents = tuple(walk)
    return CorpusStatusReport(walk.plan_id, walk.plan, walk.runs, documents, walk.selection)


def corpus_status_iter(output: str | Path, *, verify: bool = False) -> CorpusStatusWalk:
    """Like :func:`corpus_status`, one document at a time: memory does not grow with the
    corpus."""
    root = Path(output)
    if not (root / RUNS_NAME).is_file() and not (root / JOURNAL_NAME).is_file():
        raise FileNotFoundError(f"{root} is not a corpus directory: no {JOURNAL_NAME}")
    runs: list[str] = []
    finished: set[str] = set()
    plan: dict[str, Any] | None = None
    selection: dict[str, Any] | None = None
    for line in _read_lines(root / RUNS_NAME):
        if line.get("event") == "started" and isinstance(line.get("plan"), dict):
            runs.append(str(line.get("run_id")))
            plan = line["plan"]
            selection = line.get("selection")
        elif line.get("event") == "finished":
            finished.add(str(line.get("run_id")))
    results = iter(()) if plan is None else _document_statuses(root, plan, verify=verify)
    return CorpusStatusWalk(
        plan, tuple((run, run in finished) for run in runs), selection, results
    )


def _document_statuses(
    root: Path, plan: dict[str, Any], *, verify: bool
) -> Iterator[CorpusDocumentStatus]:
    if not (root / JOURNAL_NAME).is_file():  # stopped before its first artifact
        for ark in plan.get("arks", []):
            yield _document_status(root, plan, ark, {}, {}, set(), verify=verify)
        return
    with closing(_LastWord(root / JOURNAL_NAME)) as journal:
        for ark in plan.get("arks", []):
            stored = {record.path: record for record in journal.stored(ark)}
            failed = {
                str(line["failure"].get("path")): line["failure"] for line in journal.failures(ark)
            }
            absent = {str(line["absence"].get("kind")) for line in journal.absences(ark)}
            yield _document_status(root, plan, ark, stored, failed, absent, verify=verify)


def _document_status(
    root: Path,
    plan: dict[str, Any],
    ark: str,
    stored: Mapping[str, CorpusArtifactRecord],
    failed: Mapping[str, dict[str, Any]],
    absent: AbstractSet[str],
    *,
    verify: bool,
) -> CorpusDocumentStatus:
    def intact(name: str, size: int | None, sha256: str | None) -> bool:
        try:
            if (root / name).stat().st_size != size:
                return False
            return not verify or _sha256_file(root / name) == sha256
        except OSError:
            return False

    def state(kind: ArtifactKind, path: str) -> CorpusArtifactState:
        if (failure := failed.get(path)) is not None:
            return CorpusArtifactState(
                kind,
                path,
                "failed",
                error_type=str(failure.get("error_type")),
                retryable=bool(failure.get("retryable")),
                run_id=failure.get("run_id"),
            )
        record = stored.get(path)
        if record is None:
            return CorpusArtifactState(kind, path, "missing")
        whole = intact(path, record.size, record.sha256)
        if whole and record.received_path not in (None, path):
            whole = intact(str(record.received_path), record.received_size, record.received_sha256)
        return CorpusArtifactState(
            kind,
            path,
            record.outcome if whole else "damaged",
            run_id=record.run_id,
            version=record.version,
        )

    kinds: list[ArtifactKind] = list(plan.get("kinds", []))
    width = plan.get("image_width")
    artifacts: list[CorpusArtifactState] = []
    if plan.get("metadata"):
        artifacts.append(state("metadata", _relative_path(ark, "metadata")))
    if plan.get("iiif_manifest"):
        artifacts.append(state("iiif-manifest", _relative_path(ark, "iiif-manifest")))
    if kinds:
        pagination = state("pagination", _relative_path(ark, "pagination"))
        artifacts.append(pagination)
        views: list[int] = []
        count = 0
        if pagination.state == "stored":
            try:
                count = parse_pagination((root / pagination.path).read_bytes()).image_views
            except GallicaError:
                pass
            requested = plan.get("views")
            views = (
                list(range(1, count + 1))
                if requested == "all"
                else [int(view) for view in requested or []]
            )
        for kind in kinds:
            for view in views:
                path = _relative_path(ark, kind, view, width)
                if kind not in absent or view > count:
                    artifacts.append(state(kind, path))
                else:
                    artifacts.append(CorpusArtifactState(kind, path, "absent"))
    temporal = temporal_status(
        (artifact.run_id, artifact.version)
        for artifact in artifacts
        if artifact.state in ("stored", "empty")
    )
    return CorpusDocumentStatus(ark, tuple(artifacts), temporal)


class CorpusRun(Iterator[CorpusItemResult]):
    """One run of :meth:`Corpus.fetch_iter`: an iterator of document results that
    knows its identifiers before the first document."""

    def __init__(
        self,
        run_id: str,
        plan_id: str,
        plan: dict[str, Any],
        results: Iterator[CorpusItemResult],
    ) -> None:
        #: UUIDv7 carried by every line this run writes.
        self.run_id = run_id
        #: SHA-256 of :attr:`plan` in canonical JSON.
        self.plan_id = plan_id
        #: What the run asks for: documents, artifacts, views, image width, gateway, strict.
        self.plan = plan
        self._results = results

    def __iter__(self) -> CorpusRun:
        return self

    def __next__(self) -> CorpusItemResult:
        return next(self._results)

    def close(self) -> None:
        """Stop the run and release the directory lock."""
        close = getattr(self._results, "close", None)
        if close is not None:
            close()


class Corpus:
    """A resumable collection of Gallica documents.

    Every network call goes through the normal SDK methods, so the client's pacing
    and retry policy apply unchanged. A failure is recorded per artifact: one bad
    response does not prevent the other artifacts of the same document.
    """

    def __init__(
        self, gallica: Gallica, arks: Iterable[str | SearchRecord | Issue] | SearchResults
    ) -> None:
        if isinstance(arks, str):
            raise TypeError("arks must be a list of ARKs, not a single string: use [ark]")
        self._gallica = gallica
        names: dict[str, None] = {}  # ordered, without repetition
        records = 0
        without_ark: list[dict[str, object]] = []
        for value in arks:
            if isinstance(value, SearchRecord):
                records += 1
                if value.ark is None:
                    without_ark.append(
                        {
                            "position": value.position,
                            "title": value.title,
                            "provenance": value.provenance,
                            "link": value.link,
                            "problem": value.problem,
                        }
                    )
                else:
                    names[value.ark] = None
            else:
                names[value.ark if isinstance(value, Issue) else normalize_ark(value)] = None
        self.arks = tuple(names)
        #: Where the documents come from, recorded in ``runs.jsonl`` with each run: the
        #: query and its report, and the records left out because their document is not
        #: on Gallica. ``None`` for a list of ARKs.
        self.selection: dict[str, object] | None = None
        if records or isinstance(arks, (SearchResults, SearchWalk)):
            self.selection = {"records": records, "without_ark": without_ark}
            if isinstance(arks, SearchWalk):
                self.selection["search"] = None if arks.report is None else asdict(arks.report)
            elif isinstance(arks, SearchResults):
                self.selection["search"] = {
                    "query": arks.query,
                    "total": arks.total,
                    "total_uncollapsed": arks.total_uncollapsed,
                    "start_record": arks.start_record,
                }

    def __len__(self) -> int:
        return len(self.arks)

    @staticmethod
    def status(output: str | Path, *, verify: bool = False) -> CorpusStatusReport:
        """What the last plan of ``output`` expects against what it holds, without network.

        See :func:`gallica.corpus.corpus_status`.
        """
        return corpus_status(output, verify=verify)

    @staticmethod
    def status_iter(output: str | Path, *, verify: bool = False) -> CorpusStatusWalk:
        """Like :meth:`status`, one document at a time: memory does not grow with the
        corpus. The walk keeps the counts (:class:`CorpusStatusWalk`)."""
        return corpus_status_iter(output, verify=verify)

    def __iter__(self) -> Iterator[str]:
        return iter(self.arks)

    @staticmethod
    def _normalize_views(
        views: Iterable[int] | Literal["all"] | None,
    ) -> tuple[int, ...] | Literal["all"]:
        if views is None:
            return ()
        if isinstance(views, str):
            if views != "all":
                raise ValueError("views must be an iterable of view numbers or 'all'")
            return "all"
        seen: set[int] = set()
        normalized: list[int] = []
        for raw in views:
            view = check_int("view", raw)
            if view not in seen:
                seen.add(view)
                normalized.append(view)
        return tuple(normalized)

    @staticmethod
    def _metadata_json(metadata: DocumentMetadata) -> bytes:
        """``metadata.json``: every field of the notice; its XML is ``oai_record.xml``."""
        payload: dict[str, object] = {
            item.name: getattr(metadata, item.name)
            for item in fields(metadata)
            if item.name not in ("record", "raw_xml", "identity")
        }
        notice = metadata.record.as_dict()
        payload["fields"], payload["languages"] = notice["fields"], notice["languages"]
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
        return (text + "\n").encode()

    @staticmethod
    def _fingerprint(
        *, gateway: str, ark: str, kind: ArtifactKind, parameters: dict[str, object]
    ) -> str:
        payload = {
            "contract_version": _ARTIFACT_CONTRACT_VERSION,
            "gateway": gateway,
            "ark": ark,
            "kind": kind,
            "parameters": parameters,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _request(
        self,
        root: Path,
        relative: str,
        *,
        ark: str,
        kind: ArtifactKind,
        parameters: dict[str, object] | None = None,
    ) -> _ArtifactRequest:
        normalized = dict(parameters or {})
        return _ArtifactRequest(
            ark=ark,
            kind=kind,
            path=root / relative,
            relative_path=relative,
            fingerprint=self._fingerprint(
                gateway=self._gallica.routes.base_url, ark=ark, kind=kind, parameters=normalized
            ),
            parameters=normalized,
        )

    def _page_request(
        self, root: Path, ark: str, kind: str, view: int, image_width: int
    ) -> _ArtifactRequest:
        if kind == "text":
            return self._request(
                root,
                _relative_path(ark, "text", view),
                ark=ark,
                kind="text",
                parameters={"view": view},
            )
        if kind == "alto":
            return self._request(
                root,
                _relative_path(ark, "alto", view),
                ark=ark,
                kind="alto",
                parameters={"view": view},
            )
        return self._request(
            root,
            _relative_path(ark, "image", view, image_width),
            ark=ark,
            kind="image",
            parameters={"view": view, "width": image_width, "format": "jpg"},
        )

    def _download_after_pauses(
        self, request: _ArtifactRequest, document: Document, max_pause: float
    ) -> tuple[bytes, Fetched[Any]]:
        """Download an artifact, sitting out the pauses the gateway asks for."""
        for attempt in range(_ATTEMPTS_AFTER_PAUSE + 1):
            try:
                return self._download(request, document)
            except GallicaRateLimitError as exc:
                if not self._gallica._transport.wait_for_pause(max_pause):
                    raise _LongPause(exc) from exc
                if attempt == _ATTEMPTS_AFTER_PAUSE:
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _download(request: _ArtifactRequest, document: Document) -> tuple[bytes, Fetched[Any]]:
        """The content of the artifact, and the response it comes from."""
        if request.kind == "metadata":
            notice = document.fetch_metadata()
            return Corpus._metadata_json(notice.value), notice
        if request.kind == "iiif-manifest":
            manifest = document.fetch_iiif_manifest()
            return manifest.content, manifest
        if request.kind == "pagination":
            pagination = document.fetch_pagination()
            return pagination.content, pagination
        page = document.page(int(str(request.parameters["view"])))
        if request.kind == "text":
            text = page.fetch_text()
            return text.value.encode("utf-8"), text
        if request.kind == "alto":
            # As the service answers: a 500 is told from an absence of OCR elsewhere.
            alto = page._request_alto()
            return alto.value.xml, alto
        image = page.fetch_image(width=int(str(request.parameters["width"])), fmt="jpg")
        return image.value, image

    @staticmethod
    def _record(
        request: _ArtifactRequest,
        content: bytes,
        source: Fetched[Any],
        *,
        run_id: str,
        version: str | None,
    ) -> CorpusArtifactRecord:
        unchanged = content == source.content
        alto = source.value if isinstance(source.value, AltoPage) else None
        beside = request.relative_path
        if not unchanged:
            beside = f"{beside.rpartition('/')[0]}/{_RECEIVED_NAMES[request.kind]}"
        return CorpusArtifactRecord(
            kind=request.kind,
            path=request.relative_path,
            fingerprint=request.fingerprint,
            sha256=hashlib.sha256(content).hexdigest(),
            size=len(content),
            parameters=request.parameters,
            sdk_version=__version__,
            ark=request.ark,
            source_url=source.url,
            media_type=_MEDIA_TYPES[request.kind],
            retrieved_at=source.retrieved_at,
            run_id=run_id,
            version=version,
            outcome="empty" if request.kind == "text" and not content else "stored",
            received_path=beside,
            received_sha256=source.sha256,
            received_size=len(source.content),
            transformation=None if unchanged else source.transformation,
            identity=str(source.identity.status),
            identity_scopes=tuple(str(scope) for scope in source.identity.scopes),
            encoding=source.encoding,
            encoding_declared=source.encoding_declared,
            ocr_date=alto.processing_date if alto else None,
            ocr_software=alto.software if alto else None,
            headers=dict(source.headers),
        )

    @staticmethod
    def _reusable(
        root: Path,
        request: _ArtifactRequest,
        index: _JournalIndex,
    ) -> tuple[CorpusArtifactRecord, bytes] | None:
        """The record of an intact artifact that answers the request, and the bytes to
        validate again."""
        record = index.get(request.relative_path)
        if (
            record is None
            or record.fingerprint != request.fingerprint
            or record.kind != request.kind
            or record.ark != request.ark
            or record.parameters != request.parameters
        ):
            return None
        stored = _read_intact(root, record)
        if stored is None:
            return None
        return record, stored[1] if request.kind == "metadata" else stored[0]

    @staticmethod
    def _failure_for(request: _ArtifactRequest, exc: GallicaError) -> CorpusArtifactFailure:
        status = exc.status_code if isinstance(exc, GallicaHTTPError) else None
        return CorpusArtifactFailure(
            kind=request.kind,
            path=request.relative_path,
            fingerprint=request.fingerprint,
            parameters=request.parameters,
            error_type=type(exc).__name__,
            message=str(exc),
            # Nothing proved that the document has no OCR, or no ALTO would have been
            # requested: this 500 is an incident until shown otherwise.
            retryable=exc.retryable or (request.kind == "alto" and status == 500),
            status_code=status,
            sdk_version=__version__,
        )

    def fetch(
        self,
        output: str | Path,
        *,
        metadata: bool = True,
        text: bool = False,
        alto: bool = False,
        images: bool = False,
        iiif_manifest: bool = False,
        views: Iterable[int] | Literal["all"] | None = None,
        image_width: int = 1000,
        resume: bool = True,
        max_age: timedelta | None = None,
        revalidate: Revalidation = "never",
        max_pause: timedelta = timedelta(hours=1),
    ) -> CorpusReport:
        """Download the requested artifacts of every document into ``output``.

        ``text``, ``alto`` and ``images`` are page-level: they need ``views``, either
        view numbers (1-based) or ``"all"``. Each document's pagination is read first
        (``pagination.xml``); a requested view it does not contain is recorded as a
        ``ViewNotFound`` failure without a request; if the pagination itself fails, no
        page-level artifact of that document is requested and only that failure is
        recorded (resume retries both). When the pagination says that the document has no
        OCR, the notice and up to three views (ALTO, then text) are asked too: the text and
        ALTO are recorded as absent (:class:`CorpusAbsence`) only if all agree. Images are stored per width (``image-<width>.jpg``), so changing
        ``image_width`` keeps earlier files. ``iiif_manifest`` stores the manifest, the only
        response with the rights URI and the required statement (5 requests per minute).

        With ``resume`` (default), files recorded in ``artifacts.jsonl`` whose request,
        size and SHA-256 still match, and which the current validators still accept,
        are reused without a request. ``max_age`` refuses files retrieved longer ago;
        ``revalidate="if-changed"`` reads each notice again (one request per document)
        and fetches the whole document again when its OAI ``datestamp`` changed. Only one process
        may write to a directory at a time (:class:`CorpusLockedError`). Service
        errors are recorded per artifact in the report; local I/O errors propagate.

        When the gateway asks for a pause (HTTP 429), the run waits until it is over and
        asks for the same artifact again. A pause longer than ``max_pause`` stops the run
        with :class:`GallicaRateLimitError`: nothing is recorded as failed for it, and
        the same call resumes later.
        """
        run = self.fetch_iter(
            output,
            metadata=metadata,
            text=text,
            alto=alto,
            images=images,
            iiif_manifest=iiif_manifest,
            views=views,
            image_width=image_width,
            resume=resume,
            max_age=max_age,
            revalidate=revalidate,
            max_pause=max_pause,
        )
        items = tuple(run)
        root = Path(output)
        return CorpusReport(
            items=items,
            manifest_path=str(root / MANIFEST_NAME),
            journal_path=str(root / JOURNAL_NAME),
            run_id=run.run_id,
            plan_id=run.plan_id,
        )

    def fetch_iter(
        self,
        output: str | Path,
        *,
        metadata: bool = True,
        text: bool = False,
        alto: bool = False,
        images: bool = False,
        iiif_manifest: bool = False,
        views: Iterable[int] | Literal["all"] | None = None,
        image_width: int = 1000,
        resume: bool = True,
        max_age: timedelta | None = None,
        revalidate: Revalidation = "never",
        max_pause: timedelta = timedelta(hours=1),
    ) -> CorpusRun:
        """Like :meth:`fetch`, one :class:`CorpusItemResult` per document as it is
        done, without keeping them: memory does not grow with the number of
        artifacts (the ARKs asked for stay, one string per document).

        The returned :class:`CorpusRun` knows its ``run_id`` and ``plan_id`` before
        the first document. The directory stays locked until the iteration ends;
        close the iterator (or let it be collected) to release it early.
        """
        normalized_views = self._normalize_views(views)
        page_level = text or alto or images
        if not metadata and not iiif_manifest and not page_level:
            raise ValueError("at least one artifact must be requested")
        if page_level and not normalized_views:
            raise ValueError(
                "views must be given (view numbers or 'all') when requesting text, ALTO or images"
            )
        image_width = check_int("image_width", image_width)
        if max_age is not None and (not isinstance(max_age, timedelta) or max_age < timedelta(0)):
            raise ValueError("max_age must be a non-negative timedelta")
        if not isinstance(max_pause, timedelta) or max_pause < timedelta(0):
            raise ValueError("max_pause must be a non-negative timedelta")
        if revalidate not in ("never", "if-changed"):
            raise ValueError("revalidate must be 'never' or 'if-changed'")
        if revalidate == "if-changed" and not metadata:
            raise ValueError("revalidate='if-changed' reads the notice: metadata must be True")

        if isinstance(output, str) and not output.strip():
            raise ValueError("output must name a directory")
        root = Path(output)
        journal = root / JOURNAL_NAME
        manifest = root / MANIFEST_NAME
        kinds = tuple(
            kind for kind, wanted in (("text", text), ("alto", alto), ("image", images)) if wanted
        )
        plan: dict[str, Any] = {
            "plan_version": _PLAN_VERSION,
            "gateway": self._gallica.routes.base_url,
            "arks": list(self.arks),
            "strict": self._gallica.strict,
            "metadata": metadata,
            "iiif_manifest": iiif_manifest,
            "kinds": list(kinds),
            "views": normalized_views if normalized_views == "all" else list(normalized_views),
            "image_width": image_width if images else None,
            "max_age_seconds": None if max_age is None else max_age.total_seconds(),
            "revalidate": revalidate,
        }
        run_id = uuid7()
        return CorpusRun(
            run_id,
            plan_id(plan),
            plan,
            self._fetch_all(
                root,
                journal,
                manifest,
                run_id=run_id,
                plan=plan,
                metadata=metadata,
                iiif_manifest=iiif_manifest,
                kinds=kinds,
                views=normalized_views,
                image_width=image_width,
                resume=resume,
                max_age=max_age,
                revalidate=revalidate,
                max_pause=max_pause.total_seconds(),
            ),
        )

    def _fetch_all(
        self,
        root: Path,
        journal: Path,
        manifest: Path,
        *,
        run_id: str,
        plan: dict[str, Any],
        metadata: bool,
        iiif_manifest: bool,
        kinds: tuple[str, ...],
        views: tuple[int, ...] | Literal["all"],
        image_width: int,
        resume: bool,
        max_age: timedelta | None,
        revalidate: Revalidation,
        max_pause: float,
    ) -> Iterator[CorpusItemResult]:
        with _directory_lock(root):
            runs = root / RUNS_NAME
            _append_line(
                runs,
                {
                    "event": "started",
                    "run_id": run_id,
                    "plan_id": plan_id(plan),
                    "plan": plan,
                    "selection": self.selection,
                    "policy": self._gallica._policy(),
                    "sdk_version": __version__,
                    "at": _now(),
                },
            )
            index = _JournalIndex(root)
            documents = failed = 0
            try:
                for ark in self.arks:
                    item = self._fetch_document(
                        root,
                        journal,
                        index,
                        ark,
                        run_id=run_id,
                        metadata=metadata,
                        iiif_manifest=iiif_manifest,
                        kinds=kinds,
                        views=views,
                        image_width=image_width,
                        resume=resume,
                        max_age=max_age,
                        revalidate=revalidate,
                        max_pause=max_pause,
                    )
                    payload = _manifest_line(root, item)
                    payload["_manifest_version"] = _MANIFEST_VERSION
                    payload["_sdk_version"] = __version__
                    payload["_written_at"] = _now()
                    payload["run_id"] = run_id
                    payload["plan_id"] = plan_id(plan)
                    # Nothing new was stored for a document reused whole: a power cut may
                    # lose this line, not an artifact.
                    _append_line(manifest, payload, sync=item.status != "skipped")
                    documents += 1
                    failed += item.status == "error"
                    yield item
                _append_line(
                    runs,
                    {
                        "event": "finished",
                        "run_id": run_id,
                        "documents": documents,
                        "failed_documents": failed,
                        "at": _now(),
                    },
                )
            finally:
                index.close()

    def _fetch_document(
        self,
        root: Path,
        journal: Path,
        index: _JournalIndex,
        ark: str,
        *,
        run_id: str,
        metadata: bool,
        iiif_manifest: bool,
        kinds: tuple[str, ...],
        views: tuple[int, ...] | Literal["all"],
        image_width: int,
        resume: bool,
        max_age: timedelta | None,
        revalidate: Revalidation,
        max_pause: float,
    ) -> CorpusItemResult:
        document = self._gallica.document(ark)
        requested: list[_ArtifactRequest] = []
        stored: dict[str, CorpusArtifactRecord] = {}
        failures: list[CorpusArtifactFailure] = []
        downloaded = False
        # datestamp of the notice read in this run; whether reuse is still allowed.
        version: str | None = None
        reuse = resume
        oldest = None if max_age is None else datetime.now(UTC) - max_age

        def reusable(request: _ArtifactRequest) -> CorpusArtifactRecord | None:
            found = self._reusable(root, request, index) if reuse else None
            if found is None:
                return None
            record, content = found
            if oldest is not None and _parse_time(record.retrieved_at) < oldest:
                return None
            view = request.parameters.get("view")
            reason = revalidate_content(
                request.kind, content, ark, int(str(view)) if view is not None else None
            )
            if reason is not None:
                _append_line(
                    journal,
                    {
                        "event": "rejected",
                        "ark": ark,
                        "path": record.path,
                        "reason": reason,
                        "run_id": run_id,
                    },
                )
                return None
            return record

        # What was asked for to know whether the document has OCR, kept for ``obtain``.
        probed: dict[str, tuple[bytes, Fetched[Any]]] = {}

        def without_ocr(
            count: int, views: tuple[int, ...], wanted: Sequence[str], quality: float | None
        ) -> _NoOcr | None:
            """What shows that the document has no OCR; ``None`` as soon as one service
            says otherwise, refuses or fails. The pagination already says that there is
            none, which is wrong for some documents."""
            for kind in wanted if reuse else ():
                known = index.absence(ark, kind)
                if known is not None and (
                    oldest is None or _parse_time(str(known["checked_at"])) >= oldest
                ):
                    return _NoOcr(
                        str(known["evidence"]),
                        str(known["checked_at"]),
                        tuple(known["probed_views"]),
                    )
                if any(index.get(_relative_path(ark, kind, view)) for view in views):
                    return None  # settled by an earlier run: there is something to get
            if quality:
                return None
            asked = _ocr_probes(count)
            for kind in ("alto", "text"):
                for view in asked:
                    request = self._page_request(root, ark, kind, view, image_width)
                    try:
                        found = self._download_after_pauses(request, document, max_pause)
                    except _LongPause as exc:
                        raise exc.error from None
                    except GallicaServerError as exc:
                        if kind == "alto" and exc.status_code == 500:
                            continue  # how the service says that there is no ALTO
                        return None
                    except GallicaError:
                        return None
                    if kind == "alto" or found[0]:
                        probed[request.relative_path] = found
                        return None
            notice = "" if quality is None else f"; notice nqamoyen={quality:g}"
            numbers = ", ".join(map(str, asked))
            return _NoOcr(
                f"Pagination hasContent=false{notice}; "
                f"view{'s' if len(asked) > 1 else ''} {numbers}: ALTO HTTP 500, no text",
                _now(),
                asked,
            )

        def obtain(
            request: _ArtifactRequest, *, fresh: bool = False
        ) -> CorpusArtifactRecord | None:
            nonlocal downloaded, version
            requested.append(request)
            reused = None if fresh else reusable(request)
            if reused is not None:
                stored[request.relative_path] = reused
                return reused
            try:
                if request.relative_path in probed:
                    content, source = probed.pop(request.relative_path)
                else:
                    content, source = self._download_after_pauses(request, document, max_pause)
            except _LongPause as exc:
                raise exc.error from None
            except GallicaError as exc:
                failure = replace(self._failure_for(request, exc), run_id=run_id)
                _append_line(journal, {"event": "failed", "ark": ark, "failure": asdict(failure)})
                failures.append(failure)
                return None
            if request.kind == "metadata":
                version = source.value.datestamp
            record = self._record(request, content, source, run_id=run_id, version=version)
            if record.received_path is not None and record.received_path != record.path:
                _write_atomic(root / record.received_path, source.content)
            _write_atomic(request.path, content)
            _append_line(journal, {"event": "stored", "ark": ark, "artifact": asdict(record)})
            index.catch_up()
            stored[record.path] = record
            downloaded = True
            return record

        quality: float | None = None  # ``nqamoyen`` of the notice, when it is known
        if metadata:
            request = self._request(root, _relative_path(ark, "metadata"), ark=ark, kind="metadata")
            if revalidate == "if-changed":
                before = index.get(request.relative_path) if resume else None
                previous = _stored_datestamp(root, before, ark)
                record = obtain(request, fresh=True)
                # Unchanged notice: the earlier artifacts are copies of this same state.
                unchanged = record is not None and version is not None and previous == version
                reuse = resume and unchanged
            else:
                record = obtain(request)
            if record is not None:
                quality = json.loads((root / record.path).read_bytes()).get("ocr_quality")

        if iiif_manifest:
            obtain(
                self._request(
                    root, _relative_path(ark, "iiif-manifest"), ark=ark, kind="iiif-manifest"
                )
            )

        document_views: tuple[int, ...] = ()
        absences: list[CorpusAbsence] = []
        if kinds:
            # The service answers a view that does not exist like a view without text
            # (an empty 200), so the pagination decides which views exist.
            pagination_request = self._request(
                root, _relative_path(ark, "pagination"), ark=ark, kind="pagination"
            )
            record = obtain(pagination_request)
            if record is not None:
                pages = _last_pagination((root / record.path).read_bytes())
                existing = range(1, pages.image_views + 1)
                if views == "all":
                    document_views = tuple(existing)
                else:
                    document_views = tuple(view for view in views if view in existing)
                    missing_views = tuple(view for view in views if view not in existing)
                    for kind in kinds:
                        for view in missing_views:
                            request = self._page_request(root, ark, kind, view, image_width)
                            failure = CorpusArtifactFailure(
                                kind=request.kind,
                                path=request.relative_path,
                                fingerprint=request.fingerprint,
                                parameters=request.parameters,
                                error_type="ViewNotFound",
                                message=(
                                    f"view {view} does not exist: {ark} has "
                                    f"{pages.image_views} views"
                                ),
                                retryable=False,
                                status_code=None,
                                sdk_version=__version__,
                                run_id=run_id,
                            )
                            _append_line(
                                journal, {"event": "failed", "ark": ark, "failure": asdict(failure)}
                            )
                            failures.append(failure)

                wanted = [kind for kind in ("text", "alto") if kind in kinds]
                if pages.has_content is False and document_views and wanted:
                    none = without_ocr(pages.image_views, document_views, wanted, quality)
                    if none is not None:
                        for kind in wanted:
                            absence = CorpusAbsence(
                                ark=ark,
                                kind="text" if kind == "text" else "alto",
                                reason="no-ocr",
                                evidence=none.evidence,
                                views=len(document_views),
                                run_id=run_id,
                                checked_at=none.checked_at,
                                probed_views=none.probed_views,
                            )
                            absences.append(absence)
                            known = index.absence(ark, kind)
                            if known is None or known["checked_at"] != absence.checked_at:
                                _append_line(
                                    journal,
                                    {"event": "absent", "ark": ark, "absence": asdict(absence)},
                                )
                                index.catch_up()

        without = {absence.kind for absence in absences}
        for kind in kinds:
            for view in () if kind in without else document_views:
                obtain(self._page_request(root, ark, kind, view, image_width))

        def paths(kind: str) -> tuple[str, ...]:
            return tuple(
                str(request.path)
                for request in requested
                if request.kind == kind and request.relative_path in stored
            )

        metadata_paths = paths("metadata")
        iiif_manifest_paths = paths("iiif-manifest")
        status: CorpusStatus = "error" if failures else ("success" if downloaded else "skipped")
        records = [
            stored[request.relative_path]
            for request in requested
            if request.relative_path in stored
        ]
        if revalidate == "if-changed" and version is not None and (reuse or not resume):
            # Unchanged notice: its artifacts of earlier runs go with it.
            temporal: TemporalStatus = (
                "one-run" if len({record.run_id for record in records}) <= 1 else "same-notice"
            )
        else:
            temporal = temporal_status((record.run_id, record.version) for record in records)
        return CorpusItemResult(
            ark=ark,
            status=status,
            metadata_path=metadata_paths[0] if metadata_paths else None,
            text_paths=paths("text"),
            alto_paths=paths("alto"),
            image_paths=paths("image"),
            artifacts=tuple(
                stored[request.relative_path]
                for request in requested
                if request.relative_path in stored
            ),
            failure_details=tuple(failures),
            error="; ".join(
                f"{failure.kind}: {failure.error_type}: {failure.message}" for failure in failures
            )
            or None,
            temporal=temporal,
            iiif_manifest_path=iiif_manifest_paths[0] if iiif_manifest_paths else None,
            absences=tuple(absences),
        )
