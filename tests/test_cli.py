"""CLI: JSON envelope, exit codes, and the capability each command names (docs/cli.md)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any

import httpx
import pytest
from gateway_replay import WithImages

from gallica import (
    Gallica,
    GallicaNotFoundError,
    GallicaRateLimitError,
    Transport,
    capabilities,
    cli,
    shared_rate_limiter,
)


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


def test_capabilities_needs_no_request(run: Any) -> None:
    code, payload = run("capabilities")
    assert code == 0 and payload["ok"] is True
    assert any(item["id"] == "page_alto" for item in payload["data"])
    assert payload["provenance"]["gateway"] is None


def test_every_command_names_a_capability() -> None:
    known = {item["id"] for item in capabilities()}
    parser_commands = set(cli.build_parser()._subparsers._group_actions[0].choices)  # type: ignore[union-attr]
    assert parser_commands == set(cli.COMMANDS)
    assert {value for value in cli.COMMANDS.values() if value} <= known


def test_envelope_of_a_document_command(run: Any) -> None:
    code, payload = run("metadata", "bpt6k5738219s")
    assert code == 0
    assert set(payload) == {"ok", "command", "data", "identity", "provenance", "warnings"}
    assert payload["command"] == "metadata"
    assert payload["data"]["ark"] == "bpt6k5738219s"
    assert "raw_xml" not in payload["data"]
    assert payload["identity"]["status"] == "verified"
    assert payload["provenance"]["gateway"] == "https://openapi.bnf.fr"
    assert payload["provenance"]["retrieved_at"].endswith("+00:00")
    assert payload["warnings"] == []


def test_raw_includes_the_response(run: Any) -> None:
    _, payload = run("--raw", "pagination", "bpt6k5738219s")
    assert payload["data"]["raw_xml"].lstrip().startswith("<?xml")
    assert "raw_content" not in payload["data"]
    assert len(payload["data"]["pages"]) == payload["data"]["image_views"]


def test_search_records_carry_position_and_ark(run: Any) -> None:
    code, payload = run("search", 'dc.title all "Etretat"', "--limit", "3")
    assert code == 0
    records = payload["data"]["records"]
    assert [record["position"] for record in records] == [1, 2, 3]
    assert all(record["ark"] for record in records)
    assert "items" not in payload["data"]


def test_view_commands(run: Any) -> None:
    _, text = run("text", "bpt6k5738219s", "10")
    assert text["data"]["view"] == 10 and text["data"]["text"]
    _, info = run("iiif-info", "bpt6k5738219s", "10")
    assert info["identity"]["status"] == "verified"
    _, toc = run("toc", "bpt6k5738219s")
    assert toc["data"]["entries"][0]["targets"][0]["view"] == 14


def test_evidence_command(run: Any) -> None:
    code, payload = run("evidence", "bpt6k5738219s", "10", "Etretat")
    assert code == 0
    (evidence,) = payload["data"]["evidence"]
    assert evidence["permalink"].endswith("/bpt6k5738219s/f10.item")
    assert evidence["region"]["x"] == 447 and evidence["identity"] == "partial"


def test_periodical_commands(run: Any) -> None:
    _, years = run("years", "cb344551004")
    assert 1840 in years["data"]["years"]
    _, issues = run("issues", "cb344551004", "1840")
    assert issues["data"]["issues"][0] == {
        "ark": "bpt6k269235v",
        "label": "02 janvier 1840",
        "date": "1840-01-02",
        "precision": "day",
        "problem": None,
    }


def test_deprecation_warnings_are_reported(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import warnings

    original = cli._run

    def warning_run(gallica: Gallica, args: Any) -> object:
        warnings.warn("old service", DeprecationWarning, stacklevel=1)
        return original(gallica, args)

    monkeypatch.setattr(cli, "_run", warning_run)
    _, payload = run("page-count", "bpt6k5738219s")
    assert payload["warnings"] == ["old service"]


def _failing(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    def failing_run(gallica: Gallica, args: Any) -> object:
        raise exc

    monkeypatch.setattr(cli, "_run", failing_run)


def test_service_error(
    run: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _failing(
        monkeypatch, GallicaNotFoundError("no such document", status_code=404, url="https://x")
    )
    code = cli.main(["metadata", "bpt6k1"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR == 1
    assert "GallicaNotFoundError: no such document" in captured.err
    assert json.loads(captured.out) == {
        "ok": False,
        "error": {
            "type": "GallicaNotFoundError",
            "message": "no such document",
            "retryable": False,
            "status": 404,
            "reference": None,
            "not_before": None,
        },
    }


def test_retryable_error(
    run: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _failing(
        monkeypatch,
        GallicaRateLimitError("slow down", status_code=429, url="https://x", retry_after=30),
    )
    assert cli.main(["metadata", "bpt6k1"]) == cli.EXIT_RETRYABLE == 3
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["retryable"] is True and error["not_before"].endswith("+00:00")


def test_unanswered_request_is_a_service_error(run: Any) -> None:
    code, payload = run("metadata", "bpt6k1234567x")
    # The replay has no response for this ARK and answers 599, a non-transient 5xx.
    assert code == cli.EXIT_ERROR
    assert (payload["error"]["type"], payload["error"]["status"]) == ("GallicaServerError", 599)


def test_strict_refuses_unverifiable(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from gallica import GallicaIdentityError

    _failing(monkeypatch, GallicaIdentityError("about another document", evidence=None))
    code, payload = run("--strict", "metadata", "bpt6k5738219s")
    assert code == cli.EXIT_IDENTITY == 4
    assert payload["error"]["type"] == "GallicaIdentityError"


def test_invalid_argument(run: Any) -> None:
    code, payload = run("metadata", "not an ark")
    assert code == cli.EXIT_USAGE == 2
    assert payload["error"]["type"] == "ValueError"


def test_bounds_are_checked_by_the_parser(run: Any) -> None:
    for argv in (
        ["search", "q", "--limit", "51"],
        ["search", "q", "--start-record", "0"],
        ["iiif-info", "a", "0"],
    ):
        code, payload = run(*argv)
        assert code == cli.EXIT_USAGE
        assert payload["ok"] is False and payload["error"]["type"] == "UsageError"


def test_unforeseen_errors_keep_the_envelope(
    run: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    code, payload = run("corpus-status", str(tmp_path / "faute-de-frappe"))
    assert code == cli.EXIT_ERROR and payload["error"]["type"] == "FileNotFoundError"

    def fail(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied", "corpus.csv")

    monkeypatch.setattr(cli, "export_csv", fail)
    code, payload = run("export-csv", "corpus", "corpus.csv")
    assert code == cli.EXIT_ERROR and payload["error"]["type"] == "PermissionError"

    def crash(*args: object, **kwargs: object) -> None:
        raise RecursionError("boom")

    monkeypatch.setattr(cli, "export_csv", crash)
    code, payload = run("export-csv", "corpus", "corpus.csv")
    assert code == cli.EXIT_ERROR and payload["error"]["type"] == "RecursionError"


def test_export_command(run: Any, tmp_path: Any) -> None:
    corpus = tmp_path / "corpus"
    cli._open(strict=False).corpus(["bpt6k5738219s"]).fetch(corpus)  # type: ignore[operator]
    code, payload = run(
        "export",
        str(corpus),
        str(tmp_path / "bag"),
        "--title",
        "Essai",
        "--description",
        "Notice",
        "--license",
        "http://rightsstatements.org/vocab/NoC-NC/1.0/",
    )
    assert code == 0
    assert payload["data"]["artifacts"] == 1 and payload["provenance"]["gateway"] is None
    code, payload = run(
        "export",
        str(corpus),
        str(tmp_path / "bag"),
        "--title",
        "Essai",
        "--description",
        "Notice",
        "--license",
        "http://rightsstatements.org/vocab/NoC-NC/1.0/",
    )
    assert code == cli.EXIT_ERROR and payload["error"]["type"] == "ExportError"


# --- pacing shared between commands ------------------------------------------------


def _waits(commands: int) -> list[float]:
    """The seconds each command, with its own client, waits before its request."""
    waits: list[float] = []
    for _ in range(commands):
        with cli._open(strict=False) as gallica:
            waits.append(gallica._transport.limiter.reserve("search"))
    return waits


def test_commands_share_their_pacing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv(cli.LIMITER_VARIABLE, raising=False)
    first, second, third = _waits(3)
    assert first == 0 and 5 < second <= 6.7 and 11 < third <= 13.4
    assert (tmp_path / "gallica-sdk" / "limiter.sqlite").is_file()

    monkeypatch.setenv(cli.LIMITER_VARIABLE, str(tmp_path / "mine.sqlite"))
    assert _waits(1) == [0]
    assert (tmp_path / "mine.sqlite").is_file()


def test_an_unusable_state_file_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "file").write_text("not a directory", encoding="utf-8")
    (tmp_path / "notes.sqlite").write_text("not a database" * 100, encoding="utf-8")
    for unusable in (tmp_path / "file" / "limiter.sqlite", tmp_path / "notes.sqlite"):
        monkeypatch.setenv(cli.LIMITER_VARIABLE, str(unusable))
        with pytest.warns(UserWarning, match="pacing is not shared"), cli._open(strict=False):
            pass
    monkeypatch.setenv(cli.LIMITER_VARIABLE, "off")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with cli._open(strict=True) as gallica:
            assert gallica._transport.limiter is shared_rate_limiter()


# --- corpus, ALTO and image ---------------------------------------------------------


def test_corpus_command(run: Any, tmp_path: Path) -> None:
    listing = tmp_path / "arks.txt"
    listing.write_text("# a book\nbpt6k5738219s  # Etretat\n\n", encoding="utf-8")
    argv = ("corpus", str(tmp_path / "corpus"), "--from-file", str(listing), "--text", "--views")
    code, payload = run(*argv, "10")
    data = payload["data"]
    assert code == 0 and data["complete"] is True and data["failures"] == []
    assert (data["documents"], data["successes"], data["skipped"], data["failed"]) == (1, 1, 0, 0)
    assert (tmp_path / "corpus/documents/bpt6k5738219s/pages/10/text.txt").is_file()
    code, payload = run(*argv, "10")  # the same command resumes
    assert code == 0 and payload["data"]["skipped"] == 1


def test_an_incomplete_corpus_has_its_exit_code(run: Any, tmp_path: Path) -> None:
    views = ("--text", "--views", "10,5000-5029")
    code, payload = run("corpus", str(tmp_path / "corpus"), "bpt6k5738219s", *views)
    data = payload["data"]
    assert code == cli.EXIT_INCOMPLETE and payload["ok"] is True
    assert (data["complete"], data["failed"], data["failed_artifacts"]) == (False, 1, 30)
    assert len(data["failures"]) == 20 and data["failures"][0]["parameters"] == {"view": 5000}


@pytest.mark.parametrize(
    "argv",
    [
        ("corpus", "x"),
        ("corpus", "x", "bpt6k5738219s", "--text"),
        ("corpus", "x", "bpt6k5738219s", "--text", "--views", "3-1"),
        ("corpus", "x", "bpt6k5738219s", "--text", "--views", "0"),
        ("corpus", "x", "bpt6k5738219s", "--text", "--views", "1,,2"),
        ("image", "bpt6k5738219s", "10", "view.gif"),
    ],
)
def test_wrong_arguments_write_nothing(
    run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]
) -> None:
    monkeypatch.chdir(tmp_path)
    code, _ = run(*argv)
    assert code == cli.EXIT_USAGE and not any(tmp_path.iterdir())


def test_alto_and_image_commands(run: Any, tmp_path: Path) -> None:
    xml, jpg = tmp_path / "view.xml", tmp_path / "view.jpg"
    code, payload = run("alto", "bpt6k5738219s", "10", "--output", str(xml))
    assert code == 0 and xml.read_bytes().lstrip().startswith(b"<?xml")
    assert "ÉTRETAT" in payload["data"]["text"]
    assert payload["data"]["alto"]["blocks"][0]["lines"][0]["words"][0]["box"]["width"] > 0
    code, payload = run("image", "bpt6k5738219s", "10", str(jpg))
    assert code == 0 and payload["data"]["size"] == jpg.stat().st_size
    assert payload["data"]["sha256"] == hashlib.sha256(jpg.read_bytes()).hexdigest()
    for argv in (("alto", "bpt6k5738219s", "10", "--output", str(xml)),
                 ("image", "bpt6k5738219s", "10", str(jpg))):  # fmt: skip
        code, payload = run(*argv)
        assert code == cli.EXIT_ERROR and payload["error"]["type"] == "FileExistsError"


def test_an_interruption_is_an_envelope_too(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_run", interrupted)
    try:
        code, payload = run("metadata", "bpt6k5738219s")
    except KeyboardInterrupt:  # left alone, it would stop pytest itself
        pytest.fail("the interruption escaped")
    assert code == 130 and payload["error"]["type"] == "KeyboardInterrupt"


def test_another_gateway_and_an_application_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(cli.LIMITER_VARIABLE, "off")
    with cli._open(strict=False, base_url="https://gw.example", application="essai/1") as gallica:
        assert gallica.routes.base_url == "https://gw.example"
        assert "essai/1" in gallica._transport.user_agent


def test_the_output_is_utf8_whatever_the_system() -> None:
    """A redirected output takes cp1252 on Windows, which cannot write every title."""
    done = subprocess.run(
        [sys.executable, "-c", "from gallica import cli; cli.main(['metadata', 'Отель'])"],
        capture_output=True,
        check=True,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]),
            "PYTHONIOENCODING": "cp1252",
        },
        timeout=60,
    )
    assert "Отель" in json.loads(done.stdout.decode("utf-8"))["error"]["message"]
