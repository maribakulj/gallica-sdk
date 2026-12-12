"""Reuse only what is still valid and fresh, and say whether a document's artifacts
show one state of it (roadmap F4, F5)."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fake_alto import alto as fake_alto
from test_corpus import FakeGallica, _corpus, _journal, image_bytes, oai_record

from gallica.corpus import JOURNAL_NAME, corpus_status, revalidate_content, temporal_status

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"


def _requests(gallica: FakeGallica) -> list[str]:
    calls = list(gallica.calls)
    gallica.calls.clear()
    return calls


def test_revalidate_content_per_kind() -> None:
    metadata = oai_record("bpt6k1").encode()
    assert revalidate_content("metadata", metadata, "bpt6k1") is None
    assert revalidate_content("metadata", b"{}", "bpt6k1") is not None
    other = oai_record("bpt6k2").encode()
    assert str(revalidate_content("metadata", other, "bpt6k1")).startswith("GallicaIdentityError")
    # Strict mode applies on receipt: a notice that names nothing stays reusable.
    anonymous = oai_record("bpt6k1").replace("<identifier>oai:bnf.fr:gallica/ark:/12148/bpt6k1</identifier>", "")
    anonymous = anonymous.replace("<dc:identifier>https://gallica.bnf.fr/ark:/12148/bpt6k1</dc:identifier>", "")
    assert revalidate_content("metadata", anonymous.encode(), "bpt6k1") is None
    # The header is read again as on receipt: it names another document.
    header = oai_record("bpt6k1").replace("ark:/12148/bpt6k1</identifier>", "ark:/12148/bpt6k2</identifier>", 1)
    assert revalidate_content("metadata", header.encode(), "bpt6k1") == (
        "it names another document or view (header/identifier=bpt6k2, dc:identifier=bpt6k1)"
    )
    assert revalidate_content("text", "é".encode(), "bpt6k1") is None
    assert revalidate_content("text", b"\xff\xfe", "bpt6k1") is not None
    assert revalidate_content("alto", fake_alto(2), "bpt6k1", 2) is None
    assert revalidate_content("alto", fake_alto(3), "bpt6k1", 2) == (
        "it names another document or view (fileName=00000003.tif, Page/@ID=PAG_00000003)"
    )
    assert revalidate_content("alto", b"<alto/>", "bpt6k1", 2) is not None
    assert revalidate_content("image", image_bytes(1, 500), "bpt6k1", 1) is None
    assert revalidate_content("image", image_bytes(1, 500)[:-2], "bpt6k1", 1) is not None
    pagination = b"<livre><structure><nbVueImages>1</nbVueImages><idUPN>bpt6k2</idUPN></structure>"
    pagination += b"<pages><page><ordre>1</ordre></page></pages></livre>"
    assert revalidate_content("pagination", pagination, "bpt6k1") == (
        "it names another document or view (idUPN=bpt6k2)"
    )
    assert revalidate_content("pagination", pagination, "bpt6k2") is None
    manifest = (FIXTURES / "iiif_manifest.json").read_bytes()
    assert revalidate_content("iiif-manifest", manifest, "btv1b8427279v") is None
    assert "btv1b8427279v" in str(revalidate_content("iiif-manifest", manifest, "bpt6k1"))
    assert revalidate_content("iiif-manifest", b"[]", "bpt6k1") is not None
    # Validated as on receipt: its type, its items, and the ARK of every canvas.
    assert revalidate_content("iiif-manifest", manifest.replace(b'"Manifest"', b'"Thing"', 1), "btv1b8427279v")
    canvas = json.loads(manifest)
    canvas["items"][0]["id"] = canvas["items"][0]["id"].replace("btv1b8427279v", "bpt6k2")
    assert revalidate_content("iiif-manifest", json.dumps(canvas).encode(), "btv1b8427279v") == (
        "it names another document or view (id=ark:/12148/btv1b8427279v, canvas=bpt6k2)"
    )


def test_a_stored_file_the_validators_now_refuse_is_fetched_again(tmp_path: Path) -> None:
    gallica = FakeGallica()
    _corpus(gallica, "bpt6k1").fetch(tmp_path, alto=True, views=[1])
    # A file whose record still matches (size and SHA-256) but whose content is
    # refused: as after a fix of the validators.
    path = tmp_path / "documents/bpt6k1/pages/1/alto.xml"
    refused = fake_alto(7)
    path.write_bytes(refused)
    lines = (tmp_path / JOURNAL_NAME).read_text(encoding="utf-8").splitlines()
    patched = []
    for line in lines:
        event = json.loads(line)
        if event.get("artifact", {}).get("path") == "documents/bpt6k1/pages/1/alto.xml":
            event["artifact"]["sha256"] = hashlib.sha256(refused).hexdigest()
            event["artifact"]["size"] = len(refused)
            event["artifact"]["received_sha256"] = event["artifact"]["sha256"]
            event["artifact"]["received_size"] = len(refused)
        patched.append(json.dumps(event))
    (tmp_path / JOURNAL_NAME).write_text("\n".join(patched) + "\n", encoding="utf-8")
    _requests(gallica)

    _corpus(gallica, "bpt6k1").fetch(tmp_path, alto=True, views=[1])
    assert _requests(gallica) == ["bpt6k1:alto:1"]
    assert path.read_bytes() == fake_alto(1)
    (rejected,) = [event for event in _journal(tmp_path) if event["event"] == "rejected"]
    assert rejected["path"] == "documents/bpt6k1/pages/1/alto.xml"
    assert "another" in str(rejected["reason"])


def test_max_age(tmp_path: Path) -> None:
    gallica = FakeGallica()
    _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1])
    _requests(gallica)
    _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1], max_age=timedelta(days=1))
    assert _requests(gallica) == []
    _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1], max_age=timedelta(0))
    assert _requests(gallica) == ["bpt6k1:metadata", "bpt6k1:pagination", "bpt6k1:text:1"]


def test_if_changed_reads_the_notice_and_fetches_a_changed_document_again(
    tmp_path: Path,
) -> None:
    gallica = FakeGallica()
    _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1, 2])
    _requests(gallica)

    same = _corpus(gallica, "bpt6k1").fetch(
        tmp_path, text=True, views=[1, 2], revalidate="if-changed"
    )
    assert _requests(gallica) == ["bpt6k1:metadata"]  # the notice only
    assert same.items[0].temporal == "same-notice"

    gallica.datestamp = "2024-01-31"
    changed = _corpus(gallica, "bpt6k1").fetch(
        tmp_path, text=True, views=[1, 2], revalidate="if-changed"
    )
    assert _requests(gallica) == [
        "bpt6k1:metadata",
        "bpt6k1:pagination",
        "bpt6k1:text:1",
        "bpt6k1:text:2",
    ]
    assert changed.items[0].temporal == "one-run"
    assert {record.version for record in changed.items[0].artifacts} == {"2024-01-31"}
    assert corpus_status(tmp_path).documents[0].temporal == "one-run"


def test_temporal_status_across_runs(tmp_path: Path) -> None:
    gallica = FakeGallica()
    first = _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1])
    assert first.items[0].temporal == "one-run"
    assert {record.version for record in first.items[0].artifacts} == {"2018-04-26"}

    # A later run that reuses the notice cannot tell which state view 2 belongs to.
    later = _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[1, 2])
    assert later.items[0].temporal == "unknown"
    assert corpus_status(tmp_path).documents[0].temporal == "unknown"

    # A run that reads a changed notice and adds a view: two states of the document.
    (tmp_path / "documents/bpt6k1/metadata.json").unlink()
    gallica.datestamp = "2024-01-31"
    mixed = _corpus(gallica, "bpt6k1").fetch(tmp_path, metadata=True)
    assert mixed.items[0].artifacts[0].version == "2024-01-31"
    _corpus(gallica, "bpt6k1").fetch(tmp_path, text=True, views=[3])
    assert temporal_status([("a", "x"), ("b", "y")]) == "notice-changed"
    assert temporal_status([("a", "x"), ("b", "x")]) == "same-notice"
    assert temporal_status([("a", None), ("b", "x")]) == "unknown"
    assert temporal_status([("a", None), ("a", None)]) == "one-run"


def test_freshness_arguments_are_checked(tmp_path: Path) -> None:
    corpus = _corpus(FakeGallica(), "bpt6k1")
    with pytest.raises(ValueError, match="max_age"):
        corpus.fetch(tmp_path, max_age=timedelta(seconds=-1))
    with pytest.raises(ValueError, match="max_age"):
        corpus.fetch(tmp_path, max_age=60)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="revalidate"):
        corpus.fetch(tmp_path, revalidate="always")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="metadata must be True"):
        corpus.fetch(tmp_path, metadata=False, text=True, views=[1], revalidate="if-changed")
