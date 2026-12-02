from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from gallica import Gallica, cli
from gallica.transport import Transport

ARKS = ("bpt6kfixture1", "bpt6kfixture2")
NS = (
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'
)


def dc(ark: str) -> str:
    return (
        f"<oai_dc:dc><dc:title>Fixture {ark}</dc:title>"
        f"<dc:identifier>https://gallica.bnf.fr/ark:/12148/{ark}</dc:identifier></oai_dc:dc>"
    )


class ReferenceServer:
    """Synthetic upstream using actual HTTP requests; no network or patched SDK methods."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.fail_second_image = True

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        params = request.url.params
        if path == "/SRU":
            offset = int(params["startRecord"])
            ark = ARKS[offset - 1]
            marker = "<nextRecordPosition>2</nextRecordPosition>" if offset == 1 else ""
            xml = (
                f"<searchRetrieveResponse {NS}><numberOfRecords>2</numberOfRecords>"
                f"<records><record><recordData>{dc(ark)}</recordData>"
                f"<recordPosition>{offset}</recordPosition></record></records>"
                f"{marker}</searchRetrieveResponse>"
            )
            return httpx.Response(200, text=xml)
        if path == "/services/OAIRecord":
            ark = params["ark"]
            return httpx.Response(200, text=f"<results {NS}>{dc(ark)}</results>")
        if path == "/RequestDigitalElement":
            assert params["Deb"] == "1"
            return httpx.Response(200, content=b"<alto><Layout><Page/></Layout></alto>")
        if path.startswith("/iiif/") and path.endswith(".jpg"):
            assert "/f1/full/800,/0/native.jpg" in path or "/f1/full/1000,/0/native.jpg" in path
            if ARKS[1] in path and self.fail_second_image:
                return httpx.Response(403, text="Access restricted")
            return httpx.Response(
                200, content=b"\xff\xd8\xff" + path.encode(),
                headers={"Content-Type": "image/jpeg"},
            )
        raise AssertionError(f"Unexpected request: {request.url}")


def test_search_to_corpus_with_failed_image_resume_and_variants(tmp_path: Path) -> None:
    server = ReferenceServer()
    with (
        httpx.Client(transport=httpx.MockTransport(server.respond)) as http,
        Gallica(transport=Transport(client=http, intervals={}, retries=0)) as g,
    ):
        arks = [record.ark for record in g.search_all("fixture", page_size=1)]
        assert arks == list(ARKS)
        corpus = g.corpus(ARKS)
        first = corpus.fetch(tmp_path, alto=True, images=True, views=[1], image_width=800)
        assert len(first.successes) == 1
        assert len(first.failures) == 1
        server.fail_second_image = False
        start = len(server.calls)
        second = corpus.fetch(tmp_path, alto=True, images=True, views=[1], image_width=800)
        assert len(second.successes) == 1
        assert len(second.skipped) == 1
        assert len(server.calls[start:]) == 1
        assert ARKS[1] in server.calls[-1].url.path

        third = corpus.fetch(tmp_path, alto=True, images=True, views=[1], image_width=1000)
        assert len(third.successes) == 2
        for ark in ARKS:
            folder = tmp_path / "documents" / ark / "pages" / "1"
            assert b"/800,/" in (folder / "image-800.jpg").read_bytes()
            assert b"/1000,/" in (folder / "image-1000.jpg").read_bytes()

        before = len(server.calls)
        fourth = corpus.fetch(tmp_path, alto=True, images=True, views=[1], image_width=800)
        assert len(fourth.skipped) == 2
        assert len(server.calls) == before

    for item in fourth.items:
        for record in item.artifacts:
            assert record.sha256 == hashlib.sha256((tmp_path / record.path).read_bytes()).hexdigest()
    assert len((tmp_path / "artifact-events.jsonl").read_text().splitlines()) == 9


def test_cli_and_python_metadata_projection_agree(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = ReferenceServer()
    with httpx.Client(transport=httpx.MockTransport(server.respond)) as http:
        transport = Transport(client=http, intervals={})
        with Gallica(transport=transport) as g:
            expected = g.document(ARKS[0]).metadata().record.as_dict()
        monkeypatch.setattr(cli, "Gallica", lambda: Gallica(transport=transport))
        assert cli.main(["metadata", ARKS[0]]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["record"] == json.loads(json.dumps(expected))
    assert payload["ark"] == ARKS[0]
