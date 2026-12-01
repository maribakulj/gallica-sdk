"""Crash/restart and storage invariants for the artifact journal."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from gallica import Gallica
from gallica.corpus import Corpus, _corpus_lock
from gallica.document import Page


def test_interrupted_document_reuses_committed_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    interrupted = True

    def fake_alto(page: Page) -> bytes:
        calls.append(page.number)
        if page.number == 2 and interrupted:
            raise KeyboardInterrupt
        return f"<alto><Layout><Page ID='{page.number}'/></Layout></alto>".encode()

    monkeypatch.setattr(Page, "alto", fake_alto)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k5738219s"])
        with pytest.raises(KeyboardInterrupt):
            corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])
        assert not (tmp_path / "manifest.jsonl").exists()
        events = (tmp_path / "artifact-events.jsonl").read_text().splitlines()
        assert len(events) == 1
        assert json.loads(events[0])["artifacts"][0]["parameters"] == {"view": 1}
        interrupted = False
        report = corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])

    assert not report.failures
    assert calls == [1, 2, 2]
    assert len(report.successes[0].artifacts) == 2


def test_distinct_image_variants_do_not_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def fake_image(page: Page, *, width: int = 1000, fmt: str = "jpg") -> bytes:
        calls.append(width)
        return f"{page.number}:{width}:{fmt}".encode()

    monkeypatch.setattr(Page, "image", fake_image)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k5738219s"])
        first = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=800
        )
        second = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=1000
        )
        third = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=800
        )
    first_path = Path(first.successes[0].image_paths[0])
    second_path = Path(second.successes[0].image_paths[0])
    assert first_path != second_path
    assert first_path.read_bytes() == b"1:800:jpg"
    assert second_path.read_bytes() == b"1:1000:jpg"
    assert len(third.skipped) == 1
    assert calls == [800, 1000]


def test_torn_and_non_object_journal_lines_do_not_prevent_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def fake_alto(page: Page) -> bytes:
        calls.append(page.number)
        return b"<alto><Layout><Page/></Layout></alto>"

    monkeypatch.setattr(Page, "alto", fake_alto)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k1"])
        corpus.fetch(tmp_path, metadata=False, alto=True, views=[1])
        journal = tmp_path / "artifact-events.jsonl"
        with journal.open("ab") as stream:
            stream.write(b'[]\nnull\n\xff\n{"artifacts":')
        corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])
        (tmp_path / "manifest.jsonl").unlink()
        report = corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])
    assert len(report.skipped) == 1
    assert calls == [1, 2]


def test_file_written_before_journal_failure_is_not_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def fake_alto(page: Page) -> bytes:
        calls.append(page.number)
        return b"<alto><Layout><Page/></Layout></alto>"

    def broken_journal(path: Path, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Page, "alto", fake_alto)
    with Gallica() as g:
        corpus = g.corpus(["bpt6k1"])
        with monkeypatch.context() as patch:
            patch.setattr(Corpus, "_append_artifact_event", staticmethod(broken_journal))
            with pytest.raises(OSError, match="disk full"):
                corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])
        assert (tmp_path / "documents/bpt6k1/pages/1/alto.xml").is_file()
        report = corpus.fetch(tmp_path, metadata=False, alto=True, views=[1, 2])
    assert not report.failures
    assert calls == [1, 1, 2]


def test_verified_legacy_image_is_migrated_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ark = "bpt6k1"
    relative = "documents/bpt6k1/pages/1/image.jpg"
    legacy = tmp_path / relative
    legacy.parent.mkdir(parents=True)
    data = b"legacy image"
    legacy.write_bytes(data)
    parameters = {"view": 1, "width": 800, "format": "jpg"}
    request = {
        "contract_version": 1, "ark": ark, "kind": "image", "parameters": parameters
    }
    encoded = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    record = {
        "kind": "image", "path": relative,
        "fingerprint": hashlib.sha256(encoded.encode()).hexdigest(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data), "parameters": parameters, "sdk_version": "0.2.0rc1",
    }
    (tmp_path / "manifest.jsonl").write_text(
        json.dumps({"_manifest_version": 2, "artifacts": [record]}) + "\n",
        encoding="utf-8",
    )

    def unexpected_image(page: Page, *, width: int = 1000, fmt: str = "jpg") -> bytes:
        pytest.fail("verified legacy variant must not trigger a network request")

    monkeypatch.setattr(Page, "image", unexpected_image)
    with Gallica() as g:
        corpus = g.corpus([ark])
        report = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=800
        )
        resumed = corpus.fetch(
            tmp_path, metadata=False, images=True, views=[1], image_width=800
        )
    target = Path(report.successes[0].image_paths[0])
    assert target.name == "image-800.jpg"
    assert target.read_bytes() == legacy.read_bytes() == data
    migrated = report.successes[0].artifacts[0]
    assert migrated.source_request_url is None
    assert migrated.recorded_at is None
    assert migrated.contract_version is None
    assert len(resumed.skipped) == 1


def test_corpus_lock_rejects_second_writer_and_releases_on_exception(tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt), _corpus_lock(tmp_path):
        with pytest.raises(OSError, match="lock unavailable"), _corpus_lock(tmp_path):
            pytest.fail("second writer acquired the lock")
        raise KeyboardInterrupt
    with _corpus_lock(tmp_path):
        assert (tmp_path / ".corpus.lock").exists()
