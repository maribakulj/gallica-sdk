"""Helpers for the adversarial bench.

Every case either *controls* that a real gateway response (``tests/fixtures/gateway``)
is accepted, or feeds the SDK a plausible but wrong response and states the
behaviour the 1.0 must have. Cases the SDK does not meet yet are marked
:func:`known_defect` (``xfail(strict=True)``): when a fix lands, the case passes,
pytest reports an unexpected pass, and the marker must be removed in the same PR.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from gallica import Gallica, Transport

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "gateway"
#: Document of most fixtures (view 10 is the reference view) and its numeric part.
DOC = "bpt6k5738219s"
VIEW = 10

Handler = Callable[[httpx.Request], httpx.Response]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def respond(body: bytes, content_type: str | None = None, status: int = 200) -> Handler:
    headers = {"Content-Type": content_type} if content_type else {}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers=headers)

    return handler


def client(handler: Handler, *, strict: bool = False, **transport_options: object) -> Gallica:
    """Return a client whose gateway is ``handler``; ``strict`` asks for the strict mode."""
    transport = Transport(
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        intervals={},
        sleeper=lambda seconds: None,
        **transport_options,  # type: ignore[arg-type]
    )
    if strict:
        return Gallica(transport=transport, strict=True)  # type: ignore[call-arg]
    return Gallica(transport=transport)


#: How a known defect shows today: the expected error is not raised, or an
#: assertion on the expected value fails. Any other exception is a real failure
#: of the case itself (for instance a fixture that no longer contains the text the
#: case mutates), not an expected one.
DEFECT_SIGNATURES: tuple[type[BaseException], ...] = (AssertionError, pytest.fail.Exception)


def known_defect(
    reason: str, *, raises: tuple[type[BaseException], ...] = DEFECT_SIGNATURES
) -> pytest.MarkDecorator:
    """Mark a case the SDK does not meet yet; see the module docstring."""
    return pytest.mark.xfail(strict=True, reason=reason, raises=raises)
