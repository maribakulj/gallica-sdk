"""Documentary model: references are lossless, records immutable."""

from __future__ import annotations

from gallica.models import DublinCoreRecord


def test_dublin_core_record_does_not_change_with_its_source() -> None:
    source = {"title": ("A",)}
    record = DublinCoreRecord(source)
    source["title"] = ("B",)
    assert record.title == "A"


def test_view_reference_round_trips() -> None:
    from gallica.ids import ResourceRef  # type: ignore[import-not-found]

    url = "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item"
    ref = ResourceRef.parse(url)
    assert (ref.ark, ref.view) == ("bpt6k5738219s", 10)
    assert ref.permalink() == url
