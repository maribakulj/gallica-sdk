"""Corpus export as a BagIt bag holding an RO-Crate, checked by third-party validators."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, Transport
from gallica.corpus import JOURNAL_NAME
from gallica.export import CSV_COLUMNS, ExportError, export_bag, export_csv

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


def test_a_title_is_never_a_formula(corpus: Path, tmp_path: Path) -> None:
    journal = corpus / JOURNAL_NAME
    metadata = corpus / "documents" / "bpt6k5738219s" / "metadata.json"
    payload = json.loads(metadata.read_text())
    payload["fields"]["title"] = ['=HYPERLINK("http://example.org";"clic")']
    payload["fields"]["source"] = ["-1+1"]
    old = hashlib.sha256(metadata.read_bytes()).hexdigest()
    size = metadata.stat().st_size
    metadata.write_text(json.dumps(payload))
    text = journal.read_text().replace(old, hashlib.sha256(metadata.read_bytes()).hexdigest())
    journal.write_text(text.replace(f'"size": {size}', f'"size": {metadata.stat().st_size}'))
    export_csv(corpus, tmp_path / "corpus.csv")
    rows = list(csv.DictReader(io.StringIO((tmp_path / "corpus.csv").read_text())))
    assert {row["title"] for row in rows} == {'\'=HYPERLINK("http://example.org";"clic")'}
    assert {row["source"] for row in rows} == {"'-1+1"}


def test_bag_layout_and_crate(corpus: Path, tmp_path: Path) -> None:
    bag = _export(corpus, tmp_path, author="Équipe", publisher="Laboratoire")
    assert (
        bag / "bagit.txt"
    ).read_text() == "BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n"
    payload = sorted(
        p.relative_to(bag).as_posix() for p in (bag / "data").rglob("*") if p.is_file()
    )
    assert payload == [
        "data/artifacts.csv",
        "data/artifacts.jsonl",
        "data/documents/bpt6k5738219s/metadata.json",
        "data/documents/bpt6k5738219s/pages/10/alto.xml",
        "data/documents/bpt6k5738219s/pages/10/text.txt",
        "data/documents/bpt6k5738219s/pagination.xml",
        "data/ro-crate-metadata.json",
    ]
    for name in payload[2:-1]:
        assert (bag / name).read_bytes() == (corpus / name.removeprefix("data/")).read_bytes()
    info = (bag / "bag-info.txt").read_text()
    size = sum((bag / name).stat().st_size for name in payload)
    assert f"Payload-Oxum: {size}.7\n" in info
    graph = {
        entity["@id"]: entity
        for entity in json.loads((bag / "data" / "ro-crate-metadata.json").read_text())["@graph"]
    }
    root = graph["./"]
    assert root["license"] == {"@id": LICENSE} and graph[LICENSE]["@type"] == "CreativeWork"
    assert root["about"] == {"@id": "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s"}
    alto = graph["documents/bpt6k5738219s/pages/10/alto.xml"]
    assert alto["contentUrl"].endswith("RequestDigitalElement?O=bpt6k5738219s&E=ALTO&Deb=10")
    assert alto["encodingFormat"] == "application/xml"
    assert graph["documents/bpt6k5738219s/pages/10/text.txt"]["encodingFormat"] == "text/plain"
    assert graph["#author"]["@type"] == "Person" and graph["#publisher"]["@type"] == "Organization"
    journal = [json.loads(line) for line in (bag / "data" / JOURNAL_NAME).read_text().splitlines()]
    assert [line["path"] for line in journal] == [
        name.removeprefix("data/") for name in payload[2:-1]
    ]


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
    lines = journal.read_text().splitlines()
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
        for entity in json.loads((bag / "data" / "ro-crate-metadata.json").read_text())["@graph"]
    }
    document = graph["https://gallica.bnf.fr/ark:/12148/bpt6k5738219s"]
    assert document["name"].startswith("La plage d'Etretat")
    assert document["copyrightNotice"] == "domaine public | public domain"
    assert document["creditText"].startswith("Bibliothèque nationale de France")
    assert graph["artifacts.csv"]["encodingFormat"] == "text/csv"

    rows = list(csv.DictReader(io.StringIO((bag / "data" / "artifacts.csv").read_text())))
    assert tuple(rows[0]) == CSV_COLUMNS
    assert [row["kind"] for row in rows] == ["metadata", "alto", "text", "pagination"]
    alto = rows[1]
    assert (alto["view"], alto["width"], alto["rights"]) == ("10", "", "domaine public | public domain")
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
