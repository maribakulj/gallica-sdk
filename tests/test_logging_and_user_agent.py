"""User-Agent with an optional application id, and the gallica logger (roadmap I)."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from gallica import Gallica, Transport, __version__
from gallica.logs import JsonFormatter
from gallica.transport import USER_AGENT, user_agent_for


def test_user_agent_names_the_sdk_version() -> None:
    assert USER_AGENT.startswith(f"gallica-sdk/{__version__} ")
    assert user_agent_for(None) == USER_AGENT
    assert (
        user_agent_for("mon-projet/1.2 (contact via site)")
        == f"{USER_AGENT} mon-projet/1.2 (contact via site)"
    )


@pytest.mark.parametrize("application", ["", " lead", "a\nb", "é", "x" * 101, 3])
def test_application_is_checked(application: object) -> None:
    with pytest.raises(ValueError, match="printable ASCII"):
        user_agent_for(application)  # type: ignore[arg-type]


def test_application_reaches_the_request() -> None:
    with Gallica(application="corpus-presse/0.3") as gallica:
        transport = gallica._transport
        assert transport.user_agent.endswith(" corpus-presse/0.3")
        assert transport._client.headers["User-Agent"] == transport.user_agent
    with pytest.raises(ValueError, match="Transport"):
        Gallica(transport=Transport(), application="x")


def _transport(statuses: list[int]) -> Transport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(statuses.pop(0), content=b"<ok/>", headers={"Retry-After": "0"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Transport(client=client, intervals={}, sleeper=lambda _: None)


def test_responses_and_retries_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="gallica")
    _transport([503, 200]).get("https://openapi.bnf.fr/x", params={"a": "1"}, bucket="document")
    retry, first, second = (
        next(r for r in caplog.records if r.gallica_event == "retry"),  # type: ignore[attr-defined]
        *[r for r in caplog.records if r.gallica_event == "response"],  # type: ignore[attr-defined]
    )
    assert retry.levelno == logging.WARNING
    assert (retry.gallica_status, retry.gallica_attempt, retry.gallica_bucket) == (
        503,
        2,
        "document",
    )  # type: ignore[attr-defined]
    assert (first.gallica_status, second.gallica_status) == (503, 200)  # type: ignore[attr-defined]
    assert second.gallica_url == "https://openapi.bnf.fr/x?a=1"  # type: ignore[attr-defined]
    assert (second.gallica_bytes, second.levelno) == (5, logging.DEBUG)  # type: ignore[attr-defined]


def test_nothing_is_formatted_when_debug_is_off(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="gallica")
    _transport([200]).get("https://openapi.bnf.fr/x")
    assert caplog.records == []


def test_json_formatter() -> None:
    record = logging.LogRecord("gallica", logging.WARNING, __file__, 1, "retrying %s", ("u",), None)
    record.gallica_status = 429
    record.gallica_event = "retry"
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "retrying u"
    assert (payload["level"], payload["logger"], payload["status"], payload["event"]) == (
        "WARNING",
        "gallica",
        429,
        "retry",
    )
    assert payload["time"].endswith("+00:00")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        record.exc_info = sys.exc_info()
    assert "RuntimeError: boom" in json.loads(JsonFormatter().format(record))["exception"]
