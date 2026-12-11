"""Prototype MCP server (scripts/mcp_server.py): the descriptors are enough to run
every command from an agent (roadmap G, phase 5)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from gateway_replay import Replay

from gallica import Gallica, Transport, cli

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mcp_server.py"
spec = importlib.util.spec_from_file_location("mcp_server", SCRIPT)
assert spec is not None and spec.loader is not None
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    replay = Replay()

    def factory(*, strict: bool = False, **_: object) -> Gallica:
        client = httpx.Client(transport=httpx.MockTransport(replay))
        transport = Transport(client=client, intervals={}, sleeper=lambda _: None)
        return Gallica(transport=transport, strict=strict)

    monkeypatch.setattr(cli, "_open", factory)


def _session(*messages: dict[str, Any]) -> list[dict[str, Any]]:
    output = io.StringIO()
    server.serve([json.dumps(message) for message in messages], output)
    return [json.loads(line) for line in output.getvalue().splitlines()]


def _call(name: str, **arguments: object) -> dict[str, Any]:
    (response,) = _session(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    return dict(response["result"])


def test_handshake_and_tool_list() -> None:
    responses = _session(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    )
    assert [response["id"] for response in responses] == [1, 2, 3]
    assert responses[0]["result"]["protocolVersion"] == "2025-06-18"
    assert responses[0]["result"]["capabilities"] == {"tools": {"listChanged": False}}
    tools = responses[1]["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        f"gallica_{name.replace('-', '_')}" for name in cli.COMMANDS
    }
    assert all(set(tool) == {"name", "description", "inputSchema"} for tool in tools)
    assert responses[2]["result"] == {}


def test_unknown_protocol_version_gets_the_latest() -> None:
    (response,) = _session(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999"}}
    )
    assert response["result"]["protocolVersion"] == server.SUPPORTED_VERSIONS[0]


def test_calls_return_the_cli_envelope() -> None:
    result = _call("gallica_page_count", ark="bpt6k5738219s")
    assert result["isError"] is False
    assert result["structuredContent"]["data"]["ark"] == "bpt6k5738219s"
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]

    result = _call("gallica_evidence", ark="bpt6k5738219s", view=10, query="Etretat")
    assert result["structuredContent"]["command"] == "evidence"

    result = _call("gallica_search", query='dc.title all "Etretat"', limit=3)
    assert result["structuredContent"]["ok"] is True


def test_failures_are_tool_errors_not_protocol_errors() -> None:
    result = _call("gallica_metadata", ark="bpt6k99999999j")
    assert result["isError"] is True and result["structuredContent"]["ok"] is False

    assert _call("gallica_search", query="x", limit=51)["isError"] is True
    refused = _call("gallica_metadata", ark="bpt6k5738219s", colour="red")
    assert refused == {
        "content": [{"type": "text", "text": "unknown arguments: colour"}],
        "isError": True,
    }
    assert _call("gallica_metadata", ark=["a"])["isError"] is True
    assert _call("gallica_corpus_status", corpus=".", verify="yes")["isError"] is True


def test_protocol_errors() -> None:
    responses = _session(
        {"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "nope"}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"arguments": {}}},
        {"id": 4, "method": "ping"},
    )
    assert [response["error"]["code"] for response in responses] == [-32601, -32602, -32602, -32600]
    output = io.StringIO()
    server.serve(["not json", ""], output)
    assert json.loads(output.getvalue())["error"]["code"] == -32700


def test_positional_values_that_look_like_options() -> None:
    assert server.argv_for("search", {"query": "-x", "limit": 3}) == [
        "search",
        "--limit=3",
        "--",
        "-x",
    ]
    assert server.argv_for("corpus-status", {"corpus": "c", "verify": False}) == [
        "corpus-status",
        "--",
        "c",
    ]


def test_stdio_end_to_end(tmp_path: Path) -> None:
    """The real process over pipes; ``capabilities`` sends no request."""
    import gallica

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "gallica_capabilities"},
        },
    ]
    package_root = str(Path(gallica.__file__).resolve().parents[1])
    done = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input="".join(json.dumps(message) + "\n" for message in messages),
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={"PYTHONPATH": package_root, "PATH": ""},
        timeout=60,
    )
    first, second = (json.loads(line) for line in done.stdout.splitlines())
    assert first["result"]["serverInfo"]["name"] == "gallica-sdk"
    assert any(item["id"] == "page_alto" for item in second["result"]["structuredContent"]["data"])


def test_a_value_that_starts_with_a_dash_is_not_an_option() -> None:
    argv = server.argv_for("export", {"corpus": "c", "destination": "d", "title": "-1830-"})
    assert argv == ["export", "--title=-1830-", "--", "c", "d"]


def test_messages_are_utf8_whatever_the_system(tmp_path: Path) -> None:
    """A redirected stream takes cp1252 on Windows, which cannot write every title."""
    import gallica

    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "gallica_metadata", "arguments": {"ark": "Отель"}},
    }
    done = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=(json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"),
        capture_output=True,
        check=True,
        cwd=tmp_path,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(gallica.__file__).resolve().parents[1]),
            "PYTHONIOENCODING": "cp1252",
        },
        timeout=60,
    )
    assert "Отель" in json.loads(done.stdout.decode("utf-8"))["result"]["content"][0]["text"]
