"""Export a corpus as a BagIt bag whose payload is an RO-Crate (roadmap F6).

The bag follows BagIt 1.0 (RFC 8493); its ``data/`` directory is an RO-Crate 1.1
("Bagged RO-Crate"): the corpus files, the journal of the exported artifacts and
``ro-crate-metadata.json``. Every file is checked against the journal (size and
SHA-256) before it is copied: an export never carries a file the journal does not
vouch for.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from ._version import __version__
from .corpus import JOURNAL_NAME, CorpusArtifactRecord, _directory_lock, _load_journal
from .routes import ARK_NAAN, permalink

BAGIT_VERSION = "1.0"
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
    #: Bytes of the corpus artifacts.
    payload_bytes: int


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


def _copy_checked(source: Path, target: Path, record: CorpusArtifactRecord) -> dict[str, str]:
    digests = {name: hashlib.new(name) for name in _ALGORITHMS}
    size = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        reader = source.open("rb")
    except FileNotFoundError as exc:
        raise ExportError(f"{record.path} is in the journal but missing") from exc
    with reader, target.open("xb") as writer:
        while chunk := reader.read(_CHUNK):
            size += len(chunk)
            for digest in digests.values():
                digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    sums = {name: digest.hexdigest() for name, digest in digests.items()}
    if size != record.size or sums["sha256"] != record.sha256:
        raise ExportError(f"{record.path} differs from the journal (size or SHA-256)")
    return sums


def _write_payload(target: Path, content: bytes) -> dict[str, str]:
    target.write_bytes(content)
    return {name: hashlib.new(name, content).hexdigest() for name in _ALGORITHMS}


def _manifest(entries: Iterable[tuple[str, dict[str, str]]], algorithm: str) -> bytes:
    # RFC 8493 § 2.1.3: "checksum filepath", one per line, filepath percent-encoding
    # only for CR, LF and %, which journal paths never contain.
    return "".join(f"{sums[algorithm]}  {path}\n" for path, sums in entries).encode("utf-8")


def _one_or_many(ids: list[str]) -> object:
    """JSON-LD value: a single reference, or a list when there are several."""
    refs = [{"@id": identifier} for identifier in ids]
    return refs[0] if len(refs) == 1 else refs


def _ro_crate(
    records: list[CorpusArtifactRecord],
    *,
    title: str,
    description: str,
    license_url: str,
    author: str | None,
    publisher: str | None,
    today: str,
) -> bytes:
    documents = sorted({record.ark for record in records})
    times = sorted(record.retrieved_at for record in records)
    root: dict[str, object] = {
        "@id": "./",
        "@type": "Dataset",
        "name": title,
        "description": description,
        "datePublished": today,
        "hasPart": [{"@id": JOURNAL_NAME}] + [{"@id": record.path} for record in records],
        "about": _one_or_many([permalink(ark) for ark in documents]),
    }
    contextual: list[dict[str, object]] = []
    root["license"] = {"@id": license_url}
    contextual.append({"@id": license_url, "@type": "CreativeWork", "name": license_url})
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
            "name": "Journal of the exported artifacts",
            "description": "One JSON line per artifact: request parameters, source URL, "
            "retrieval time, size and SHA-256 (see docs/corpus.md).",
            "encodingFormat": "application/x-ndjson",
        },
    ]
    for record in records:
        graph.append(
            {
                "@id": record.path,
                "@type": "File",
                "name": f"{record.kind} of {record.ark}",
                # The media type without parameters (``text/plain``, not ``…; charset``).
                "encodingFormat": record.media_type.split(";")[0].strip(),
                "contentSize": str(record.size),
                "contentUrl": record.source_url,
                "dateCreated": record.retrieved_at,
                "about": {"@id": permalink(record.ark)},
            }
        )
    for ark in documents:
        graph.append(
            {
                "@id": permalink(ark),
                "@type": "CreativeWork",
                "name": ark,
                "identifier": f"ark:/{ARK_NAAN}/{ark}",
            }
        )
    graph.append(
        {
            "@id": "#retrieval",
            "@type": "CreateAction",
            "name": "Retrieval through the BnF API gateway",
            "instrument": {"@id": "#gallica-sdk"},
            "object": _one_or_many([permalink(ark) for ark in documents]),
            "result": _one_or_many([record.path for record in records]),
            **({"startTime": times[0], "endTime": times[-1]} if times else {}),
        }
    )
    graph.extend(contextual)
    graph.append(
        {
            "@id": "#gallica-sdk",
            "@type": "SoftwareApplication",
            "name": "gallica-sdk",
            "version": __version__,
            "url": _PROJECT_URL,
        }
    )
    payload = {"@context": f"https://w3id.org/ro/crate/{RO_CRATE_VERSION}/context", "@graph": graph}
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"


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
    that applies to the corpus. ``author`` (a person) and ``publisher``
    (an organization) name who made the corpus; they are recorded only when given.
    """
    if not title.strip() or not description.strip() or not license_url.strip():
        raise ValueError("title, description and license_url must not be empty")
    root = Path(corpus)
    target = Path(destination)
    if target.exists():
        raise ExportError(f"{target} already exists")
    partial = target.with_name(f".{target.name}.partial")
    if partial.exists():
        shutil.rmtree(partial)
    today = datetime.now(UTC).date().isoformat()
    with _directory_lock(root):
        records = sorted(_load_journal(root / JOURNAL_NAME).values(), key=lambda r: r.path)
        if not records:
            raise ExportError(f"{root} has no stored artifact to export")
        try:
            data = partial / "data"
            data.mkdir(parents=True)
            entries: list[tuple[str, dict[str, str]]] = []
            for record in records:
                relative = _safe_relative(record.path)
                sums = _copy_checked(root / relative, data / relative, record)
                entries.append((f"data/{relative.as_posix()}", sums))
            journal = "".join(
                json.dumps(asdict(record), ensure_ascii=False, sort_keys=True) + "\n"
                for record in records
            ).encode("utf-8")
            entries.append((f"data/{JOURNAL_NAME}", _write_payload(data / JOURNAL_NAME, journal)))
            crate = _ro_crate(
                records,
                title=title,
                description=description,
                license_url=license_url,
                author=author,
                publisher=publisher,
                today=today,
            )
            entries.append(
                (
                    "data/ro-crate-metadata.json",
                    _write_payload(data / "ro-crate-metadata.json", crate),
                )
            )
            entries.sort()
            payload_bytes = sum(record.size for record in records)
            oxum_bytes = payload_bytes + len(journal) + len(crate)
            tags: list[tuple[str, dict[str, str]]] = []
            tag_files = {
                "bagit.txt": (
                    f"BagIt-Version: {BAGIT_VERSION}\nTag-File-Character-Encoding: UTF-8\n"
                ),
                "bag-info.txt": (
                    f"Bagging-Date: {today}\n"
                    f"Bag-Software-Agent: gallica-sdk/{__version__} <{_PROJECT_URL}>\n"
                    f"External-Description: {' '.join(title.split())}\n"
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
    return ExportReport(path=str(target), artifacts=len(records), payload_bytes=payload_bytes)
