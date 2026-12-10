"""Exact behaviour of the pure parsers at their boundaries (roadmap A2).

These tests pin each error message, each limit and each byte offset, so that a
change in ``gallica.formats`` or ``gallica.identity`` that alters behaviour
fails a test (mutation score, roadmap § 6).
"""

from __future__ import annotations

import struct

import pytest
from fake_alto import alto
from fake_images import jpeg, png

from gallica.formats.alto import AltoFormatError, read_alto
from gallica.formats.image import ImageFormatError, read_image_header
from gallica.formats.text import TextFormatError, decode_text, media_type
from gallica.identity import (
    IdentityStatus,
    alto_identity,
    content_search_identity,
    image_info_identity,
    issues_identity,
    manifest_identity,
    pagination_identity,
    record_identity,
)

SOI, EOI = b"\xff\xd8", b"\xff\xd9"


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(payload) + 2) + payload


def _sof(marker: int, width: int, height: int) -> bytes:
    return _segment(marker, struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00")


# --- JPEG -----------------------------------------------------------------

SOF_MARKERS = (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF)


@pytest.mark.parametrize("marker", SOF_MARKERS)
def test_every_frame_header_gives_the_size(marker: int) -> None:
    header = read_image_header(SOI + _sof(marker, 640, 480) + EOI)
    assert (header.format, header.width, header.height, header.complete) == ("jpeg", 640, 480, True)


@pytest.mark.parametrize("marker", [0xC4, 0xC8, 0xCC, 0xE0, 0xFE, 0xDB])
def test_other_segments_are_not_frame_headers(marker: int) -> None:
    with pytest.raises(ImageFormatError, match="^JPEG without frame header$"):
        read_image_header(SOI + _segment(marker, b"\x00" * 9) + EOI)


def test_sizes_are_unsigned() -> None:
    header = read_image_header(SOI + _sof(0xC0, 65535, 40000) + EOI)
    assert (header.width, header.height) == (65535, 40000)


@pytest.mark.parametrize(
    "standalone", [b"\xff\x01", b"\xff\xd0", b"\xff\xd7", b"\xff\xff", b"\xff\xff\xff"]
)
def test_fill_bytes_and_standalone_markers_are_skipped(standalone: bytes) -> None:
    header = read_image_header(SOI + standalone + _sof(0xC0, 3, 2) + EOI)
    assert (header.width, header.height) == (3, 2)


def test_empty_segment_is_skipped() -> None:
    assert read_image_header(SOI + b"\xff\xe0\x00\x02" + _sof(0xC0, 3, 2) + EOI).width == 3


@pytest.mark.parametrize("length", [b"\x00\x00", b"\x00\x01"])
def test_segment_length_below_two(length: bytes) -> None:
    with pytest.raises(ImageFormatError, match="^invalid JPEG segment length$"):
        read_image_header(SOI + b"\xff\xe0" + length)


def test_byte_where_a_marker_is_expected() -> None:
    with pytest.raises(ImageFormatError, match="^JPEG marker expected$"):
        read_image_header(SOI + b"\xff\xe0\x00\x02" + b"\x00\xe0\x00\x02" + EOI)


def test_frame_header_ending_the_data_is_read() -> None:
    sof = b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", 2, 3)
    assert read_image_header(SOI + sof).width == 3


@pytest.mark.parametrize("cut", [5, 6, 7, 8])
def test_truncated_frame_header(cut: int) -> None:
    sof = (b"\xff\xc0\x00\x0b\x08" + struct.pack(">HH", 2, 3))[:cut]
    with pytest.raises(ImageFormatError, match="^JPEG without frame header$"):
        read_image_header(SOI + sof)


def test_nothing_is_read_after_start_of_scan() -> None:
    body = SOI + _segment(0xDA, b"\x00" * 4) + _sof(0xC0, 3, 2) + EOI
    with pytest.raises(ImageFormatError, match="^JPEG without frame header$"):
        read_image_header(body)


def test_reading_stops_at_the_end_marker() -> None:
    # Bytes after EOI (padding) are not segments.
    assert read_image_header(jpeg(3, 2) + b"\x00\x00\x00\x00").complete is True
    assert read_image_header(SOI + b"\xff\xd8" + _sof(0xC0, 3, 2) + EOI).width == 3


def test_end_marker() -> None:
    assert read_image_header(jpeg(3, 2) + b"\x00\x00").complete is True
    assert read_image_header(jpeg(3, 2)[:-2]).complete is False
    assert read_image_header(jpeg(3, 2)[:-1]).complete is False
    assert read_image_header(jpeg(3, 2) + b" ").complete is False


# --- PNG, WebP, GIF -------------------------------------------------------


def test_png() -> None:
    assert read_image_header(png(4_000_000_000, 7)).width == 4_000_000_000
    assert read_image_header(png(5, 7)[:24]) == read_image_header(png(5, 7)[:24])
    header = read_image_header(png(5, 7)[:24])
    assert (header.width, header.height, header.complete) == (5, 7, False)
    with pytest.raises(ImageFormatError, match="^PNG without IHDR header$"):
        read_image_header(png(5, 7)[:23])
    with pytest.raises(ImageFormatError, match="^PNG without IHDR header$"):
        read_image_header(png(5, 7)[:12] + b"IDAT" + png(5, 7)[16:])


def _webp(chunk: bytes, payload: bytes, *, extra: bytes = b"") -> bytes:
    body = b"WEBP" + chunk + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(body)) + body + extra


PAD = b"\xff" * 4
VP8 = b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", 0xC000 | 640, 0x4000 | 480) + PAD
VP8L = b"\x2f" + ((639) | (479 << 14)).to_bytes(4, "little") + b"\x00" * 5 + PAD
VP8X = b"\x00\x00\x00\x00" + (639).to_bytes(3, "little") + (479).to_bytes(3, "little") + PAD


@pytest.mark.parametrize(("chunk", "payload"), [(b"VP8 ", VP8), (b"VP8L", VP8L), (b"VP8X", VP8X)])
def test_webp(chunk: bytes, payload: bytes) -> None:
    data = _webp(chunk, payload)
    header = read_image_header(data)
    assert (header.format, header.width, header.height, header.complete) == ("webp", 640, 480, True)
    assert read_image_header(data[:-1]).complete is False
    assert read_image_header(data + b"\xff\xff").complete is True


def test_webp_errors() -> None:
    with pytest.raises(ImageFormatError, match="^WebP header truncated$"):
        read_image_header(_webp(b"VP8X", VP8X)[:29])
    assert read_image_header(_webp(b"VP8X", VP8X)[:30]).height == 480
    assert read_image_header(_webp(b"VP8X", VP8X)).height == 480
    with pytest.raises(ImageFormatError, match="^WebP VP8 frame without start code$"):
        read_image_header(_webp(b"VP8 ", VP8.replace(b"\x9d", b"\x9e")))
    with pytest.raises(ImageFormatError, match="^WebP VP8L without signature$"):
        read_image_header(_webp(b"VP8L", b"\x2e" + VP8L[1:]))
    with pytest.raises(ImageFormatError, match="^unknown WebP chunk$"):
        read_image_header(_webp(b"ALPH", VP8X))


def test_gif() -> None:
    data = b"GIF89a" + struct.pack("<HH", 30, 20)
    assert (read_image_header(data).width, read_image_header(data).complete) == (30, False)
    assert read_image_header(data + b"\x3b").complete is True
    with pytest.raises(ImageFormatError, match="^GIF header truncated$"):
        read_image_header(data[:9])


@pytest.mark.parametrize("data", [b"", b"%PDF-1.4", b"<html>"])
def test_unknown_format(data: bytes) -> None:
    with pytest.raises(ImageFormatError, match="^not a JPEG, PNG, WebP or GIF image$"):
        read_image_header(data)


@pytest.mark.parametrize("data", [png(0, 7), png(5, 0), jpeg(0, 2)])
def test_zero_size(data: bytes) -> None:
    with pytest.raises(ImageFormatError, match="^image without dimensions$"):
        read_image_header(data)


# --- Text -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("text/plain", ("text/plain", None)),
        ("Text/Plain; Charset=UTF-8", ("text/plain", "utf-8")),
        ('text/plain; charset="iso-8859-1"', ("text/plain", "iso-8859-1")),
        ("text/plain; format=flowed", ("text/plain", None)),
        ("text/plain; charset=", ("text/plain", None)),
        ("text/plain; format=flowed; charset=utf-8", ("text/plain", "utf-8")),
    ],
)
def test_media_type(header: str, expected: tuple[str, str | None]) -> None:
    assert media_type(header) == expected


@pytest.mark.parametrize(
    ("body", "content_type", "message"),
    [
        (b"x", "text/html", "HTML page instead of text"),
        (b"x", "application/xhtml+xml", "HTML page instead of text"),
        (b"x", "application/json", "content type 'application/json' instead of text/plain"),
        (b"  \n<!DOCTYPE html><p>", None, "HTML page instead of text"),
        (b"<HTML><p>", "text/plain", "HTML page instead of text"),
        (b"<Head><p>", None, "HTML page instead of text"),
        (b"<body><p>", None, "HTML page instead of text"),
        (b' {"error": "x"}', None, "JSON body instead of text"),
        (b"[1, 2]", None, "JSON body instead of text"),
        (b'<?xml version="1.0"?>broken', None, "XML document instead of text"),
        (b"<error>quota</error>", None, "XML document instead of text"),
        (b"\xe9", "text/plain; charset=utf-8", "text is not valid utf-8"),
        (b"x", "text/plain; charset=nope", "unknown charset 'nope'"),
    ],
)
def test_refused_bodies(body: bytes, content_type: str | None, message: str) -> None:
    with pytest.raises(TextFormatError) as raised:
        decode_text(body, content_type)
    assert str(raised.value) == message


@pytest.mark.parametrize(
    "body",
    [
        b"[Illisible] la suite du texte",
        b"{ accolade ouvrante en OCR",
        b"ligne<br/>ligne",
        b"<br/>",
        b'<br xmlns="http://www.w3.org/1999/xhtml"/>',
        b"<escape>x</escape>",
        b"< html n'est pas une balise",
    ],
)
def test_ocr_text_that_looks_like_markup_is_accepted(body: bytes) -> None:
    assert decode_text(body, "text/plain").text == body.decode()


def test_decoding_order() -> None:
    assert decode_text("é".encode(), None) == decode_text("é".encode(), None)
    utf8 = decode_text("é".encode(), None)
    assert (utf8.text, utf8.encoding, utf8.declared) == ("é", "utf-8", False)
    cp = decode_text(b"\x80 \xe9", None)
    assert (cp.text, cp.encoding) == ("€ é", "windows-1252")
    latin = decode_text(b"\x81\xe9", None)
    assert (latin.text, latin.encoding) == ("\x81é", "iso-8859-1")
    declared = decode_text(b"\xe9", "text/plain; charset=iso-8859-1")
    assert (declared.text, declared.encoding, declared.declared) == ("é", "iso-8859-1", True)


# --- ALTO -----------------------------------------------------------------


def _page(boxes: str, *, width: str = "1000", height: str = "1000", head: str = "") -> bytes:
    return (
        f'<alto xmlns="http://bibnum.bnf.fr/ns/alto_prod">{head}'
        f'<Layout><Page ID="P" WIDTH="{width}" HEIGHT="{height}"><PrintSpace>{boxes}'
        "</PrintSpace></Page></Layout></alto>"
    ).encode()


def test_counts() -> None:
    boxes = (
        '<TextBlock ID="B1"><TextLine ID="L1"><String ID="S1"/><SP/><String ID="S2"/></TextLine>'
        '<TextLine ID="L2"><String ID="S3"/></TextLine></TextBlock>'
        '<TextBlock ID="B2"><TextLine ID="L3"><String ID="S4"/><String ID="S5"/></TextLine></TextBlock>'
        '<Illustration ID="I1"/>'
    )
    page = read_alto(_page(boxes))
    assert (len(page.blocks), len(page.lines), len(page.words)) == (2, 3, 5)
    assert (page.width, page.height) == (1000, 1000)


def test_empty_page_has_no_text() -> None:
    page = read_alto(_page("", width="1", height="1"))
    assert (page.blocks, page.lines, page.words) == ((), (), ())
    assert (page.alto_id, page.file_name, page.measurement_unit, page.processing_date) == (
        None,
    ) * 4


@pytest.mark.parametrize(("width", "height"), [("0", "5"), ("5", "0"), ("-1", "5"), ("5", "-1")])
def test_page_size_must_be_positive(width: str, height: str) -> None:
    with pytest.raises(AltoFormatError, match="^Page has no positive WIDTH and HEIGHT$"):
        read_alto(_page("", width=width, height=height))


def test_page_size_must_be_given() -> None:
    body = _page("").replace(b' HEIGHT="1000"', b"")
    with pytest.raises(AltoFormatError, match="^Page has no positive WIDTH and HEIGHT$"):
        read_alto(body)


@pytest.mark.parametrize(
    "box",
    [
        'HPOS="0" VPOS="0" WIDTH="1010" HEIGHT="1010"',  # the 1 % tolerance, exactly
        'HPOS="0.5" VPOS="0.5" WIDTH="1" HEIGHT="1"',
        'WIDTH="1010" HEIGHT="1010"',  # missing positions count as 0
        'HPOS="1010" VPOS="1010"',  # missing sizes count as 0
        'HPOS="0" VPOS="0" WIDTH="0" HEIGHT="0" WC="0"',
        'HPOS="0" VPOS="0" WIDTH="0" HEIGHT="0" WC="1"',
    ],
)
def test_boxes_at_the_limits_are_accepted(box: str) -> None:
    assert read_alto(_page(f'<String ID="S" {box}/>')).width == 1000


@pytest.mark.parametrize(
    "box",
    [
        'HPOS="0" VPOS="0" WIDTH="1010.5" HEIGHT="1"',
        'HPOS="0" VPOS="0" WIDTH="1" HEIGHT="1010.5"',
        'HPOS="1010" VPOS="0" WIDTH="0.5"',
        'HPOS="0" VPOS="1010" HEIGHT="0.5"',
        'HPOS="1011"',
        'VPOS="1011"',
    ],
)
def test_boxes_outside_the_page(box: str) -> None:
    with pytest.raises(AltoFormatError, match="^String S lies outside the page$"):
        read_alto(_page(f'<String ID="S" {box}/>'))


def test_messages() -> None:
    cases = [
        (b"<alto", "not valid XML"),
        (b"<results/>", "unexpected root 'results'"),
        (b"<alto/>", "unknown ALTO namespace '<none>'"),
        (b'<alto xmlns="urn:x"/>', "unknown ALTO namespace 'urn:x'"),
        (
            _page("").replace(b"<Page ", b"<Pages ").replace(b"</Page>", b"</Pages>"),
            "0 Page elements instead of one",
        ),
        (_page('<String ID="S" HPOS="-1"/>'), "String/@HPOS is negative"),
        (_page('<String ID="S" WC="1.5"/>'), "String/@WC is outside [0, 1]"),
        (_page('<String ID="S" WC="-0.1"/>'), "String/@WC is outside [0, 1]"),
        (_page('<String ID="S" HPOS="x"/>'), "String/@HPOS is not a number: 'x'"),
        (_page('<String ID="S" VPOS="inf"/>'), "String/@VPOS is not finite"),
        (_page('<String ID="P"/>'), "duplicate ID 'P'"),
        (_page('<TextLine HPOS="2000"/>'), "TextLine lies outside the page"),
    ]
    for body, message in cases:
        with pytest.raises(AltoFormatError) as raised:
            read_alto(body)
        assert str(raised.value) == message, body


def test_metadata_is_read_from_its_own_elements() -> None:
    head = (
        "stray<Description>text<MeasurementUnit>mm10</MeasurementUnit>"
        "<MeasurementUnit>pixel</MeasurementUnit>"
        "<sourceImageInformation><fileName/></sourceImageInformation>"
        "<OCRProcessing><ocrProcessingStep><processingDateTime>2009-10-02</processingDateTime>"
        "<processingDateTime>2020-01-01</processingDateTime></ocrProcessingStep></OCRProcessing>"
        "</Description>"
    )
    page = read_alto(_page("", head=head))
    assert (page.measurement_unit, page.processing_date, page.file_name) == (
        "mm10",
        "2009-10-02",
        None,
    )
    empty = read_alto(
        _page(
            "",
            head="<Description><MeasurementUnit/><processingDateTime> </processingDateTime></Description>",
        )
    )
    assert (empty.measurement_unit, empty.processing_date) == (None, None)


def test_namespaces_and_identifiers() -> None:
    page = read_alto(alto(12, "5738219"))
    assert page.namespace == "http://bibnum.bnf.fr/ns/alto_prod"
    assert (page.alto_id, page.file_name, page.page_id) == (
        "alto.5738219",
        "00000012.tif",
        "PAG_00000012",
    )


# --- Identity -------------------------------------------------------------

V, U, C = IdentityStatus.VERIFIED, IdentityStatus.UNVERIFIABLE, IdentityStatus.CONTRADICTED


def test_signals_are_kept_whatever_the_status() -> None:
    contradicted = pagination_identity("bpt6k1", "bpt6k5738219s")
    assert (contradicted.status, contradicted.signals) == (C, ("idUPN=bpt6k1",))
    verified = pagination_identity("bpt6k5738219s", "bpt6k5738219s")
    assert (verified.status, verified.signals) == (V, ("idUPN=bpt6k5738219s",))
    assert pagination_identity(None, "bpt6k5738219s").signals == ()


def test_record_signals() -> None:
    evidence = record_identity(
        "oai:bnf.fr:gallica/ark:/12148/bpt6k1", ("bpt6k1", "bpt6k2"), "bpt6k1"
    )
    assert evidence.status is V
    assert evidence.signals == ("header/identifier=bpt6k1", "dc:identifier=bpt6k1,bpt6k2")


def test_image_info_signal() -> None:
    evidence = image_info_identity("https://x/iiif/ark:/12148/bpt6k1/f7", "bpt6k1", 8)
    assert (evidence.status, evidence.signals) == (C, ("id=ark:/12148/bpt6k1/f7",))


def test_manifest_signals() -> None:
    base = "https://x/ark:/12148"
    evidence = manifest_identity(
        f"{base}/bpt6k1/manifest.json",
        (f"{base}/bpt6k2/f1/canvas", f"{base}/bpt6k3/f1/canvas"),
        "bpt6k1",
    )
    assert evidence.status is C
    assert evidence.signals == ("id=ark:/12148/bpt6k1", "canvas=bpt6k2,bpt6k3")


def test_issues_signals() -> None:
    evidence = issues_identity("cb344551004/date", "1840", "cb344551004", 1840)
    assert evidence.signals == ("parentArk=cb344551004/date", "date=1840")


def test_alto_file_name_extension_case() -> None:
    assert alto_identity(None, "00000010.TIF", None, "bpt6k5738219s", 10).status is IdentityStatus.PARTIAL
    assert alto_identity(None, "00000010.jp2", None, "bpt6k5738219s", 11).status is C
    assert alto_identity(None, "page10.tif", None, "bpt6k5738219s", 10).status is U


def test_content_search_signals() -> None:
    evidence = content_search_identity(("PAG_10", None, "PAG_11"), 10)
    assert evidence.status is C


def test_standalone_marker_after_a_segment() -> None:
    body = SOI + b"\xff\xe0\x00\x02" + b"\xff\xd3" + _sof(0xC0, 3, 2) + EOI
    assert read_image_header(body).width == 3


def test_segment_lengths_are_unsigned() -> None:
    # A length of 0x8000 jumps past the end: no frame header, not a length error.
    with pytest.raises(ImageFormatError, match="^JPEG without frame header$"):
        read_image_header(SOI + b"\xff\xe0\x80\x00" + b"\x00" * 8)


def test_only_zero_bytes_are_padding() -> None:
    assert read_image_header(jpeg(3, 2) + b"X").complete is False


def test_riff_size_is_unsigned() -> None:
    data = bytearray(_webp(b"VP8X", VP8X))
    data[4:8] = struct.pack("<I", 0xFFFFFFF0)
    assert read_image_header(bytes(data)).complete is False


def test_gif_sizes_and_versions() -> None:
    assert read_image_header(b"GIF87a" + struct.pack("<HH", 40000, 1)).width == 40000
    with pytest.raises(ImageFormatError, match="^not a JPEG, PNG, WebP or GIF image$"):
        read_image_header(b"gif89a" + struct.pack("<HH", 4, 1))


def test_riff_that_is_not_webp() -> None:
    with pytest.raises(ImageFormatError, match="^not a JPEG, PNG, WebP or GIF image$"):
        read_image_header(b"RIFF\x00\x00\x00\x00AVI " + b"\x00" * 30)


def test_one_pixel_is_an_image() -> None:
    header = read_image_header(png(1, 1))
    assert (header.width, header.height) == (1, 1)


def test_charset_case() -> None:
    assert media_type("text/plain; charset=X-Custom") == ("text/plain", "x-custom")


def test_empty_processing_date() -> None:
    page = read_alto(_page("", head="<Description><processingDateTime/></Description>"))
    assert page.processing_date is None


def test_verified_shortcut() -> None:
    assert pagination_identity("bpt6k1", "bpt6k1").verified is True
    assert pagination_identity("bpt6k2", "bpt6k1").verified is False
    assert pagination_identity(None, "bpt6k1").verified is False
