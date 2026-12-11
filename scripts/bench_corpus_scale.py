"""Scale benchmark of a corpus (roadmap § 6: one million artifacts resumed without network
in less than 500 MB of memory; status and exports within the same memory).

    python scripts/bench_corpus_scale.py generate DIR --documents 20000 --views 48
    python scripts/bench_corpus_scale.py resume DIR --documents 20000 --views 48 \
        --max-cpu-seconds 400 --max-rss-mb 500
    python scripts/bench_corpus_scale.py status DIR --max-rss-mb 500
    python scripts/bench_corpus_scale.py export-csv DIR --max-rss-mb 500
    python scripts/bench_corpus_scale.py export DIR --max-rss-mb 500

``generate`` writes a synthetic corpus exactly as ``Corpus.fetch`` would have left it
(files, journal with the fingerprints the SDK computes) without any request: each
document has metadata, a pagination of ``views`` views and the text of every view,
so ``documents * (views + 2)`` artifacts, each valid for the SDK's validators (resume
checks them again). ``resume`` runs in its own process, so its
peak memory is its own: it calls ``Corpus.fetch_iter`` over the whole corpus with a
transport that fails on any request, checks that every artifact was reused, and
prints a JSON line with the duration, the processor time and the peak resident memory.
The limit is on the processor time, which depends on the SDK: the duration is mostly the
wait for the disk and varies more than fourfold between machines. The other steps read
the corpus after a ``resume``, which records the plan: ``status`` compares it with the
files, ``export-csv`` and ``export`` (a bag, so a second copy) write beside the corpus.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from dataclasses import asdict
from pathlib import Path

import httpx

from gallica import Gallica, Transport
from gallica.corpus import JOURNAL_NAME, Corpus, _relative_path
from gallica.export import export_bag, export_csv
from gallica.identity import IdentityEvidence, IdentityStatus
from gallica.ids import noid_check_character
from gallica.parsing import parse_oai_record
from gallica.received import Fetched


def _arks(count: int) -> list[str]:
    names = (f"bpt6k{number:07d}" for number in range(count))
    return [name + noid_check_character(name) for name in names]


def _pagination(views: int) -> bytes:
    pages = "".join(
        f"<page><numero>{view}</numero><ordre>{view}</ordre><pagination_type>A</pagination_type>"
        "<image_width>1000</image_width><image_height>1500</image_height></page>"
        for view in range(1, views + 1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><livre><structure><hasToc>false</hasToc>'
        f"<hasContent>true</hasContent><nbVueImages>{views}</nbVueImages></structure>"
        f"<pages>{pages}</pages></livre>"
    ).encode()


def _notice(ark: str) -> bytes:
    """A valid OAIRecord response."""
    return (
        "<results><notice><record><header>"
        f"<identifier>oai:bnf.fr:gallica/ark:/12148/{ark}</identifier>"
        "<datestamp>2018-04-26</datestamp></header><metadata>"
        '<oai_dc:dc xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>"
        "</oai_dc:dc></metadata></record></notice></results>"
    ).encode()


def _fetched(content: bytes) -> Fetched[None]:
    return Fetched(
        value=None,
        content=content,
        url="https://openapi.bnf.fr/bench",
        retrieved_at="2026-01-01T00:00:00Z",
        headers={},
        identity=IdentityEvidence(IdentityStatus.UNVERIFIABLE),
        transformation="bench",
    )


def _offline_gallica() -> Gallica:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(refuse))
    return Gallica(transport=Transport(client=client, intervals={}))


def generate(root: Path, documents: int, views: int) -> None:
    corpus = Corpus(_offline_gallica(), _arks(documents))
    pagination = _pagination(views)
    with (root / JOURNAL_NAME).open("w", encoding="utf-8") as journal:
        root.mkdir(parents=True, exist_ok=True)
        for ark in corpus.arks:
            notice = _notice(ark)
            metadata = Corpus._metadata_json(parse_oai_record(notice, ark=ark))
            # Request, artifact, response as received.
            stored = [
                (
                    corpus._request(root, _relative_path(ark, "metadata"), ark=ark, kind="metadata"),
                    metadata,
                    notice,
                ),
                (
                    corpus._request(
                        root, _relative_path(ark, "pagination"), ark=ark, kind="pagination"
                    ),
                    pagination,
                    pagination,
                ),
            ]
            stored += [
                (
                    corpus._page_request(root, ark, "text", view, 1000),
                    f"vue {view}".encode(),
                    f"vue {view}<br/>".encode(),
                )
                for view in range(1, views + 1)
            ]
            for request, content, received in stored:
                record = Corpus._record(
                    request, content, _fetched(received), run_id="bench", version="2018-04-26"
                )
                request.path.parent.mkdir(parents=True, exist_ok=True)
                request.path.write_bytes(content)
                (root / str(record.received_path)).write_bytes(received)
                line = {"event": "stored", "ark": ark, "artifact": asdict(record)}
                journal.write(json.dumps(line, sort_keys=True) + "\n")


def resume(root: Path, documents: int, views: int) -> int:
    corpus = Corpus(_offline_gallica(), _arks(documents))
    reused = 0
    for item in corpus.fetch_iter(root, text=True, views="all"):
        if item.status != "skipped" or len(item.artifacts) != views + 2:
            raise AssertionError(f"{item.ark}: {item.status}, {len(item.artifacts)} artifacts")
        reused += len(item.artifacts)
    return reused


def status(root: Path, documents: int, views: int) -> int:
    walk = Corpus.status_iter(root)
    for _ in walk:
        pass
    if not walk.complete:
        raise AssertionError(f"incomplete: {walk.counts}")
    return sum(walk.counts.values())


def csv_table(root: Path, documents: int, views: int) -> int:
    return export_csv(root, root.with_name(f"{root.name}.csv")).artifacts


def bag(root: Path, documents: int, views: int) -> int:
    return export_bag(
        root,
        root.with_name(f"{root.name}-bag"),
        title="Banc",
        description="Corpus synthétique",
        license_url="https://example.org/licence",
    ).artifacts


STEPS = {"resume": resume, "status": status, "export-csv": csv_table, "export": bag}


def measure(step: str, root: Path, documents: int, views: int) -> dict[str, object]:
    started, cpu_started = time.monotonic(), time.process_time()
    artifacts = STEPS[step](root, documents, views)
    if artifacts != documents * (views + 2):
        raise AssertionError(f"{step}: {artifacts} artifacts")
    seconds = time.monotonic() - started
    cpu_seconds = time.process_time() - cpu_started
    # ru_maxrss is in kilobytes on Linux, in bytes on macOS.
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / 2**20 if sys.platform == "darwin" else peak / 2**10
    return {
        "step": step,
        "artifacts": artifacts,
        "seconds": round(seconds, 1),
        "cpu_seconds": round(cpu_seconds, 1),
        "max_rss_mb": round(peak_mb, 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["generate", *STEPS])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--documents", type=int, default=20_000)
    parser.add_argument("--views", type=int, default=48)
    parser.add_argument("--max-cpu-seconds", type=float)
    parser.add_argument("--max-rss-mb", type=float)
    args = parser.parse_args()
    if args.step == "generate":
        if args.directory.exists():
            parser.error(f"{args.directory} already exists")
        args.directory.mkdir(parents=True)
        generate(args.directory, args.documents, args.views)
        return 0
    result = measure(args.step, args.directory, args.documents, args.views)
    print(json.dumps(result))
    cpu_limit = args.max_cpu_seconds
    too_slow = cpu_limit is not None and float(str(result["cpu_seconds"])) > cpu_limit
    too_big = args.max_rss_mb is not None and float(str(result["max_rss_mb"])) > args.max_rss_mb
    return 1 if too_slow or too_big else 0


if __name__ == "__main__":
    raise SystemExit(main())
