"""Generative tests (roadmap A2): every parser either returns a valid model or
raises its own typed error, whatever it is given. Non-finite numbers are never
accepted."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from fake_alto import alto
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from gallica import GallicaResponseError, ResourceRef
from gallica.ark import normalize_ark
from gallica.formats.alto import AltoFormatError, read_alto
from gallica.formats.image import ImageFormatError, read_image_header
from gallica.formats.text import TextFormatError, decode_text
from gallica.identity import (
    IdentityStatus,
    alto_identity,
    image_info_identity,
    pagination_identity,
)
from gallica.parsing import (
    fix_declared_encoding,
    parse_content_search,
    parse_oai_record,
    parse_pagination,
    parse_sru,
    plain_text,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"
SETTINGS = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


# Bytes that look like the real thing more often than random bytes do: a real
# response with a slice replaced by arbitrary bytes.
def _mutations(seed: bytes) -> st.SearchStrategy[bytes]:
    return st.tuples(st.integers(0, len(seed)), st.integers(0, 64), st.binary(max_size=64)).map(
        lambda t: seed[: t[0]] + t[2] + seed[t[0] + t[1] :]
    )


def _inputs(*seeds: bytes) -> st.SearchStrategy[bytes]:
    return st.one_of(st.binary(max_size=512), *(_mutations(seed) for seed in seeds))


def _numbers_are_finite(model: object) -> None:
    """No float anywhere in a parsed model may be NaN or infinite."""
    seen: set[int] = set()

    def walk(value: object) -> None:
        if id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, float):
            assert math.isfinite(value), model
        elif isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif hasattr(value, "__dataclass_fields__"):
            for name in value.__dataclass_fields__:
                walk(getattr(value, name))

    walk(model)


def _total(
    parser: Callable[[bytes], object], errors: tuple[type[Exception], ...], body: bytes
) -> None:
    try:
        model = parser(body)
    except errors:
        return
    _numbers_are_finite(model)


SRU = (FIXTURES / "sru_search.xml").read_bytes()
OAI = (FIXTURES / "oairecord.xml").read_bytes()
PAGINATION = (FIXTURES / "pagination.xml").read_bytes()
POSITIONS = (FIXTURES / "content_search_positions.xml").read_bytes()
ALTO = (FIXTURES / "alto_prod.xml").read_bytes()


@SETTINGS
@given(_inputs(SRU))
def test_sru(body: bytes) -> None:
    _total(lambda b: parse_sru(b, fallback_query="q"), (GallicaResponseError,), body)


@SETTINGS
@given(_inputs(OAI))
def test_oai_record(body: bytes) -> None:
    _total(lambda b: parse_oai_record(b, ark="bpt6k5738219s"), (GallicaResponseError,), body)


@SETTINGS
@given(_inputs(PAGINATION))
def test_pagination(body: bytes) -> None:
    def parse(b: bytes) -> object:
        pagination = parse_pagination(b)
        orders = [page.order for page in pagination.pages]
        assert orders == list(range(1, len(orders) + 1))
        assert pagination.image_views >= 0
        return pagination

    _total(parse, (GallicaResponseError,), body)


@SETTINGS
@given(_inputs(POSITIONS))
def test_content_search(body: bytes) -> None:
    _total(lambda b: parse_content_search(b, fallback_query="q"), (GallicaResponseError,), body)


@SETTINGS
@given(_inputs(ALTO, alto(3)))
def test_alto(body: bytes) -> None:
    def parse(b: bytes) -> object:
        page = read_alto(fix_declared_encoding(b))
        assert page.width > 0 and page.height > 0
        return page

    _total(parse, (AltoFormatError,), body)


@SETTINGS
@given(_inputs(b"\xff\xd8\xff\xe0", b"\x89PNG\r\n\x1a\n", b"RIFF\x00\x00\x00\x00WEBPVP8 "))
def test_image_header(body: bytes) -> None:
    def parse(b: bytes) -> object:
        header = read_image_header(b)
        assert header.width > 0 and header.height > 0
        return header

    _total(parse, (ImageFormatError,), body)


@SETTINGS
@given(
    st.one_of(st.binary(max_size=256), st.text(max_size=256).map(str.encode)),
    st.sampled_from(
        [
            None,
            "text/plain",
            "text/plain; charset=utf-8",
            "text/plain;charset=ISO-8859-1",
            "text/html",
            "application/json",
            "text/plain; charset=nope",
        ]
    ),
)
def test_text(body: bytes, content_type: str | None) -> None:
    try:
        decoded = decode_text(body, content_type)
    except TextFormatError:
        return
    assert "�" not in decoded.text or "�".encode() in body


@SETTINGS
@given(st.text(max_size=200))
def test_plain_text_never_fails(raw: str) -> None:
    assert isinstance(plain_text(raw), str)


ARK_NAME = st.from_regex(re.compile(r"[a-z]{2,5}[0-9][a-z0-9]{1,12}"), fullmatch=True)


@SETTINGS
@given(st.text(max_size=80))
def test_normalize_ark(value: str) -> None:
    try:
        name = normalize_ark(value)
    except ValueError:
        return
    assert normalize_ark(name) == name


@SETTINGS
@given(
    ARK_NAME,
    st.one_of(st.none(), st.integers(1, 9999)),
    st.one_of(st.none(), st.integers(1, 999)),
    st.sampled_from([None, ".item", ".texteBrut", ".thumbnail", ".highres"]),
)
def test_resource_ref_round_trip(
    name: str, view: int | None, count: int | None, suffix: str | None
) -> None:
    ref = ResourceRef(ark=name, view=view, view_count=count if view else None, suffix=suffix)
    parsed = ResourceRef.parse(ref.permalink(), verify_check_character=False)
    assert parsed == ref
    assert parsed.permalink() == ref.permalink()


@SETTINGS
@given(st.text(max_size=80))
def test_resource_ref_errors_are_value_errors(value: str) -> None:
    try:
        ResourceRef.parse(value)
    except ValueError:
        pass


@SETTINGS
@given(ARK_NAME, st.integers(1, 99999), st.integers(1, 99999))
def test_identity_of_a_view_is_the_view(name: str, asked: int, served: int) -> None:
    base = f"https://openapi.bnf.fr/iiif/image/v3/ark:/12148/{name}"
    status = image_info_identity(f"{base}/f{served}", name, asked).status
    assert status is (IdentityStatus.VERIFIED if asked == served else IdentityStatus.CONTRADICTED)
    alto_status = alto_identity(None, f"{served:08d}.tif", None, name, asked).status
    assert alto_status is (
        IdentityStatus.VERIFIED if asked == served else IdentityStatus.CONTRADICTED
    )


@SETTINGS
@given(ARK_NAME, ARK_NAME)
def test_identity_of_a_document_is_the_document(asked: str, served: str) -> None:
    status = pagination_identity(served, asked).status
    assert status is (IdentityStatus.VERIFIED if asked == served else IdentityStatus.CONTRADICTED)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_non_finite_ocr_quality_is_refused(value: str) -> None:
    body = re.sub(rb"<nqamoyen>[^<]*</nqamoyen>", f"<nqamoyen>{value}</nqamoyen>".encode(), OAI)
    with pytest.raises(GallicaResponseError):
        parse_oai_record(body, ark="bpt6k5738219s")


@pytest.mark.parametrize(
    "parse",
    [
        lambda b: parse_pagination(b),
        lambda b: parse_oai_record(b, ark="bpt6k5738219s"),
        lambda b: parse_sru(b, fallback_query="q"),
        lambda b: parse_content_search(b, fallback_query="q"),
    ],
)
def test_unknown_declared_encoding_is_a_response_error(parse: Callable[[bytes], object]) -> None:
    # Found by Hypothesis: the XML parser raised LookupError.
    with pytest.raises(GallicaResponseError):
        parse(b'<?xml version="1.0" encoding="TF-8"?><x/>')
    with pytest.raises(AltoFormatError):
        read_alto(b'<?xml version="1.0" encoding="TF-8"?><alto/>')
