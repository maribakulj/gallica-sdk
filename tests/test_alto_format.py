"""ALTO pages are checked for structure and geometry (``gallica.formats.alto``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_alto import alto

from gallica.formats.alto import AltoFormatError, read_alto
from gallica.parsing import fix_declared_encoding

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gateway"


@pytest.mark.parametrize("name", ["alto_prod.xml", "iiif_alto.xml"])
def test_real_alto_pages(name: str) -> None:
    page = read_alto(fix_declared_encoding((FIXTURES / name).read_bytes()))
    assert (page.alto_id, page.file_name, page.page_id) == (
        "alto.5738219",
        "00000010.tif",
        "PAG_00000010",
    )
    assert (page.width, page.height, page.measurement_unit) == (1252, 2103, "pixel")
    assert page.processing_date == "2009-10-02"
    assert page.words >= 1


def test_loc_namespace_is_accepted() -> None:
    body = alto().replace(
        b"http://bibnum.bnf.fr/ns/alto_prod", b"http://www.loc.gov/standards/alto/ns-v4#"
    )
    assert read_alto(body).namespace.endswith("ns-v4#")


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"<alto", "not valid XML"),
        (b"<results/>", "unexpected root"),
        (b"<alto/>", "namespace"),
        (alto().replace(b"<Page ", b"<Pag ").replace(b"</Page>", b"</Pag>"), "0 Page"),
        (alto().replace(b'WIDTH="1000"', b'WIDTH="0"'), "positive WIDTH"),
        (alto().replace(b'ID="S1"', b'ID="TB1"'), "duplicate ID"),
        (
            alto().replace(b'HPOS="10" VPOS="10" WIDTH="40"', b'HPOS="-1" VPOS="10" WIDTH="40"'),
            "negative",
        ),
        (
            alto().replace(b'HPOS="10" VPOS="10" WIDTH="40"', b'HPOS="990" VPOS="10" WIDTH="40"'),
            "outside the page",
        ),
        (alto().replace(b'WC="0.9"', b'WC="1.5"'), "WC"),
        (alto().replace(b'WC="0.9"', b'WC="nan"'), "not finite"),
        (alto().replace(b'WC="0.9"', b'WC="high"'), "not a number"),
    ],
)
def test_invalid_pages(body: bytes, reason: str) -> None:
    with pytest.raises(AltoFormatError, match=reason):
        read_alto(body)


def test_both_alto_routes_give_the_same_words() -> None:
    """RequestDigitalElement serves UTF-8 declared ISO-8859-1; …/f<n>/alto.xml serves
    real ISO-8859-1. After decoding, the words must be the same (roadmap E11)."""
    import xml.etree.ElementTree as ET

    def words(name: str) -> list[tuple[str | None, ...]]:
        root = ET.fromstring(fix_declared_encoding((FIXTURES / name).read_bytes()))
        return [
            tuple(
                element.get(key)
                for key in ("ID", "CONTENT", "HPOS", "VPOS", "WIDTH", "HEIGHT", "WC")
            )
            for element in root.iter()
            if element.tag.endswith("}String")
        ]

    request_digital_element, presentation = words("alto_prod.xml"), words("iiif_alto.xml")
    assert request_digital_element == presentation
    assert ("PAG_00000010_ST000002", "D'ÉTRETAT") == request_digital_element[1][:2]
    assert (FIXTURES / "alto_prod.xml").read_bytes() != (FIXTURES / "iiif_alto.xml").read_bytes()
