"""Resumable download of Gallica documents into a local directory.

Layout of a corpus directory::

    artifacts.jsonl            journal: one line per stored or failed artifact
    manifest.jsonl             one summary line per document and run
    documents/<ark>/metadata.json
    documents/<ark>/pagination.xml          (when views="all")
    documents/<ark>/pages/<view>/text.txt
    documents/<ark>/pages/<view>/alto.xml
    documents/<ark>/pages/<view>/image-<width>.jpg

Every file is written atomically (temporary file, ``fsync``, rename) and recorded
in the journal before the next request starts, so an interrupted run loses at most
the artifact in flight. Resume reuses a file only when its journal record matches
the request and the file's size and SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import httpx

from ._version import __version__
from .ark import normalize_ark
from .exceptions import GallicaError, GallicaHTTPError
from .parsing import parse_pagination

if TYPE_CHECKING:
    from .client import Gallica
    from .document import Document

CorpusStatus = Literal["success", "error", "skipped"]
ArtifactKind = Literal["metadata", "pagination", "text", "alto", "image"]

JOURNAL_NAME = "artifacts.jsonl"
MANIFEST_NAME = "manifest.jsonl"
LOCK_NAME = ".corpus.lock"
_ARTIFACT_CONTRACT_VERSION = 2
_MANIFEST_VERSION = 3
_O_BINARY = getattr(os, "O_BINARY", 0)
_MEDIA_TYPES: dict[str, str] = {
    "metadata": "application/json",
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
            except OSError as exc:
                raise CorpusLockedError(f"{root} is being written by another process") from exc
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


def _relative_to(root: Path, value: object) -> object:
    """Express manifest paths relative to the corpus directory."""
    if isinstance(value, str):
        return Path(value).relative_to(root).as_posix()
    if isinstance(value, (list, tuple)):
        return [Path(item).relative_to(root).as_posix() for item in value]
    return value


def _append_line(path: Path, payload: dict[str, object]) -> None:
    """Append one JSON line and flush it to disk; a torn last line is isolated."""
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                line = b"\n" + line
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def _load_journal(path: Path) -> dict[str, CorpusArtifactRecord]:
    """Return the latest stored record per relative path; unreadable lines are ignored."""
    known: dict[str, CorpusArtifactRecord] = {}
    if not path.is_file():
        return known
    with path.open("rb") as stream:
        for raw_line in stream:
            try:
                payload = json.loads(raw_line)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(payload, dict) or payload.get("event") != "stored":
                continue
            raw = payload.get("artifact")
            if not isinstance(raw, dict):
                continue
            try:
                parameters = raw["parameters"]
                if not isinstance(parameters, dict):
                    continue
                record = CorpusArtifactRecord(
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
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            known[record.path] = record
    return known


class Corpus:
    """A resumable collection of Gallica documents.

    Every network call goes through the normal SDK methods, so the client's pacing
    and retry policy apply unchanged. A failure is recorded per artifact: one bad
    response does not prevent the other artifacts of the same document.
    """

    def __init__(self, gallica: Gallica, arks: Iterable[str]) -> None:
        if isinstance(arks, str):
            raise TypeError("arks must be a list of ARKs, not a single string: use [ark]")
        self._gallica = gallica
        seen: set[str] = set()
        normalized: list[str] = []
        for value in arks:
            ark = normalize_ark(value)
            if ark not in seen:
                seen.add(ark)
                normalized.append(ark)
        self.arks = tuple(normalized)

    def __len__(self) -> int:
        return len(self.arks)

    def __iter__(self) -> Iterator[str]:
        return iter(self.arks)

    @staticmethod
    def _normalize_views(views: Iterable[int] | Literal["all"] | None) -> tuple[int, ...] | Literal["all"]:
        if views is None:
            return ()
        if isinstance(views, str):
            if views != "all":
                raise ValueError("views must be an iterable of view numbers or 'all'")
            return "all"
        seen: set[int] = set()
        normalized: list[int] = []
        for view in views:
            if isinstance(view, bool) or not isinstance(view, int) or view < 1:
                raise ValueError("views must contain only integers >= 1")
            if view not in seen:
                seen.add(view)
                normalized.append(view)
        return tuple(normalized)

    @staticmethod
    def _metadata_json(metadata: object) -> bytes:
        from .models import DocumentMetadata

        if not isinstance(metadata, DocumentMetadata):
            raise TypeError("metadata must be a DocumentMetadata instance")
        payload = {
            "ark": metadata.ark,
            "indexing_mode": metadata.indexing_mode,
            "ocr_quality": metadata.ocr_quality,
            "fields": {key: list(values) for key, values in metadata.record.fields.items()},
            "raw_xml": metadata.raw_xml,
        }
        return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()

    @staticmethod
    def _fingerprint(*, ark: str, kind: ArtifactKind, parameters: dict[str, object]) -> str:
        payload = {
            "contract_version": _ARTIFACT_CONTRACT_VERSION,
            "ark": ark,
            "kind": kind,
            "parameters": parameters,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @classmethod
    def _request(
        cls,
        root: Path,
        relative: str,
        *,
        ark: str,
        kind: ArtifactKind,
        parameters: dict[str, object] | None = None,
    ) -> _ArtifactRequest:
        normalized = dict(parameters or {})
        path = root / "documents" / ark / relative
        return _ArtifactRequest(
            ark=ark,
            kind=kind,
            path=path,
            relative_path=path.relative_to(root).as_posix(),
            fingerprint=cls._fingerprint(ark=ark, kind=kind, parameters=normalized),
            parameters=normalized,
        )

    @classmethod
    def _page_request(
        cls, root: Path, ark: str, kind: str, view: int, image_width: int
    ) -> _ArtifactRequest:
        if kind == "text":
            return cls._request(
                root, f"pages/{view}/text.txt", ark=ark, kind="text", parameters={"view": view}
            )
        if kind == "alto":
            return cls._request(
                root, f"pages/{view}/alto.xml", ark=ark, kind="alto", parameters={"view": view}
            )
        return cls._request(
            root,
            f"pages/{view}/image-{image_width}.jpg",
            ark=ark,
            kind="image",
            parameters={"view": view, "width": image_width, "format": "jpg"},
        )

    def _source_url(self, request: _ArtifactRequest) -> str:
        routes = self._gallica.routes
        ark_param = f"ark:/12148/{request.ark}"
        if request.kind == "metadata":
            return str(httpx.URL(routes.oai_record, params={"ark": ark_param}))
        if request.kind == "pagination":
            return str(httpx.URL(routes.pagination, params={"ark": ark_param}))
        view = int(str(request.parameters["view"]))
        if request.kind == "text":
            return routes.text_view(request.ark, view)
        if request.kind == "alto":
            return str(
                httpx.URL(routes.alto, params={"O": request.ark, "E": "ALTO", "Deb": str(view)})
            )
        width = int(str(request.parameters["width"]))
        return f"{routes.iiif_image(request.ark, view)}/full/{width},/0/default.jpg"

    @staticmethod
    def _download(request: _ArtifactRequest, document: Document) -> bytes:
        if request.kind == "metadata":
            return Corpus._metadata_json(document.metadata())
        if request.kind == "pagination":
            return document.pagination().raw_xml.encode("utf-8")
        view = int(str(request.parameters["view"]))
        if request.kind == "text":
            return document.page(view).text().encode("utf-8")
        if request.kind == "alto":
            return document.page(view).alto()
        width = int(str(request.parameters["width"]))
        return document.page(view).image(width=width, fmt="jpg")

    @staticmethod
    def _reusable(
        root: Path,
        request: _ArtifactRequest,
        known: dict[str, CorpusArtifactRecord],
    ) -> CorpusArtifactRecord | None:
        record = known.get(request.relative_path)
        if (
            record is None
            or record.fingerprint != request.fingerprint
            or record.kind != request.kind
            or record.ark != request.ark
            or record.parameters != request.parameters
        ):
            return None
        try:
            content = (root / record.path).read_bytes()
        except OSError:
            return None
        if len(content) != record.size or hashlib.sha256(content).hexdigest() != record.sha256:
            return None
        return record

    @staticmethod
    def _failure_for(request: _ArtifactRequest, exc: GallicaError) -> CorpusArtifactFailure:
        return CorpusArtifactFailure(
            kind=request.kind,
            path=request.relative_path,
            fingerprint=request.fingerprint,
            parameters=request.parameters,
            error_type=type(exc).__name__,
            message=str(exc),
            retryable=exc.retryable,
            status_code=exc.status_code if isinstance(exc, GallicaHTTPError) else None,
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
        views: Iterable[int] | Literal["all"] | None = None,
        image_width: int = 1000,
        resume: bool = True,
    ) -> CorpusReport:
        """Download the requested artifacts of every document into ``output``.

        ``text``, ``alto`` and ``images`` are page-level: they need ``views``, either
        view numbers (1-based) or ``"all"``. Each document's pagination is read first
        (``pagination.xml``); a requested view it does not contain is recorded as a
        ``ViewNotFound`` failure without a request; if the pagination itself fails, no
        page-level artifact of that document is requested and only that failure is
        recorded (resume retries both). Text is fetched view by view. Images are stored per width
        (``image-<width>.jpg``), so changing ``image_width`` keeps earlier files.

        With ``resume`` (default), files recorded in ``artifacts.jsonl`` whose request,
        size and SHA-256 still match are reused without a request. Only one process
        may write to a directory at a time (:class:`CorpusLockedError`). Service
        errors are recorded per artifact in the report; local I/O errors propagate.
        """
        normalized_views = self._normalize_views(views)
        page_level = text or alto or images
        if not metadata and not page_level:
            raise ValueError("at least one artifact must be requested")
        if page_level and not normalized_views:
            raise ValueError(
                "views must be given (view numbers or 'all') when requesting text, ALTO or images"
            )
        if isinstance(image_width, bool) or not isinstance(image_width, int) or image_width < 1:
            raise ValueError("image_width must be an integer >= 1")

        if isinstance(output, str) and not output.strip():
            raise ValueError("output must name a directory")
        root = Path(output)
        journal = root / JOURNAL_NAME
        manifest = root / MANIFEST_NAME
        kinds = tuple(
            kind for kind, wanted in (("text", text), ("alto", alto), ("image", images)) if wanted
        )
        items: list[CorpusItemResult] = []
        with _directory_lock(root):
            known = _load_journal(journal) if resume else {}
            for ark in self.arks:
                item = self._fetch_document(
                    root,
                    journal,
                    known,
                    ark,
                    metadata=metadata,
                    kinds=kinds,
                    views=normalized_views,
                    image_width=image_width,
                    resume=resume,
                )
                payload = asdict(item)
                for key in ("metadata_path", "text_paths", "alto_paths", "image_paths"):
                    payload[key] = _relative_to(root, payload[key])
                payload["_manifest_version"] = _MANIFEST_VERSION
                payload["_sdk_version"] = __version__
                payload["_written_at"] = _now()
                _append_line(manifest, payload)
                items.append(item)
        return CorpusReport(
            items=tuple(items), manifest_path=str(manifest), journal_path=str(journal)
        )

    def _fetch_document(
        self,
        root: Path,
        journal: Path,
        known: dict[str, CorpusArtifactRecord],
        ark: str,
        *,
        metadata: bool,
        kinds: tuple[str, ...],
        views: tuple[int, ...] | Literal["all"],
        image_width: int,
        resume: bool,
    ) -> CorpusItemResult:
        document = self._gallica.document(ark)
        requested: list[_ArtifactRequest] = []
        stored: dict[str, CorpusArtifactRecord] = {}
        failures: list[CorpusArtifactFailure] = []
        downloaded = False

        def obtain(request: _ArtifactRequest) -> CorpusArtifactRecord | None:
            nonlocal downloaded
            requested.append(request)
            reused = self._reusable(root, request, known) if resume else None
            if reused is not None:
                stored[request.relative_path] = reused
                return reused
            try:
                content = self._download(request, document)
            except GallicaError as exc:
                failure = self._failure_for(request, exc)
                _append_line(journal, {"event": "failed", "ark": ark, "failure": asdict(failure)})
                failures.append(failure)
                return None
            _write_atomic(request.path, content)
            record = CorpusArtifactRecord(
                kind=request.kind,
                path=request.relative_path,
                fingerprint=request.fingerprint,
                sha256=hashlib.sha256(content).hexdigest(),
                size=len(content),
                parameters=request.parameters,
                sdk_version=__version__,
                ark=ark,
                source_url=self._source_url(request),
                media_type=_MEDIA_TYPES[request.kind],
                retrieved_at=_now(),
            )
            _append_line(journal, {"event": "stored", "ark": ark, "artifact": asdict(record)})
            known[record.path] = record
            stored[record.path] = record
            downloaded = True
            return record

        if metadata:
            obtain(self._request(root, "metadata.json", ark=ark, kind="metadata"))

        document_views: tuple[int, ...] = ()
        if kinds:
            # The service answers a view that does not exist like a view without text
            # (an empty 200), so the pagination decides which views exist.
            pagination_request = self._request(root, "pagination.xml", ark=ark, kind="pagination")
            record = obtain(pagination_request)
            if record is not None:
                pages = parse_pagination((root / record.path).read_text(encoding="utf-8"))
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
                            )
                            _append_line(
                                journal, {"event": "failed", "ark": ark, "failure": asdict(failure)}
                            )
                            failures.append(failure)

        for kind in kinds:
            for view in document_views:
                obtain(self._page_request(root, ark, kind, view, image_width))

        def paths(kind: str) -> tuple[str, ...]:
            return tuple(
                str(request.path)
                for request in requested
                if request.kind == kind and request.relative_path in stored
            )

        metadata_paths = paths("metadata")
        status: CorpusStatus = "error" if failures else ("success" if downloaded else "skipped")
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
        )
