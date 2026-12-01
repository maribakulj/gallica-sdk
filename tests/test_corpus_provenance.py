from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import httpx

from gallica import Gallica
from gallica.transport import Transport

ARK = "bpt6k1"
RAW_XML = (
    '<results xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
    '<notice><record><metadata><oai_dc:dc><dc:title>Épreuve</dc:title>'
    '</oai_dc:dc></metadata></record></notice><unmodeled>preserved</unmodeled></results>'
)
HTML = "<html><body>Texte OCR é</body></html>"
ALTO = b"<alto><Layout><Page/></Layout></alto>"
JPEG = b"\xff\xd8\xffpayload"


def test_corpus_records_canonical_requests_and_preserves_source(
    tmp_path: Path,
) -> None:
    urls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if request.url.path.endswith("OAIRecord"):
            return httpx.Response(200, text=RAW_XML)
        if request.url.path.endswith(".texteBrut"):
            return httpx.Response(200, text=HTML, headers={"Content-Type": "text/html"})
        if request.url.path.endswith("RequestDigitalElement"):
            return httpx.Response(200, content=ALTO)
        return httpx.Response(200, content=JPEG, headers={"Content-Type": "image/jpeg"})

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http_client,
        Gallica(transport=Transport(client=http_client, intervals={})) as g,
    ):
        corpus = g.corpus([ARK])
        first = corpus.fetch(tmp_path, text=True, alto=True, images=True, views=[1])
        second = corpus.fetch(tmp_path, text=True, alto=True, images=True, views=[1])

    assert len(first.successes) == 1
    assert len(second.skipped) == 1
    records = first.successes[0].artifacts
    assert [r.source_request_url for r in records] == urls
    assert [r.source_service for r in records] == ["oai-record", "text", "alto", "iiif-image"]
    assert [r.stored_media_type for r in records] == [
        "application/json", "text/html", "application/xml", "image/jpeg"
    ]
    assert [r.contract_version for r in records] == [2, 1, 1, 1]
    assert records == second.skipped[0].artifacts
    for record in records:
        assert record.ark == ARK
        assert record.recorded_at is not None
        assert datetime.fromisoformat(record.recorded_at).utcoffset() is not None
        assert record.sha256 == hashlib.sha256((tmp_path / record.path).read_bytes()).hexdigest()
    metadata = json.loads((tmp_path / records[0].path).read_text(encoding="utf-8"))
    assert metadata["raw_xml"] == RAW_XML
    assert metadata["fields"]["title"] == ["Épreuve"]
    assert records[0].transformation == "dublin-core-json-projection-with-decoded-xml"
    assert (tmp_path / records[1].path).read_text(encoding="utf-8") == HTML
    assert records[1].transformation == "decoded-response-utf8"
    assert records[2].transformation == records[3].transformation == "identity-bytes"


def test_old_metadata_projection_is_not_reused_as_new_contract(tmp_path: Path) -> None:
    path = tmp_path / "documents" / ARK / "metadata.json"
    path.parent.mkdir(parents=True)
    old_bytes = b'{"fields":{"title":["old"]}}'
    path.write_bytes(old_bytes)
    identity = {"contract_version": 1, "ark": ARK, "kind": "metadata", "parameters": {}}
    fingerprint = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (tmp_path / "manifest.jsonl").write_text(
        json.dumps({"_manifest_version": 3, "artifacts": [{
            "kind": "metadata", "path": path.relative_to(tmp_path).as_posix(),
            "fingerprint": fingerprint, "sha256": hashlib.sha256(old_bytes).hexdigest(),
            "size": len(old_bytes), "parameters": {}, "sdk_version": "0.2.0rc1",
        }]}) + "\n",
        encoding="utf-8",
    )
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=RAW_XML)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http_client,
        Gallica(transport=Transport(client=http_client, intervals={})) as g,
    ):
        report = g.corpus([ARK]).fetch(tmp_path)
    assert len(calls) == 1
    assert report.successes[0].artifacts[0].contract_version == 2
    assert json.loads(path.read_text(encoding="utf-8"))["raw_xml"] == RAW_XML
