"""Exceptions raised by gallica-sdk.

Every error raised by the SDK for a network, HTTP or payload problem derives from
:class:`GallicaError`, so callers never need to import ``httpx`` to handle them.
Invalid arguments are still reported with :class:`ValueError` before any request.
"""

from __future__ import annotations


class GallicaError(Exception):
    """Base exception for errors detected by gallica-sdk."""

    #: Whether repeating the same request later may succeed.
    retryable: bool = False


class GallicaAmbiguousIssueError(GallicaError, LookupError):
    """Several issues of a periodical were published on the day asked for: not a failure
    of the service. :attr:`arks` names them."""

    def __init__(self, message: str, *, arks: tuple[str, ...]) -> None:
        super().__init__(message)
        self.arks = arks


class GallicaConnectionError(GallicaError):
    """The service could not be reached (DNS, TLS, connection reset, timeout).

    ``retryable``, except when the certificate of the server was refused: that is the
    configuration of this machine.
    """

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class GallicaHTTPError(GallicaError):
    """The service answered with an HTTP error status."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        url: str,
        reference: str | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.url = url
        #: Error reference returned by the service, useful when reporting a problem.
        self.reference = reference
        #: Short service-provided explanation, when one was returned.
        self.detail = detail


class GallicaNotFoundError(GallicaHTTPError):
    """The requested document, view or resource does not exist (HTTP 404)."""


class GallicaGoneError(GallicaHTTPError):
    """The document was withdrawn and is no longer available online (HTTP 410)."""


class GallicaRedirectError(GallicaHTTPError):
    """The service redirects to something else than the resource requested.

    A redirection is followed only within the gateway and towards the same document
    and view. Otherwise nothing is fetched: :attr:`location` is the target and
    :attr:`ark` the name of the document it points to, when it names one (an ARK
    replaced by another, for instance). Request that document explicitly if it suits.
    """

    def __init__(
        self, message: str, *, status_code: int, url: str, location: str, ark: str | None
    ) -> None:
        super().__init__(message, status_code=status_code, url=url)
        self.location = location
        self.ark = ark


class GallicaAccessError(GallicaHTTPError):
    """Access to the document is restricted (HTTP 401 or 403)."""


class GallicaNoOcrError(GallicaHTTPError):
    """The document has no OCR, so no ALTO: the service answers HTTP 500, the pagination
    says ``hasContent=false`` and the view has no text. Not an incident: asking again
    is useless."""


class GallicaBlockedError(GallicaAccessError):
    """The request was intercepted by an anti-bot challenge instead of the service."""


class GallicaRateLimitError(GallicaHTTPError):
    """The service asked the client to slow down (HTTP 429) for longer than allowed."""

    retryable = True

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        url: str,
        retry_after: float | None = None,
        reference: str | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            url=url,
            reference=reference,
            detail=detail,
        )
        #: Seconds the service asked to wait, when it said so.
        self.retry_after = retry_after


class GallicaServerError(GallicaHTTPError):
    """The service failed with an HTTP 5xx status.

    Only 502, 503 and 504 are transient and ``retryable``. The gateway also answers
    with a 500 an invalid query, or the ALTO of a document without OCR
    (:class:`GallicaNoOcrError`): those do not change on retry, so a 500 is not
    ``retryable``.
    """

    @property
    def retryable(self) -> bool:  # type: ignore[override]
        return self.status_code in (502, 503, 504)


class GallicaResponseError(GallicaError):
    """The service answered successfully but the payload is not what was expected."""

    #: The body as received, when an ALTO file was refused: what it holds can still be
    #: read without the SDK. ``None`` for the other services.
    content: bytes | None = None


class GallicaIdentityError(GallicaResponseError):
    """The response is about another resource than the one requested, or, in strict
    mode, does not say which resource it is about."""

    def __init__(self, message: str, *, evidence: object) -> None:
        super().__init__(message)
        #: The :class:`~gallica.identity.IdentityEvidence` behind the refusal.
        self.evidence = evidence


class GallicaQueryError(GallicaResponseError):
    """The service rejected a search query and returned a diagnostic."""


class GallicaIncompleteResultsError(GallicaResponseError):
    """A paginated traversal ended before reaching the number of results announced."""

    def __init__(self, message: str, *, expected: int, received: int) -> None:
        super().__init__(message)
        self.expected = expected
        self.received = received
