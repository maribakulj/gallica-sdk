"""Redirections: never another document, another view or another host in silence."""

from __future__ import annotations

import httpx
import pytest

from gallica import (
    GallicaBlockedError,
    GallicaRedirectError,
    GallicaResponseError,
    RateLimiter,
    Transport,
)

from ._support import DOC, VIEW, Handler, client, fixture

OTHER = "bpt6k6361334q"


def _redirect(location: str, body: bytes = b"TEXTE D'UN AUTRE DOCUMENT") -> Handler:
    """The first request is redirected; what it leads to answers 200."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(303, headers={"Location": location})
        return httpx.Response(200, content=body, headers={"Content-Type": "text/plain"})

    return handler


@pytest.mark.parametrize(
    ("location", "ark"),
    [
        (f"/texte/brut/gallica/1.0.0/ark:/12148/{OTHER}/f{VIEW}.texteBrut", OTHER),
        (f"/texte/brut/gallica/1.0.0/ark:/12148/{DOC}/f{VIEW + 1}.texteBrut", DOC),
        (f"https://example.org/ark:/12148/{DOC}/f{VIEW}.texteBrut", DOC),
        (f"http://openapi.bnf.fr/ark:/12148/{DOC}/f{VIEW}.texteBrut", DOC),
        (f"https://openapi.bnf.fr:8443/ark:/12148/{DOC}/f{VIEW}.texteBrut", DOC),
        ("/accueil", None),
    ],
)
def test_text_of_something_else_is_refused(location: str, ark: str | None) -> None:
    gallica = client(_redirect(location))
    with pytest.raises(GallicaRedirectError) as caught:
        gallica.document(DOC).page(VIEW).text()
    assert caught.value.status_code == 303 and caught.value.ark == ark
    assert str(httpx.URL(caught.value.location).path) == httpx.URL(location).path
    assert caught.value.retryable is False


def test_alto_of_another_document_is_refused() -> None:
    gallica = client(
        _redirect(f"/texte/ocr/gallica/1.0.0/RequestDigitalElement?O={OTHER}&E=ALTO&Deb={VIEW}")
    )
    with pytest.raises(GallicaRedirectError) as caught:
        gallica.document(DOC).page(VIEW).alto()
    assert caught.value.ark == OTHER


def test_control_same_resource_is_followed() -> None:
    location = f"/texte/v2/ark:/12148/{DOC}/f{VIEW}.texteBrut"
    gallica = client(_redirect(location, fixture("text_view.txt")))
    assert gallica.document(DOC).page(VIEW).text() == "PLAGE D'ÉTRETAT"


def test_a_client_that_follows_redirections_does_not_bypass_the_check() -> None:
    http = httpx.Client(
        transport=httpx.MockTransport(_redirect(f"https://example.org/ark:/12148/{OTHER}")),
        follow_redirects=True,
    )
    with pytest.raises(GallicaRedirectError):
        Transport(client=http, intervals={}).get(f"https://openapi.bnf.fr/ark:/12148/{DOC}")


def test_each_redirection_is_paced() -> None:
    waits: list[float] = []
    limiter = RateLimiter({"global": 2.0}, image_bytes_per_minute=None, sleeper=waits.append)
    http = httpx.Client(transport=httpx.MockTransport(_redirect("https://openapi.bnf.fr/b")))
    Transport(client=http, limiter=limiter).get("http://openapi.bnf.fr/a")
    assert len(waits) == 1 and 1.5 < waits[0] <= 2.0


def test_redirection_to_a_challenge_and_loops() -> None:
    with pytest.raises(GallicaBlockedError):
        client(_redirect("/search/altcha")).document(DOC).page(VIEW).text()

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": str(request.url)})

    with pytest.raises(GallicaResponseError, match="too many redirects"):
        client(loop).document(DOC).page(VIEW).text()
