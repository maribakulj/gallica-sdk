from __future__ import annotations

import httpx
import pytest
from fake_alto import alto as fake_alto

from gallica import Gallica, Transport
from gallica.exceptions import GallicaResponseError
from gallica.parsing import fix_declared_encoding, parse_content_search, plain_text
from gallica.routes import GATEWAY_URL, Routes


@pytest.mark.parametrize(
    "base_url",
    [
        "https://",
        "https:// ",
        "https://a?x=1",
        "https://a#top",
        "https://user:secret@a",
        "ftp://openapi.bnf.fr",
        "openapi.bnf.fr",
        "https://a:notaport",
    ],
)
def test_invalid_base_urls_are_rejected(base_url: str) -> None:
    with pytest.raises(ValueError, match="base_url"):
        Routes(base_url)


def test_base_url_override_is_used_for_every_request() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(
            200,
            content=fake_alto(int(request.url.params.get("Deb", 1))),
            headers={"Content-Type": "text/xml"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gallica = Gallica(
        transport=Transport(client=client, intervals={}, sleeper=lambda _: None),
        base_url="http://localhost:8080/mirror/",
    )
    gallica.document("bpt6k5738219s").page(3).alto()

    assert str(seen[0]) == (
        "http://localhost:8080/mirror/texte/ocr/gallica/1.0.0/RequestDigitalElement"
        "?O=bpt6k5738219s&E=ALTO&Deb=3"
    )


def test_default_routes_use_the_gateway() -> None:
    assert Routes().sru == f"{GATEWAY_URL}/recherche/sru/gallica/1.0.0/sru"


def test_encoding_fix_handles_a_byte_order_mark() -> None:
    body = b'\xef\xbb\xbf<?xml version="1.0" encoding="ISO-8859-1"?><a>\xc3\xa9</a>'
    assert (
        fix_declared_encoding(body)
        == b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?><a>\xc3\xa9</a>'
    )


def test_genuine_latin1_is_left_untouched() -> None:
    body = b"<?xml version='1.0' encoding='ISO-8859-1'?><a>\xe9</a>"
    assert fix_declared_encoding(body) == body


def test_plain_text_normalizes_windows_line_endings() -> None:
    assert plain_text("a\r\nb<br/>\r\nc<br/></BR>d") == "a\nb\nc\fd"


def test_content_search_json_requires_items_when_results_are_announced() -> None:
    with pytest.raises(GallicaResponseError, match="items"):
        parse_content_search(b'{"countResults": 3}', fallback_query="x")


def test_content_search_json_items_are_parsed() -> None:
    payload = b'{"countResults": 1, "items": [{"id": "PAG_12", "content": "la <span>mer</span>"}]}'
    results = parse_content_search(payload, fallback_query="mer")

    assert results.total == 1
    assert results.items[0].page_id == "PAG_12"
    assert results.items[0].content_html == "la <span>mer</span>"


def test_gateway_layout_is_written_once() -> None:
    """Service paths and public hosts live in gallica.routes only (roadmap H)."""
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "src" / "gallica"
    needles = ("/1.0.0", "openapi.bnf.fr", "gallica.bnf.fr", "catalogue.bnf.fr")
    offenders = [
        f"{path.relative_to(source)}:{number}"
        for path in sorted(source.rglob("*.py"))
        if path.name != "routes.py"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if any(needle in line for needle in needles)
        and not line.lstrip().startswith(("#", "``", ">>>"))
        and "``" not in line
    ]
    assert offenders == []


def test_paths_and_permalinks() -> None:
    from gallica.routes import PATHS, Routes, permalink

    routes = Routes("https://example.test/")
    assert routes.text_view("bpt6k1", 3) == "https://example.test" + PATHS["text_view"].format(
        ark="bpt6k1", view=3
    )
    assert routes.precomputed_image("b", 2, "lowres").endswith("/ark:/12148/b/f2.lowres")
    assert permalink("bpt6k5738219s") == "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s"
    assert (
        permalink("bpt6k5738219s", 10) == "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item"
    )
    assert all(path.startswith("/") and "1.0.0" in path for path in PATHS.values())
