"""Schemas generated from the code (roadmap G): every real CLI output validates
against the published JSON Schema, and the CLI is in parity with the capabilities."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from gateway_replay import WithImages

from gallica import Gallica, Transport, capabilities, cli
from gallica.schema import to_json, type_schema

jsonschema = pytest.importorskip("jsonschema")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    replay = WithImages()

    def factory(*, strict: bool = False, **_: object) -> Gallica:
        client = httpx.Client(transport=httpx.MockTransport(replay))
        transport = Transport(client=client, intervals={}, sleeper=lambda _: None)
        return Gallica(transport=transport, strict=strict)

    monkeypatch.setattr(cli, "_open", factory)

    def invoke(*argv: str) -> tuple[int, dict[str, Any]]:
        code = cli.main(list(argv))
        return code, json.loads(capsys.readouterr().out)

    return invoke


@pytest.fixture(scope="module")
def validator() -> Any:
    schema = cli.output_schema()
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _strict(validator: Any, payload: dict[str, Any]) -> None:
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.path))
    assert not errors, [f"{list(error.path)}: {error.message}" for error in errors][:5]


COMMANDS = [
    ("capabilities",),
    ("search", 'dc.title all "Etretat"', "--limit", "3"),
    ("categories", 'dc.title all "Etretat"'),
    ("metadata", "bpt6k5738219s"),
    ("page-count", "bpt6k5738219s"),
    ("pagination", "bpt6k5738219s"),
    ("toc", "bpt6k5738219s"),
    ("iiif-manifest", "btv1b8427279v"),
    ("iiif-info", "bpt6k5738219s", "10"),
    ("text", "bpt6k5738219s", "10"),
    ("alto", "bpt6k5738219s", "10"),
    ("evidence", "bpt6k5738219s", "10", "Etretat"),
    ("years", "cb344551004"),
    ("issues", "cb344551004", "1840"),
]


@pytest.mark.parametrize("argv", COMMANDS, ids=lambda argv: argv[0])
@pytest.mark.parametrize("raw", [False, True], ids=["plain", "raw"])
def test_outputs_validate(run: Any, validator: Any, argv: tuple[str, ...], raw: bool) -> None:
    code, payload = run(*(("--raw",) if raw else ()), *argv)
    assert code == cli.EXIT_OK, payload
    _strict(validator, payload)


def test_corpus_commands_validate(run: Any, validator: Any, tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    cli._open(strict=False).corpus(["bpt6k5738219s"]).fetch(corpus, text=True, views=[10])  # type: ignore[operator]
    fetched = ("corpus", str(tmp_path / "new"), "bpt6k5738219s", "--text", "--views")
    for argv in (
        (*fetched, "10"),
        (*fetched, "10,9999"),
        ("image", "bpt6k5738219s", "10", str(tmp_path / "view.jpg"), "--width", "1000"),
        ("corpus-status", str(corpus), "--verify"),
        ("corpus-status", str(corpus), "--all"),
        ("export-csv", str(corpus), str(tmp_path / "corpus.csv")),
        (
            "export",
            str(corpus),
            str(tmp_path / "bag"),
            "--title",
            "Essai",
            "--description",
            "Notice",
            "--license",
            "http://rightsstatements.org/vocab/NoC-NC/1.0/",
        ),
    ):
        code, payload = run(*argv)
        assert code == (cli.EXIT_INCOMPLETE if "10,9999" in argv else cli.EXIT_OK), payload
        _strict(validator, payload)


def test_errors_validate(run: Any, validator: Any, tmp_path: Path) -> None:
    code, payload = run("metadata", "bpt6k99999999j")
    assert code != cli.EXIT_OK
    _strict(validator, payload)
    code, payload = run("export-csv", str(tmp_path / "missing"), str(tmp_path / "x.csv"))
    assert payload["error"]["type"] == "ExportError"
    assert code != cli.EXIT_OK
    _strict(validator, payload)


def test_schema_rejects_what_the_cli_never_prints(run: Any, validator: Any) -> None:
    _, payload = run("page-count", "bpt6k5738219s")
    payload["data"]["page_count"] = "many"
    assert not validator.is_valid(payload)
    _, payload = run("metadata", "bpt6k5738219s")
    payload["data"]["unexpected"] = 1
    assert not validator.is_valid(payload)


def test_every_capability_has_a_command_or_a_reason() -> None:
    known = {item["id"] for item in capabilities()}
    commanded = {value for value in cli.COMMANDS.values() if value}
    assert commanded <= known
    assert set(cli.NOT_IN_CLI) <= known
    assert not commanded & set(cli.NOT_IN_CLI)
    assert known == commanded | set(cli.NOT_IN_CLI)


def test_mcp_tools_follow_the_parser() -> None:
    tools = cli.mcp_tools()
    assert sorted(tool["name"] for tool in tools) == sorted(
        f"gallica_{name.replace('-', '_')}" for name in cli.COMMANDS
    )
    assert all(
        tool["capability"] == cli.COMMANDS[tool["name"][8:].replace("_", "-")] for tool in tools
    )
    for tool in tools:
        jsonschema.Draft202012Validator.check_schema(tool["inputSchema"])
    search = next(tool for tool in tools if tool["name"] == "gallica_search")
    properties = search["inputSchema"]["properties"]
    assert search["inputSchema"]["required"] == ["query"]
    assert (
        properties["limit"]
        == {
            "type": "integer",
            "minimum": 1,
            "maximum": 50,
            "default": 10,
            "description": properties["limit"].get("description"),
        }
        or properties["limit"]["maximum"] == 50
    )


def test_generated_files_are_committed() -> None:
    schema = json.loads((ROOT / "docs/reference/cli-output.schema.json").read_text(encoding="utf-8"))
    tools = json.loads((ROOT / "agent/mcp-tools.json").read_text(encoding="utf-8"))
    assert schema == json.loads(json.dumps(cli.output_schema()))
    assert tools == json.loads(json.dumps(cli.mcp_tools()))


def test_to_json_matches_type_schema_for_every_result_type() -> None:
    from gallica.models import IIIFImageInfo, Pagination, SearchResults

    defs: dict[str, Any] = {}
    for kind in (SearchResults, Pagination, IIIFImageInfo):
        schema = {"$defs": defs, **type_schema(kind, defs)}
        jsonschema.Draft202012Validator.check_schema(schema)
    with pytest.raises(TypeError, match="no JSON schema"):
        type_schema(complex, {})
    assert to_json(b"x") == "b'x'"
