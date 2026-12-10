"""What the gateway answered, kept beside what the SDK makes of it.

``Page.text()``, ``Page.alto()`` and the like return the value alone. The ``fetch_*``
methods return a :class:`Fetched`: the same value with the bytes as received, the
address that answered, when, which document and view the response names, and the
transformation applied, so that a result can be cited, checked and computed again.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Generic, TypeVar

import httpx

from .identity import IdentityEvidence, IdentityStatus

T = TypeVar("T")

#: The only response headers kept: the others describe the exchange, not the content,
#: and may carry technical data of the gateway.
KEPT_HEADERS = ("content-type", "etag", "last-modified")


@dataclass(frozen=True, slots=True)
class Fetched(Generic[T]):
    """A value and the response it comes from."""

    value: T
    #: The response body exactly as received.
    content: bytes = field(repr=False)
    #: The address that answered, after redirections within the same resource.
    url: str
    #: When the response was received (UTC, ISO 8601).
    retrieved_at: str
    #: ``content-type``, ``etag`` and ``last-modified``, when the response gives them.
    headers: Mapping[str, str]
    #: Which document and view the response names; ``unverifiable`` for plain text and
    #: images, which name nothing.
    identity: IdentityEvidence
    #: What turned ``content`` into ``value``: ``None`` when they are the same bytes.
    transformation: str | None = None
    #: Encoding used to decode a text, and whether the response declared it.
    encoding: str | None = None
    encoding_declared: bool | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", MappingProxyType(dict(self.headers)))

    @property
    def sha256(self) -> str:
        """SHA-256 of ``content``."""
        return hashlib.sha256(self.content).hexdigest()


UNVERIFIABLE = IdentityEvidence(IdentityStatus.UNVERIFIABLE)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def fetched(
    value: T,
    response: httpx.Response,
    *,
    at: str,
    identity: IdentityEvidence | None = None,
    transformation: str | None = None,
    encoding: str | None = None,
    encoding_declared: bool | None = None,
) -> Fetched[T]:
    return Fetched(
        value=value,
        content=response.content,
        url=str(response.request.url),
        retrieved_at=at,
        headers={name: response.headers[name] for name in KEPT_HEADERS if name in response.headers},
        identity=identity or UNVERIFIABLE,
        transformation=transformation,
        encoding=encoding,
        encoding_declared=encoding_declared,
    )
