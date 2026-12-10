from __future__ import annotations

import httpx
import pytest

from gallica import Gallica, GallicaIdentityError, GallicaResponseError


class StaticTransport:
    def __init__(self, responses: dict[str, httpx.Response]) -> None:
        self.responses = responses

    def close(self) -> None:
        pass

    def get(self, url: str, *, params=None, bucket: str = "default") -> httpx.Response:
        del params, bucket
        for suffix, response in self.responses.items():
            if url.endswith(suffix):
                return response
        raise AssertionError(url)


def _response(content: bytes, *, content_type: str = "application/xml") -> httpx.Response:
    return httpx.Response(
        200,
        content=content,
        headers={"Content-Type": content_type},
        request=httpx.Request("GET", "https://gallica.bnf.fr/test"),
    )


def test_pagination_exposes_structure_and_logical_pages() -> None:
    xml = b"""<livre><structure><firstDisplayedPage>12</firstDisplayedPage><hasToc>true</hasToc><TocLocation>328</TocLocation><hasContent>true</hasContent><idUPN>NUMM-5738219</idUPN><nbVueImages>2</nbVueImages></structure><pages><page><numero>NP</numero><ordre>1</ordre><pagination_type>N</pagination_type></page><page><numero>I</numero><ordre>2</ordre><pagination_type>R</pagination_type><legend>Frontispice</legend></page></pages></livre>"""
    gallica = Gallica(
        transport=StaticTransport({"/document/pagination/gallica/1.0.0/Pagination": _response(xml)})
    )  # type: ignore[arg-type]
    pagination = gallica.document("bpt6k1").pagination()

    assert pagination.image_views == 2
    assert pagination.first_displayed_page == 12
    assert pagination.has_toc is True
    assert pagination.toc_location == 328
    assert pagination.has_content is True
    assert pagination.digital_id == "NUMM-5738219"
    assert pagination.pages[1].number == "I"
    assert pagination.pages[1].order == 2
    assert pagination.pages[1].pagination_type == "R"
    assert pagination.pages[1].legend == "Frontispice"
    assert gallica.document("bpt6k1").page_count() == 2


def test_pagination_rejects_invalid_page_order() -> None:
    xml = b"<livre><structure><nbVueImages>1</nbVueImages></structure><pages><page><ordre>zero</ordre></page></pages></livre>"
    gallica = Gallica(
        transport=StaticTransport({"/document/pagination/gallica/1.0.0/Pagination": _response(xml)})
    )  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="ordre"):
        gallica.document("bpt6k1").pagination()


def test_toc_accepts_legacy_html() -> None:
    response = _response(
        b"<!DOCTYPE html><html><body>table</body></html>", content_type="text/html"
    )
    gallica = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": response}))  # type: ignore[arg-type]
    toc = gallica.document("bpt6k1").toc()
    assert toc.format == "html"
    assert toc.well_formed is None
    assert "table" in toc.raw


def test_toc_accepts_well_formed_tei_xml() -> None:
    response = _response(b"<TEI.2><text><body><div0 type='TdM'/></body></text></TEI.2>")
    gallica = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": response}))  # type: ignore[arg-type]
    toc = gallica.document("bpt6k1").toc()
    assert toc.format == "tei"
    assert toc.well_formed is True
    assert "TEI.2" in toc.raw


def test_toc_preserves_recognizable_but_malformed_tei() -> None:
    response = _response(b"<?xml version='1.0'?><TEI.2><text>unescaped & value</text></TEI.2>")
    gallica = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": response}))  # type: ignore[arg-type]
    toc = gallica.document("bpt6k1").toc()
    assert toc.format == "tei"
    assert toc.well_formed is False
    assert "unescaped & value" in toc.raw


def test_toc_rejects_unrecognized_malformed_payload() -> None:
    response = _response(b"<results><broken")
    gallica = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": response}))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="neither recognizable HTML nor TEI"):
        gallica.document("bpt6k1").toc()


def test_toc_rejects_unexpected_xml() -> None:
    response = _response(b"<results/>")
    gallica = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": response}))  # type: ignore[arg-type]
    with pytest.raises(GallicaResponseError, match="unexpected XML root"):
        gallica.document("bpt6k1").toc()


def test_tei_toc_entries_point_to_views() -> None:
    from pathlib import Path

    from gallica.identity import IdentityStatus

    body = (Path(__file__).resolve().parent / "fixtures" / "gateway" / "toc.xml").read_bytes()
    gallica = Gallica(
        transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": _response(body)})
    )  # type: ignore[arg-type]
    toc = gallica.document("bpt6k5738219s").toc()
    assert [(e.title, e.page_label, e.view, e.level, e.entry_id) for e in toc.entries] == [
        ("LA PLAGE D'ETRETAT", "1", 14, 1, "int.000001"),
        ("UNE HISTOIRE DE PIANO", "245", 258, 1, "int.000002"),
    ]
    assert toc.identity is not None and toc.identity.status is IdentityStatus.PARTIAL
    other = Gallica(transport=StaticTransport({"/document/tdm/gallica/1.0.0/Toc": _response(body)}))  # type: ignore[arg-type]
    with pytest.raises(GallicaIdentityError):
        other.document("bpt6k1234567x").toc()


def test_tei_toc_structure() -> None:
    import xml.etree.ElementTree as ET

    from gallica.formats.toc import TocFormatError, read_tei_toc

    tei = ET.fromstring(
        '<TEI.2><text id="tdm.12"><body><div0><table>'
        '<row><cell><seg n="a">Partie <hi>I</hi></seg></cell></row>'
        "<div1><table>"
        '<row><cell><seg n="b">Chapitre</seg></cell><cell><xref from="FOREIGN (12/000003.TIF)">ii</xref></cell></row>'
        '<row><cell><seg n="c"> </seg></cell><cell><xref from="FOREIGN (12/000004.TIF)">iii</xref></cell></row>'
        '<row><cell><seg n="d">Sans lien lisible</seg></cell><cell><xref from="page 5">5</xref></cell></row>'
        "</table></div1></table></div0></body></text></TEI.2>"
    )
    toc = read_tei_toc(tei)
    assert toc.document_number == "12" and toc.target_numbers == ("12", "12")
    assert [(e.title, e.view, e.level, e.page_label) for e in toc.entries] == [
        ("Partie I", None, 1, None),
        ("Chapitre", 3, 2, "ii"),
        ("", 4, 2, "iii"),  # a link without a title is not lost
        ("Sans lien lisible", None, 2, "5"),
    ]
    with pytest.raises(TocFormatError, match="view 0"):
        read_tei_toc(
            ET.fromstring('<TEI><row><seg>x</seg><xref from="FOREIGN (1/000000.TIF)"/></row></TEI>')
        )


def test_toc_identity() -> None:
    from gallica.identity import IdentityStatus, toc_identity

    assert toc_identity("5738219", ("5738219",), "bpt6k5738219s").status is IdentityStatus.PARTIAL
    assert toc_identity("5738219", ("1",), "bpt6k5738219s").signals == (
        "text/@id=tdm.5738219",
        "xref=1",
    )
    assert toc_identity("1", (), "bpt6k5738219s").status is IdentityStatus.CONTRADICTED
    assert toc_identity(None, (), "bpt6k5738219s").status is IdentityStatus.UNVERIFIABLE
    assert toc_identity(None, ("2", "1", "2"), "bpt6k5738219s").signals == ("xref=1,2",)
    assert toc_identity("1", ("1",), "cb344551004").status is IdentityStatus.UNVERIFIABLE


def test_tei_toc_edges() -> None:
    import xml.etree.ElementTree as ET

    from gallica.formats.toc import TocFormatError, read_tei_toc

    def toc(body: str) -> str:
        return f"<TEI.2><text>{body}</text></TEI.2>"

    row = '<row><cell><seg n="e1">{title}</seg></cell><cell><xref from="FOREIGN (1/{image}.TIF)">p</xref></cell></row>'
    first = read_tei_toc(ET.fromstring(toc(row.format(title="Début", image="000001"))))
    assert first.document_number is None
    assert [(e.title, e.view, e.level, e.entry_id) for e in first.entries] == [
        ("Début", 1, 1, "e1")
    ]
    nested = read_tei_toc(
        ET.fromstring(toc("<div1>" + row.format(title="A", image="000002") + "</div1>"))
    )
    assert nested.entries[0].level == 2
    with pytest.raises(TocFormatError, match="points to view 0"):
        read_tei_toc(ET.fromstring(toc(row.format(title="Zéro", image="000000"))))
    untitled = '<row><cell>sans titre</cell></row><row><cell><seg n="e2"> </seg></cell></row>'
    assert read_tei_toc(ET.fromstring(toc(untitled))).entries == ()


def test_toc_of_a_sound_recording() -> None:
    """The table of a record used to look empty (bpt6k127780h)."""
    from pathlib import Path

    from gallica.formats.toc import read_tei_toc

    body = (Path(__file__).resolve().parent / "fixtures" / "gateway" / "sound_toc.xml").read_bytes()
    import xml.etree.ElementTree as ET

    toc = read_tei_toc(ET.fromstring(body))
    side_a = ("Bidil", "Disque 1 : Bidil", "Face A : Bidil")
    assert [(e.title, e.section, e.level) for e in toc.entries[:2]] == [
        ("", side_a, 3),
        ("Plage 1 : duree= 00:01:55", side_a, 3),
    ]
    assert len(toc.entries) == 4 and toc.unread_links == 0
    (track,) = toc.entries[1].targets
    assert (track.label, track.view, track.media, track.file) == (
        "Ecouter", None, "audio", "000001.mp3",
    )


def test_toc_index_entries_and_nested_lists() -> None:
    import xml.etree.ElementTree as ET

    from gallica.formats.toc import read_tei_toc

    def link(view: int, label: str) -> str:
        return f'<xref from="FOREIGN (12/{view:06d}.TIF)">{label}</xref>'

    toc = read_tei_toc(
        ET.fromstring(
            "<TEI.2><text><body><div0><head>INDEX</head><table><row><cell><seg>Dupont (Jean)</seg>"
            f"</cell><cell>{link(9, '1')}, {link(115, '107')}, {link(253, '245')}</cell></row></table>"
            f"<list><item><seg>Livre I</seg>{link(3, 'I')}<list><item><seg>Chapitre 1</seg>"
            f"{link(4, 'II')}</item></list></item></list></div0>"
            f"<p>Voir {link(5, 'III')}</p></body></text></TEI.2>"
        )
    )
    index, book, chapter = toc.entries
    assert [target.view for target in index.targets] == [9, 115, 253]
    assert (index.view, index.page_label, index.section) == (9, "1", ("INDEX",))
    assert (book.title, book.level, len(book.targets)) == ("Livre I", 1, 1)
    assert (chapter.title, chapter.level, chapter.view) == ("Chapitre 1", 2, 4)
    assert toc.unread_links == 1  # the link of the paragraph belongs to no entry


def test_views_of_a_page_or_folio() -> None:
    """Numbers as served: pages (``A``), folios (``F``, btv1b60007960), ``NP``."""
    from gallica.parsing import parse_pagination

    numbers = ["Plat supérieur", "Ir", "Iv", "1r", "1v", "NP", "1r"]
    pages = "".join(
        f"<page><numero>{number}</numero><ordre>{rank}</ordre>"
        "<pagination_type>F</pagination_type></page>"
        for rank, number in enumerate(numbers, start=1)
    )
    pagination = parse_pagination(
        f"<livre><structure><nbVueImages>7</nbVueImages></structure><pages>{pages}</pages></livre>"
    )
    assert pagination.views_of("Iv") == (3,)
    assert pagination.views_of(" 1 R ") == (4, 7)
    assert pagination.views_of("plat supérieur") == (1,)
    assert pagination.views_of("2r") == ()
