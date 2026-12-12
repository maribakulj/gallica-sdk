from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import TypeVar

import httpx
import pytest
from fake_alto import alto as fake_alto
from fake_images import jpeg

from gallica import AltoPage, Gallica, Transport
from gallica.corpus import JOURNAL_NAME, MANIFEST_NAME, Corpus, CorpusLockedError, _directory_lock
from gallica.exceptions import GallicaNotFoundError, GallicaResponseError, GallicaServerError
from gallica.formats.alto import read_alto
from gallica.identity import IdentityEvidence, IdentityStatus
from gallica.models import DocumentMetadata, Pagination
from gallica.parsing import parse_oai_record, parse_pagination
from gallica.received import Fetched, now
from gallica.routes import Routes

T = TypeVar("T")

PAGINATION_XML = (
    '<?xml version="1.0" encoding="UTF-8"?><livre><structure><nbVueImages>3</nbVueImages>'
    "</structure><pages>"
    + "".join(f"<page><numero>{n}</numero><ordre>{n}</ordre></page>" for n in (1, 2, 3))
    + "</pages></livre>"
)


def oai_record(ark: str, datestamp: str = "2018-04-26") -> str:
    """A valid OAIRecord response for ``ark`` (shape of tests/fixtures/gateway/oairecord.xml)."""
    return (
        "<results><notice><record><header>"
        f"<identifier>oai:bnf.fr:gallica/ark:/12148/{ark}</identifier>"
        f"<datestamp>{datestamp}</datestamp></header><metadata>"
        '<oai_dc:dc xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier>"
        f"<dc:title>Titre {ark}</dc:title></oai_dc:dc></metadata></record></notice></results>"
    )


def image_bytes(view: int, width: int) -> bytes:
    """A JPEG whose header is unique to the view and the width."""
    return jpeg(width, 1000 + view)


class Crash(Exception):
    """Stands for an interruption that is not a service error."""


class FakePage:
    def __init__(self, document: FakeDocument, number: int) -> None:
        self.document = document
        self.number = number

    def fetch_text(self) -> Fetched[str]:
        text = f"Texte de la vue {self.number}"
        return self.document.serve(f"text:{self.number}", text, f"{text}<br/>".encode())

    def _request_alto(self) -> Fetched[AltoPage]:
        content = fake_alto(self.number)
        return self.document.serve(f"alto:{self.number}", read_alto(content), content)

    def fetch_image(self, *, width: int = 1000, fmt: str = "jpg") -> Fetched[bytes]:
        content = image_bytes(self.number, width)
        return self.document.serve(f"image:{self.number}:{width}", content, content)


class FakeDocument:
    def __init__(self, gallica: FakeGallica, ark: str) -> None:
        self.gallica = gallica
        self.ark = ark

    def serve(self, what: str, value: T, content: bytes) -> Fetched[T]:
        key = f"{self.ark}:{what}"
        self.gallica.calls.append(key)
        failure = self.gallica.failures.get(key)
        if failure is not None:
            raise failure
        return Fetched(
            value=value,
            content=content,
            url=f"https://openapi.bnf.fr/{key}",
            retrieved_at=now(),
            headers={},
            identity=IdentityEvidence(IdentityStatus.UNVERIFIABLE),
            transformation="plain-text" if what.startswith("text") else None,
        )

    def fetch_metadata(self) -> Fetched[DocumentMetadata]:
        xml = oai_record(self.ark, self.gallica.datestamp)
        return self.serve("metadata", parse_oai_record(xml, ark=self.ark), xml.encode())

    def fetch_iiif_manifest(self) -> Fetched[None]:
        manifest = {
            "@context": "http://iiif.io/api/presentation/3/context.json",
            "id": f"https://openapi.bnf.fr/ark:/12148/{self.ark}/manifest.json",
            "type": "Manifest",
            "items": [],
        }
        return self.serve("iiif-manifest", None, json.dumps(manifest).encode())

    def fetch_pagination(self) -> Fetched[Pagination]:
        return self.serve(
            "pagination", parse_pagination(PAGINATION_XML), PAGINATION_XML.encode()
        )

    def page(self, number: int) -> FakePage:
        return FakePage(self, number)


class FakeGallica:
    routes = Routes()
    strict = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.failures: dict[str, BaseException] = {}
        self.datestamp = "2018-04-26"

    def document(self, ark: str) -> FakeDocument:
        return FakeDocument(self, ark)

    def _policy(self) -> dict[str, object]:
        return {"intervals": {}}


def _corpus(gallica: FakeGallica, *arks: str) -> Corpus:
    return Corpus(gallica, arks)  # type: ignore[arg-type]


def _journal(root: Path) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for line in (root / JOURNAL_NAME).read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def test_arks_are_normalized_and_deduplicated() -> None:
    corpus = _corpus(FakeGallica(), "ark:/12148/bpt6k1", "bpt6k1", "bpt6k2")
    assert corpus.arks == ("bpt6k1", "bpt6k2")
    assert len(corpus) == 2


def test_fetch_writes_files_journal_and_manifest(tmp_path: Path) -> None:
    report = _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path, text=True, alto=True, views=[2])

    item = report.items[0]
    document = tmp_path / "documents" / "bpt6k1"
    assert item.status == "success"
    assert json.loads((document / "metadata.json").read_text(encoding="utf-8"))["fields"] == {
        "identifier": ["https://gallica.bnf.fr/ark:/12148/bpt6k1"],
        "title": ["Titre bpt6k1"],
    }
    assert (document / "pages" / "2" / "text.txt").read_text(encoding="utf-8") == "Texte de la vue 2"
    assert (document / "pages" / "2" / "alto.xml").read_bytes() == fake_alto(2)
    assert item.text_paths == (str(document / "pages" / "2" / "text.txt"),)
    assert [event["event"] for event in _journal(tmp_path)] == ["stored"] * 4
    summary = json.loads((tmp_path / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert summary["text_paths"] == ["documents/bpt6k1/pages/2/text.txt"]
    assert summary["metadata_path"] == "documents/bpt6k1/metadata.json"
    assert summary["_manifest_version"] == 5
    assert summary["status"] == "success"
    assert report.journal_path == str(tmp_path / JOURNAL_NAME)
    # Every line of the run carries its identifiers.
    assert report.run_id and report.plan_id
    assert (summary["run_id"], summary["plan_id"]) == (report.run_id, report.plan_id)
    assert {event["artifact"]["run_id"] for event in _journal(tmp_path)} == {report.run_id}


def test_records_describe_provenance(tmp_path: Path) -> None:
    report = _corpus(FakeGallica(), "bpt6k1").fetch(
        tmp_path, metadata=False, text=True, images=True, views=[3], image_width=600
    )

    _pagination, text, image = report.items[0].artifacts
    assert text.source_url == "https://openapi.bnf.fr/bpt6k1:text:3"
    assert text.media_type == "text/plain; charset=utf-8"
    assert image.media_type == "image/jpeg"
    assert image.retrieved_at.endswith("Z")
    assert image.ark == "bpt6k1"
    assert image.size == len(image_bytes(3, 600))


def test_recorded_source_urls_are_the_urls_actually_requested(tmp_path: Path) -> None:
    requested: list[str] = []
    bodies = {
        "OAIRecord": (
            (
                b'<results xmlns:dc="http://purl.org/dc/elements/1.1/" '
                b'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"><oai_dc:dc>'
                b"<dc:title>T</dc:title></oai_dc:dc></results>"
            ),
            "text/xml",
        ),
        "Pagination": (PAGINATION_XML.encode(), "text/xml"),
        "texteBrut": (b"ligne<br/>", "text/plain"),
        "RequestDigitalElement": (fake_alto(1), "text/xml"),
        "default.jpg": (jpeg(300, 450), "image/jpeg"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        for marker, (content, media_type) in bodies.items():
            if marker in request.url.path:
                if marker == "RequestDigitalElement":
                    content = fake_alto(int(request.url.params["Deb"]))
                return httpx.Response(200, content=content, headers={"Content-Type": media_type})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))
    report = gallica.corpus(["bpt6k1"]).fetch(
        tmp_path, text=True, alto=True, images=True, views="all", image_width=300
    )

    assert report.items[0].status == "success", report.items[0].error
    assert [record.source_url for record in report.items[0].artifacts] == requested


def test_views_all_reads_the_pagination_once_and_stores_it(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")

    first = corpus.fetch(tmp_path, metadata=False, text=True, views="all")
    second = corpus.fetch(tmp_path, metadata=False, text=True, views="all")

    assert len(first.items[0].text_paths) == 3
    assert (tmp_path / "documents" / "bpt6k1" / "pagination.xml").is_file()
    assert gallica.calls.count("bpt6k1:pagination") == 1
    assert second.items[0].status == "skipped"


def test_page_artifacts_need_views(tmp_path: Path) -> None:
    corpus = _corpus(FakeGallica(), "bpt6k1")
    with pytest.raises(ValueError, match="views"):
        corpus.fetch(tmp_path, text=True)
    with pytest.raises(ValueError, match="views"):
        corpus.fetch(tmp_path, alto=True, views="some")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one"):
        corpus.fetch(tmp_path, metadata=False)


def test_resume_reuses_verified_files_without_requests(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1", "bpt6k2")
    corpus.fetch(tmp_path, text=True, views=[1])
    gallica.calls.clear()

    report = corpus.fetch(tmp_path, text=True, views=[1])

    assert gallica.calls == []
    assert [item.status for item in report] == ["skipped", "skipped"]
    assert [record.kind for record in report.items[0].artifacts] == ["metadata", "pagination", "text"]


def test_resume_refetches_missing_and_corrupted_files(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path, text=True, views=[1, 2])
    document = tmp_path / "documents" / "bpt6k1"
    (document / "metadata.json").unlink()
    (document / "pages" / "1" / "text.txt").write_text("Texte de la vue X", encoding="utf-8")
    gallica.calls.clear()

    report = corpus.fetch(tmp_path, text=True, views=[1, 2])

    assert gallica.calls == ["bpt6k1:metadata", "bpt6k1:text:1"]
    assert report.items[0].status == "success"
    assert (document / "pages" / "1" / "text.txt").read_text(encoding="utf-8") == "Texte de la vue 1"


def test_without_resume_everything_is_fetched_again(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path)
    corpus.fetch(tmp_path, resume=False)
    assert gallica.calls == ["bpt6k1:metadata", "bpt6k1:metadata"]


def test_interrupted_run_keeps_every_artifact_stored_before_the_interruption(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:alto:2"] = Crash("power cut")
    corpus = _corpus(gallica, "bpt6k1")

    with pytest.raises(Crash):
        corpus.fetch(tmp_path, alto=True, views=[1, 2, 3])

    stored = [event["artifact"]["path"] for event in _journal(tmp_path)]  # type: ignore[index]
    assert stored == [
        "documents/bpt6k1/metadata.json",
        "documents/bpt6k1/pagination.xml",
        "documents/bpt6k1/pages/1/alto.xml",
    ]
    assert not (tmp_path / MANIFEST_NAME).exists()  # bpt6k1 never finished
    assert not list(tmp_path.rglob("*.tmp"))

    del gallica.failures["bpt6k1:alto:2"]
    gallica.calls.clear()
    report = corpus.fetch(tmp_path, alto=True, views=[1, 2, 3])

    assert gallica.calls == ["bpt6k1:alto:2", "bpt6k1:alto:3"]
    assert report.items[0].status == "success"


def test_torn_last_journal_line_is_ignored_and_isolated(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path, text=True, views=[1])
    with (tmp_path / JOURNAL_NAME).open("ab") as stream:
        stream.write(b'{"event": "stored", "artifact": {"path": "documents/bpt6k1/pa')
    gallica.calls.clear()

    report = corpus.fetch(tmp_path, text=True, views=[1, 2])

    assert gallica.calls == ["bpt6k1:text:2"]
    assert report.items[0].status == "success"
    events = _journal(tmp_path)  # the torn line itself is skipped
    assert events[-1]["artifact"]["path"] == "documents/bpt6k1/pages/2/text.txt"  # type: ignore[index]


def test_image_widths_are_kept_side_by_side(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")

    corpus.fetch(tmp_path, metadata=False, images=True, views=[1], image_width=500)
    corpus.fetch(tmp_path, metadata=False, images=True, views=[1], image_width=1200)
    gallica.calls.clear()
    again = corpus.fetch(tmp_path, metadata=False, images=True, views=[1], image_width=500)

    page = tmp_path / "documents" / "bpt6k1" / "pages" / "1"
    assert (page / "image-500.jpg").read_bytes() == image_bytes(1, 500)
    assert (page / "image-1200.jpg").read_bytes() == image_bytes(1, 1200)
    assert gallica.calls == []
    assert again.items[0].status == "skipped"


def test_one_failed_artifact_does_not_hide_the_others(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:metadata"] = GallicaResponseError("metadata unavailable")
    gallica.failures["bpt6k1:image:2:1000"] = GallicaServerError(
        "busy", status_code=503, url="https://openapi.bnf.fr/x"
    )
    gallica.failures["bpt6k2:alto:1"] = GallicaNotFoundError(
        "absent", status_code=404, url="https://openapi.bnf.fr/y"
    )

    report = _corpus(gallica, "bpt6k1", "bpt6k2").fetch(
        tmp_path, alto=True, images=True, views=[1, 2]
    )

    first, second = report.items
    assert first.status == second.status == "error"
    assert len(first.alto_paths) == 2 and len(first.image_paths) == 1
    assert [(f.kind, f.retryable, f.status_code) for f in first.failure_details] == [
        ("metadata", False, None),
        ("image", True, 503),
    ]
    assert report.retryable == (first,)
    assert second.metadata_path is not None
    failed = [event for event in _journal(tmp_path) if event["event"] == "failed"]
    assert len(failed) == 3


def test_resume_retries_only_failed_artifacts(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:text:2"] = GallicaServerError("busy", status_code=503, url="u")
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path, text=True, views=[1, 2])
    gallica.failures.clear()
    gallica.calls.clear()

    report = corpus.fetch(tmp_path, text=True, views=[1, 2])

    assert gallica.calls == ["bpt6k1:text:2"]
    assert report.items[0].status == "success"


def test_programming_errors_propagate(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:metadata"] = TypeError("bug")
    with pytest.raises(TypeError):
        _corpus(gallica, "bpt6k1").fetch(tmp_path)


def test_a_second_writer_is_refused(tmp_path: Path) -> None:
    with _directory_lock(tmp_path), pytest.raises(CorpusLockedError):
        _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path)
    assert _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path).items[0].status == "success"


def test_records_from_an_older_layout_are_not_trusted(tmp_path: Path) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path)
    old = _journal(tmp_path)[0]
    del old["artifact"]["source_url"]  # type: ignore[attr-defined]
    (tmp_path / JOURNAL_NAME).write_text(json.dumps(old) + "\n", encoding="utf-8")
    gallica.calls.clear()

    corpus.fetch(tmp_path)

    assert gallica.calls == ["bpt6k1:metadata"]


@pytest.mark.parametrize(
    ("field", "value"),
    [("parameters", {"view": 9}), ("ark", "bpt6k9"), ("kind", "alto"), ("fingerprint", "0" * 64)],
)
def test_a_journal_record_that_does_not_match_the_request_is_not_trusted(
    tmp_path: Path, field: str, value: object
) -> None:
    gallica = FakeGallica()
    corpus = _corpus(gallica, "bpt6k1")
    corpus.fetch(tmp_path, metadata=False, text=True, views=[1])
    records = _journal(tmp_path)
    for record in records:
        if record["artifact"]["kind"] == "text":  # type: ignore[index]
            record["artifact"][field] = value  # type: ignore[index]
    lines = "".join(json.dumps(record) + "\n" for record in records)
    (tmp_path / JOURNAL_NAME).write_text(lines, encoding="utf-8")
    gallica.calls.clear()

    corpus.fetch(tmp_path, metadata=False, text=True, views=[1])

    assert gallica.calls == ["bpt6k1:text:1"]


def test_a_failed_write_leaves_neither_file_nor_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(source: object, target: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("gallica.corpus.os.replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path)

    assert not (tmp_path / "documents" / "bpt6k1" / "metadata.json").exists()
    assert not list(tmp_path.rglob("*.tmp"))
    assert not (tmp_path / JOURNAL_NAME).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_files_follow_the_process_umask(tmp_path: Path) -> None:
    previous = os.umask(0o022)
    try:
        _corpus(FakeGallica(), "bpt6k1").fetch(tmp_path)
    finally:
        os.umask(previous)
    mode = (tmp_path / "documents" / "bpt6k1" / "metadata.json").stat().st_mode & 0o777
    assert mode == 0o644


def test_manifest_lines_are_written_per_document(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k2:metadata"] = Crash("stop")
    with pytest.raises(Crash):
        _corpus(gallica, "bpt6k1", "bpt6k2").fetch(tmp_path)

    lines = (tmp_path / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["ark"] for line in lines] == ["bpt6k1"]


def test_views_beyond_the_pagination_fail_without_a_request(tmp_path: Path) -> None:
    gallica = FakeGallica()
    report = _corpus(gallica, "bpt6k1").fetch(
        tmp_path, metadata=False, text=True, alto=True, views=[2, 9]
    )

    item = report.items[0]
    assert item.status == "error"
    assert item.text_paths == (str(tmp_path / "documents" / "bpt6k1" / "pages" / "2" / "text.txt"),)
    assert [(f.kind, f.parameters, f.error_type, f.retryable) for f in item.failure_details] == [
        ("text", {"view": 9}, "ViewNotFound", False),
        ("alto", {"view": 9}, "ViewNotFound", False),
    ]
    assert "9" not in " ".join(call for call in gallica.calls if ":text:" in call or ":alto:" in call)
    assert not (tmp_path / "documents" / "bpt6k1" / "pages" / "9").exists()


def test_output_and_arks_are_checked(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="output"):
        _corpus(FakeGallica(), "bpt6k1").fetch("")
    with pytest.raises(TypeError, match="single string"):
        Corpus(FakeGallica(), "bpt6k1")  # type: ignore[arg-type]


def test_a_failed_pagination_skips_the_pages_until_resume(tmp_path: Path) -> None:
    gallica = FakeGallica()
    gallica.failures["bpt6k1:pagination"] = GallicaServerError(
        "down", status_code=503, url="https://openapi.bnf.fr/x"
    )
    corpus = _corpus(gallica, "bpt6k1")

    first = corpus.fetch(tmp_path, metadata=False, text=True, views=[1, 2])

    assert [(f.kind, f.retryable) for f in first.items[0].failure_details] == [("pagination", True)]
    assert not any(":text:" in call for call in gallica.calls)

    del gallica.failures["bpt6k1:pagination"]
    second = corpus.fetch(tmp_path, metadata=False, text=True, views=[1, 2])

    assert second.items[0].status == "success"
    assert len(second.items[0].text_paths) == 2


@pytest.mark.parametrize("output", [".", "corpus", "./a/../corpus"])
def test_manifest_paths_are_relative_to_the_corpus(
    output: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Path("a").mkdir()
    Corpus(FakeGallica(), ("bpt6k1",)).fetch(output, text=True, views=[1])  # type: ignore[arg-type]
    (line,) = (Path(output) / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    manifest = json.loads(line)
    assert manifest["metadata_path"] == "documents/bpt6k1/metadata.json"
    assert manifest["text_paths"] == ["documents/bpt6k1/pages/1/text.txt"]
