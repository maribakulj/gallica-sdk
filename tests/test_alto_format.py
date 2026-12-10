"""ALTO pages are checked for structure and geometry (``gallica.formats.alto``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fake_alto import alto

from gallica import AltoBox, AltoPage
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
    assert len(page.words) >= 1
    assert page.software == "Isako © - Document Conversion System [DCS]® 1.0.5.4"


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


def _hyphens() -> AltoPage:
    return read_alto(fix_declared_encoding((FIXTURES / "alto_hyphens.xml").read_bytes()))


def test_a_word_cut_by_a_line_break_is_joined() -> None:
    """The BnF writes the hyphen twice, in CONTENT and in HYP, and the punctuation in
    SUBS_CONTENT (view 60 of bpt6k5738219s)."""
    page = _hyphens()
    assert (len(page.blocks), len(page.lines), len(page.words)) == (8, 24, 146)
    joined, printed = page.text(), page.text(join_hyphens=False)
    assert "nouveau" in joined and "consentir." in joined
    assert "nou-" not in joined and "\nveau" not in joined
    assert "nou-\nveau" in printed and "con-\nsentir." in printed
    assert "--" not in printed
    # Joining moves two halves and loses nothing else.
    assert joined.replace("\n", " ").split() == [
        word.full_text if word.part == 1 else word.text for word in page.words if word.part != 2
    ]


def test_words_have_a_place_and_a_confidence() -> None:
    page = _hyphens()
    (first,) = [word for word in page.words if word.text == "nou-"]
    assert (first.part, first.full_text, first.confidence) == (1, "nouveau", 0.99)
    assert first.box == AltoBox(828, 469, 85, 24) and first.alto_id == "PAG_00000060_ST000029"
    assert page.mean_confidence is not None and 0.9 < page.mean_confidence <= 1


def _lines(*lines: str) -> AltoPage:
    inside = "".join(f"<TextLine>{line}</TextLine>" for line in lines)
    body = (
        '<alto xmlns="http://www.loc.gov/standards/alto/ns-v3#"><Layout><Page WIDTH="9" HEIGHT="9">'
        f"<PrintSpace><TextBlock>{inside}</TextBlock></PrintSpace></Page></Layout></alto>"
    )
    return read_alto(body.encode())


_PART1 = '<String CONTENT="nou" SUBS_TYPE="HypPart1" SUBS_CONTENT="nouveau"/><HYP CONTENT="-"/>'
_PART2 = '<String CONTENT="veau" SUBS_TYPE="HypPart2" SUBS_CONTENT="nouveau"/>'


def test_hyphens_of_the_standard() -> None:
    """Elsewhere CONTENT has no hyphen: HYP alone gives it."""
    page = _lines(_PART1, _PART2 + '<SP/><String CONTENT="livre"/>')
    assert page.text() == "nouveau\nlivre"
    assert page.text(join_hyphens=False) == "nou-\nveau livre"
    assert _lines(_PART1, _PART2).text() == "nouveau"


def test_half_a_word_stays_as_printed() -> None:
    """The other half is on another page: it is not written twice."""
    assert _lines(_PART1).text() == "nou-"
    assert _lines(_PART2).text() == "veau"
    other = _PART2.replace('SUBS_CONTENT="nouveau"', 'SUBS_CONTENT="cerveau"')
    assert _lines(_PART1, other).text() == "nou-\nveau"


def test_spaces_come_from_the_file() -> None:
    spaced = '<String CONTENT="l\'"/><String CONTENT="eau"/><SP/><String CONTENT="claire"/>'
    assert _lines(spaced).text() == "l'eau claire"
    assert _lines('<String CONTENT="sans"/><String CONTENT="SP"/>').text() == "sans SP"


def test_a_blank_page_has_no_text_and_no_confidence() -> None:
    page = _lines()
    assert (page.text(), page.mean_confidence, page.words) == ("", None, ())
