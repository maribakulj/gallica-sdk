"""Corpus export as a BagIt bag holding an RO-Crate, checked by third-party validators."""

from __future__ import annotations

import csv
import errno
import hashlib
import io
import json
from pathlib import Path

import httpx
import pytest
from gateway_replay import Replay, WithoutOcr

from gallica import Gallica, Transport
from gallica.corpus import JOURNAL_NAME, corpus_status
from gallica.export import CSV_COLUMNS, CSV_NAME, ExportError, export_bag, export_csv

LICENSE = "http://rightsstatements.org/vocab/NoC-NC/1.0/"


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    client = httpx.Client(transport=httpx.MockTransport(Replay()))
    gallica = Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))
    root = tmp_path / "corpus"
    report = gallica.corpus(["bpt6k5738219s"]).fetch(root, text=True, alto=True, views=[10])
    assert [item.status for item in report] == ["success"]
    return root


def _export(corpus: Path, tmp_path: Path, name: str = "bag", **extra: str) -> Path:
    bag = tmp_path / name
    export_bag(
        corpus, bag, title="Plage d'Étretat", description="Essai", license_url=LICENSE, **extra
    )
    return bag


@pytest.mark.parametrize("spreadsheet_safe", [False, True])
def test_a_title_is_kept_as_given_unless_a_spreadsheet_reads_it(
    corpus: Path, tmp_path: Path, spreadsheet_safe: bool
) -> None:
    journal = corpus / JOURNAL_NAME
    metadata = corpus / "documents" / "bpt6k5738219s" / "metadata.json"
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    payload["fields"]["title"] = ['=HYPERLINK("http://example.org";"clic")']
    payload["fields"]["source"] = ["-1+1"]
    old = hashlib.sha256(metadata.read_bytes()).hexdigest()
    size = metadata.stat().st_size
    metadata.write_text(json.dumps(payload))
    text = journal.read_text(encoding="utf-8").replace(old, hashlib.sha256(metadata.read_bytes()).hexdigest())
    journal.write_text(text.replace(f'"size": {size}', f'"size": {metadata.stat().st_size}'))
    export_csv(corpus, tmp_path / "corpus.csv", spreadsheet_safe=spreadsheet_safe)
    rows = list(csv.DictReader(io.StringIO((tmp_path / "corpus.csv").read_text(encoding="utf-8"))))
    mark = "'" if spreadsheet_safe else ""
    assert {row["title"] for row in rows} == {mark + '=HYPERLINK("http://example.org";"clic")'}
    assert {row["dc_source"] for row in rows} == {mark + "-1+1"}


def test_bag_layout_and_crate(corpus: Path, tmp_path: Path) -> None:
    bag = _export(corpus, tmp_path, author="Équipe", publisher="Laboratoire")
    assert (
        bag / "bagit.txt"
    ).read_text(encoding="utf-8") == "BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n"
    payload = sorted(
        p.relative_to(bag).as_posix() for p in (bag / "data").rglob("*") if p.is_file()
    )
    assert payload == [
        "data/artifacts.csv",
        "data/artifacts.jsonl",
        "data/documents/bpt6k5738219s/metadata.json",
        "data/documents/bpt6k5738219s/oai_record.xml",
        "data/documents/bpt6k5738219s/pages/10/alto.received.xml",
        "data/documents/bpt6k5738219s/pages/10/alto.xml",
        "data/documents/bpt6k5738219s/pages/10/text.received.txt",
        "data/documents/bpt6k5738219s/pages/10/text.txt",
        "data/documents/bpt6k5738219s/pagination.xml",
        "data/ro-crate-metadata.json",
        "data/runs.jsonl",
    ]
    for name in (*payload[2:-2], payload[-1]):
        assert (bag / name).read_bytes() == (corpus / name.removeprefix("data/")).read_bytes()
    info = (bag / "bag-info.txt").read_text(encoding="utf-8")
    size = sum((bag / name).stat().st_size for name in payload)
    assert f"Payload-Oxum: {size}.{len(payload)}\n" in info
    assert "Internal-Sender-Description: Complete against plan " in info
    graph = {
        entity["@id"]: entity
        for entity in json.loads((bag / "data" / "ro-crate-metadata.json").read_text(encoding="utf-8"))["@graph"]
    }
    root = graph["./"]
    assert root["license"] == {"@id": LICENSE} and graph[LICENSE]["@type"] == "CreativeWork"
    assert root["about"] == {"@id": "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s"}
    alto = graph["documents/bpt6k5738219s/pages/10/alto.xml"]
    received = graph["documents/bpt6k5738219s/pages/10/alto.received.xml"]
    assert alto["isBasedOn"] == {"@id": received["@id"]}
    assert received["contentUrl"].endswith("RequestDigitalElement?O=bpt6k5738219s&E=ALTO&Deb=10")
    assert alto["encodingFormat"] == "application/xml"
    assert graph["documents/bpt6k5738219s/pages/10/text.txt"]["encodingFormat"] == "text/plain"
    assert graph["#author"]["@type"] == "Person" and graph["#publisher"]["@type"] == "Organization"
    journal = [json.loads(line) for line in (bag / "data" / JOURNAL_NAME).read_text(encoding="utf-8").splitlines()]
    assert [line["artifact"]["path"] for line in journal] == [
        "documents/bpt6k5738219s/metadata.json",
        "documents/bpt6k5738219s/pages/10/alto.xml",
        "documents/bpt6k5738219s/pages/10/text.txt",
        "documents/bpt6k5738219s/pagination.xml",
    ]
    (run,) = [entity for name, entity in graph.items() if name.startswith("#run-")]
    assert run["actionStatus"] == {"@id": "http://schema.org/CompletedActionStatus"}
    assert run["startTime"] <= run["endTime"] and len(run["result"]) == 4
    assert graph[run["instrument"]["@id"]]["version"]


def test_bagit_validates(corpus: Path, tmp_path: Path) -> None:
    bagit = pytest.importorskip("bagit")
    bag = bagit.Bag(str(_export(corpus, tmp_path)))
    bag.validate()
    assert set(bag.algorithms) == {"sha256", "sha512"}


def test_ro_crate_validates(corpus: Path, tmp_path: Path) -> None:
    pytest.importorskip("rocrate_validator")
    from rocrate_validator import models, services

    settings = models.ValidationSettings(
        rocrate_uri=str(_export(corpus, tmp_path) / "data"),
        profile_identifier="ro-crate-1.1",
        requirement_severity=models.Severity.REQUIRED,
        skip_availability_check=True,
    )
    result = services.validate(settings)
    assert [issue.message for issue in result.get_issues()] == []


def test_damaged_file_is_refused(corpus: Path, tmp_path: Path) -> None:
    text = corpus / "documents" / "bpt6k5738219s" / "pages" / "10" / "text.txt"
    text.write_bytes(text.read_bytes() + b"!")
    with pytest.raises(ExportError, match="differs from the journal"):
        _export(corpus, tmp_path)
    assert not (tmp_path / "bag").exists()
    assert not any(tmp_path.glob(".bag.partial"))


def test_missing_file_is_refused(corpus: Path, tmp_path: Path) -> None:
    (corpus / "documents" / "bpt6k5738219s" / "pagination.xml").unlink()
    with pytest.raises(ExportError, match="missing"):
        _export(corpus, tmp_path)


def test_unsafe_journal_path_is_refused(corpus: Path, tmp_path: Path) -> None:
    journal = corpus / JOURNAL_NAME
    lines = journal.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["artifact"]["path"] = "../outside.txt"
    journal.write_text("\n".join([json.dumps(first), *lines[1:]]) + "\n")
    with pytest.raises(ExportError, match="plain relative path"):
        _export(corpus, tmp_path)


def test_refusals(corpus: Path, tmp_path: Path) -> None:
    (tmp_path / "taken").mkdir()
    with pytest.raises(ExportError, match="already exists"):
        _export(corpus, tmp_path, "taken")
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / JOURNAL_NAME).write_bytes(b"")
    with pytest.raises(ExportError, match="no stored artifact"):
        export_bag(
            tmp_path / "empty", tmp_path / "out", title="t", description="d", license_url=LICENSE
        )
    with pytest.raises(ExportError, match="no stored artifact"):
        export_csv(tmp_path / "empty", tmp_path / "out.csv")
    with pytest.raises(ValueError, match="license_url"):
        export_bag(corpus, tmp_path / "out", title="t", description="d", license_url=" ")


def test_rights_and_source_of_each_document(corpus: Path, tmp_path: Path) -> None:
    bag = _export(corpus, tmp_path)
    graph = {
        entity["@id"]: entity
        for entity in json.loads((bag / "data" / "ro-crate-metadata.json").read_text(encoding="utf-8"))["@graph"]
    }
    document = graph["https://gallica.bnf.fr/ark:/12148/bpt6k5738219s"]
    assert document["name"].startswith("La plage d'Etretat")
    # The notice's words under Dublin Core terms: no legal statement is drawn from them.
    assert document["dcRights"] == ["domaine public [fre]", "public domain [eng]"]
    assert document["dcSource"][0].startswith("Bibliothèque nationale de France")
    assert "license" not in document and "copyrightNotice" not in document
    assert graph["artifacts.csv"]["encodingFormat"] == "text/csv"

    rows = list(csv.DictReader(io.StringIO((bag / "data" / "artifacts.csv").read_text(encoding="utf-8"))))
    assert tuple(rows[0]) == CSV_COLUMNS
    assert [row["kind"] for row in rows] == ["metadata", "alto", "text", "pagination"]
    alto = rows[1]
    assert (alto["view"], alto["width"], alto["dc_rights"]) == (
        "10",
        "",
        "domaine public [fre] | public domain [eng]",
    )
    assert alto["sha256"] == hashlib.sha256(
        (corpus / "documents/bpt6k5738219s/pages/10/alto.xml").read_bytes()
    ).hexdigest()
    assert alto["run_id"] and alto["version"] == "2018-04-26"


def test_export_csv_alone(corpus: Path, tmp_path: Path) -> None:
    table = tmp_path / "corpus.csv"
    report = export_csv(corpus, table)
    assert report.artifacts == 4 and report.path == str(table)
    bag = _export(corpus, tmp_path)
    assert table.read_bytes() == (bag / "data" / "artifacts.csv").read_bytes()
    with pytest.raises(ExportError, match="already exists"):
        export_csv(corpus, table)
    (corpus / "documents/bpt6k5738219s/pages/10/text.txt").write_text("autre", encoding="utf-8")
    with pytest.raises(ExportError, match="does not match"):
        export_csv(corpus, tmp_path / "other.csv")
    assert not (tmp_path / "other.csv").exists()


def test_export_never_creates_the_corpus_directory(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(ExportError, match="not a corpus directory"):
        export_csv(missing, tmp_path / "corpus.csv")
    with pytest.raises(ExportError, match="not a corpus directory"):
        _export(missing, tmp_path)
    assert not missing.exists()


def _with(tmp_path: Path, handler: object, arks: list[str], **options: object) -> Path:
    client = httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    transport = Transport(client=client, intervals={}, retries=0, sleeper=lambda _: None)
    root = tmp_path / "corpus"
    Gallica(transport=transport).corpus(arks).fetch(root, **options)  # type: ignore[arg-type]
    return root


def _graph(bag: Path) -> dict[str, dict[str, object]]:
    crate = json.loads((bag / "data" / "ro-crate-metadata.json").read_text(encoding="utf-8"))
    return {entity["@id"]: entity for entity in crate["@graph"]}


def test_the_bag_says_what_is_not_in_it(tmp_path: Path) -> None:
    replay = Replay()

    def handler(request: httpx.Request) -> httpx.Response:
        if "RequestDigitalElement" in request.url.path:
            return httpx.Response(503)
        return replay(request)

    root = _with(tmp_path, handler, ["bpt6k5738219s"], text=True, alto=True, views=[10, 99999])
    bag = tmp_path / "bag"
    report = export_bag(root, bag, title="t", description="d", license_url=LICENSE)
    assert (report.complete, report.failed, report.missing) == (False, 3, 0)
    assert report.without_rights_statement == 1
    info = (bag / "bag-info.txt").read_text(encoding="utf-8")
    assert "Internal-Sender-Description: Incomplete against plan " in info and "3 failed" in info
    # The payload stays a corpus directory: the same question has the same answer.
    assert corpus_status(bag / "data", verify=True) == corpus_status(root, verify=True)
    rows = list(csv.DictReader(io.StringIO((bag / "data" / CSV_NAME).read_text(encoding="utf-8"))))
    failed = [(row["kind"], row["view"]) for row in rows if row["outcome"] == "failed"]
    assert failed == [("alto", "10"), ("alto", "99999"), ("text", "99999")]
    assert "Incomplete" in str(_graph(bag)["#completeness"]["value"])


def test_absences_are_exported(tmp_path: Path) -> None:
    root = _with(tmp_path, WithoutOcr(), ["bpt6k5738219s"], alto=True, views=[10])
    report = export_csv(root, tmp_path / "corpus.csv")
    assert report.complete is True and report.failed == 0
    rows = list(csv.DictReader(io.StringIO((tmp_path / "corpus.csv").read_text(encoding="utf-8"))))
    (absent,) = [row for row in rows if row["outcome"] == "absent"]
    assert (absent["kind"], absent["error"], absent["path"]) == (
        "alto",
        "no-ocr: Pagination hasContent=false; notice nqamoyen=0; "  # noqa: ISC004
        "views 1, 187, 374: ALTO HTTP 500, no text",
        "",
    )


def test_rights_of_the_manifest(tmp_path: Path) -> None:
    ark = "bpt6k127780h"
    root = _with(tmp_path, Replay(), [ark], metadata=False, iiif_manifest=True)
    bag = tmp_path / "bag"
    report = export_bag(root, bag, title="t", description="d", license_url="https://example.org/l")
    assert report.without_rights_statement == 0
    graph = _graph(bag)
    document = graph[f"https://gallica.bnf.fr/ark:/12148/{ark}"]
    assert document["license"] == {"@id": LICENSE} and graph[LICENSE]["@type"] == "CreativeWork"
    assert "Bibliothèque nationale de France" in str(document["creditText"])
    (row,) = csv.DictReader(io.StringIO((bag / "data" / CSV_NAME).read_text(encoding="utf-8")))
    assert row["rights_uri"] == LICENSE and row["required_statement"] == document["creditText"]


def test_a_stored_copy_survives_a_later_failure(corpus: Path, tmp_path: Path) -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    transport = Transport(client=client, intervals={}, retries=0, sleeper=lambda _: None)
    Gallica(transport=transport).corpus(["bpt6k5738219s"]).fetch(corpus, resume=False)
    bag = _export(corpus, tmp_path)
    assert (bag / "data/documents/bpt6k5738219s/metadata.json").is_file()
    assert corpus_status(bag / "data").count("failed") == 1


def test_a_read_only_corpus_can_be_exported(
    corpus: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gallica.export._directory_lock", lambda root: _Refused())
    assert _export(corpus, tmp_path).is_dir()


class _Refused:
    def __enter__(self) -> None:
        raise PermissionError(errno.EACCES, "read-only")

    def __exit__(self, *_: object) -> None:
        raise AssertionError("never entered")


def test_a_file_refused_since_is_not_exported(corpus: Path, tmp_path: Path) -> None:
    path = "documents/bpt6k5738219s/pages/10/text.txt"
    with (corpus / JOURNAL_NAME).open("a", encoding="utf-8") as journal:
        journal.write(json.dumps({"event": "rejected", "ark": "bpt6k5738219s", "path": path}) + "\n")
    (text,) = [
        artifact
        for document in corpus_status(corpus).documents
        for artifact in document.artifacts
        if artifact.path == path
    ]
    assert text.state == "missing"
    bag = _export(corpus, tmp_path)
    assert not (bag / "data" / path).exists()
    assert "missing" in (bag / "bag-info.txt").read_text(encoding="utf-8")


def test_an_export_under_way_is_not_deleted(corpus: Path, tmp_path: Path) -> None:
    under_way = tmp_path / ".bag.partial"
    under_way.mkdir()
    (under_way / "kept").touch()
    with pytest.raises(ExportError, match="under way"):
        _export(corpus, tmp_path)
    assert (under_way / "kept").exists()
