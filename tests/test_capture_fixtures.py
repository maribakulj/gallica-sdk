"""scripts/capture_gateway_fixtures.py: one fixture at a time, and never an outage."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "capture_gateway_fixtures.py"
spec = importlib.util.spec_from_file_location("capture_gateway_fixtures", SCRIPT)
assert spec is not None and spec.loader is not None
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)


@pytest.mark.parametrize(("status", "code", "content"), [(200, 0, b"new"), (502, 1, b"old")])
def test_one_fixture_is_captured_unless_the_service_is_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: int, code: int, content: bytes
) -> None:
    (tmp_path / "toc.xml").write_bytes(b"old")
    before = [{"file": "pagination.xml", "size": 1}, {"file": "toc.xml", "size": 3}]
    (tmp_path / "PROVENANCE.json").write_text(json.dumps(before), encoding="utf-8")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(status, content=b"new")

    real = httpx.Client

    def client(**options: Any) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **options)

    monkeypatch.setattr(capture, "OUTPUT", tmp_path)
    monkeypatch.setattr(capture.httpx, "Client", client)

    assert capture.main(["toc.xml"]) == code
    assert len(seen) == 1 and seen[0].endswith("/Toc")
    assert (tmp_path / "toc.xml").read_bytes() == content
    after = json.loads((tmp_path / "PROVENANCE.json").read_text(encoding="utf-8"))
    assert [record["file"] for record in after] == ["pagination.xml", "toc.xml"]
    assert after[0] == before[0] and (after[1] == before[1]) == (status != 200)


def test_everything_is_captured_again_only_on_request() -> None:
    for arguments in ([], ["unknown.xml"], ["toc.xml", "--all"]):
        with pytest.raises(SystemExit):
            capture.main(arguments)
