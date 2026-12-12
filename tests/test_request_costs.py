"""What each operation costs in requests, by quota bucket: the table of docs/quotas.md."""

from __future__ import annotations

import logging
import re
import warnings
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from gateway_replay import AnyView, Replay, WithoutOcr

from gallica import Gallica, GallicaNoOcrError
from gallica.corpus import Revalidation
from gallica.geometry import CoordinateSpace, Region
from gallica.transport import Transport

ARK = "bpt6k5738219s"
DOC = Path(__file__).parents[1] / "docs" / "quotas.md"
TEN = range(1, 11)
SPACE = CoordinateSpace(2504, 4206)  # another rendition of the page: scaled to the image
REGION = Region(100, 200, 300, 150, SPACE)

Action = Callable[[Gallica, Path], object]


def _no_ocr_alto(gallica: Gallica, _: Path) -> None:
    with pytest.raises(GallicaNoOcrError):
        gallica.document(ARK).page(10).alto()


def _again(revalidate: Revalidation = "never") -> Action:
    """A second ``fetch`` of the same corpus, counted alone."""

    def run(gallica: Gallica, out: Path) -> None:
        gallica.corpus([ARK]).fetch(out, text=True, alto=True, views=TEN)
        _COUNTED.clear()
        gallica.corpus([ARK]).fetch(out, text=True, alto=True, views=TEN, revalidate=revalidate)

    return run


_COUNTED: Counter[str] = Counter()

#: Label in the table, what it does, and whether the document has OCR.
COSTS: dict[str, tuple[Action, bool]] = {
    "`search(q)`": (lambda g, _: g.search('dc.title all "Etretat"', maximum_records=3), True),
    "`categories(q)`": (lambda g, _: g.categories('dc.title all "Etretat"'), True),
    "`Document.metadata()`": (lambda g, _: g.document(ARK).metadata(), True),
    "`Document.page_count()`": (lambda g, _: g.document(ARK).page_count(), True),
    "`Document.toc()`": (lambda g, _: g.document(ARK).toc(), True),
    "`Document.search_text(q)`": (lambda g, _: g.document(ARK).search_text("falaises"), True),
    "`Document.iiif_manifest()`": (lambda g, _: g.document("btv1b8427279v").iiif_manifest(), True),
    "`Periodical.issues(year)`": (lambda g, _: g.periodical("cb344551004").issues(1840), True),
    "`Page.text()`": (lambda g, _: g.document(ARK).page(10).text(), True),
    "`Page.alto()`": (lambda g, _: g.document(ARK).page(10).alto(), True),
    "`Page.alto()`, document sans OCR": (_no_ocr_alto, False),
    "`Page.iiif_alto()`": (lambda g, _: g.document(ARK).page(10).iiif_alto(), True),
    "`Page.image()`": (lambda g, _: g.document(ARK).page(10).image(), True),
    "`Page.image(region=…)`, trois régions de la même vue": (
        lambda g, _: [g.document(ARK).page(10).image(region=REGION) for _ in range(3)],
        True,
    ),
    "`Page.tiles()`": (lambda g, _: g.document(ARK).page(10).tiles(), True),
    "`Page.evidence(q)`": (lambda g, _: g.document(ARK).page(10).evidence("Etretat"), True),
    "`Page.precomputed_image()`": (
        lambda g, _: g.document("btv1b8427279v").page(1).precomputed_image(),
        True,
    ),
    "`Corpus.fetch()`, notice seule": (lambda g, out: g.corpus([ARK]).fetch(out), True),
    "`Corpus.fetch(alto=True, views=range(1, 11))`": (
        lambda g, out: g.corpus([ARK]).fetch(out, alto=True, views=TEN),
        True,
    ),
    "`Corpus.fetch(text=True, alto=True, images=True, views=range(1, 11))`": (
        lambda g, out: g.corpus([ARK]).fetch(out, text=True, alto=True, images=True, views=TEN),
        True,
    ),
    "`Corpus.fetch(alto=True, views=range(1, 11))`, document sans OCR": (
        lambda g, out: g.corpus([ARK]).fetch(out, alto=True, views=TEN),
        False,
    ),
    "le même `fetch` relancé, rien de changé": (_again(), True),
    'le même `fetch` relancé avec `revalidate="if-changed"`': (
        _again(revalidate="if-changed"),
        True,
    ),
}


class _Buckets(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "gallica_event", None) == "response":
            _COUNTED[str(getattr(record, "gallica_bucket", ""))] += 1


def _table() -> dict[str, tuple[int, str]]:
    section = DOC.read_text(encoding="utf-8").split("## Coût de chaque opération", 1)[1]
    section = section.split("\n## ", 1)[0]
    rows = re.findall(r"^\| (.+?) \| ([0-9]+) \| (.+?) \|$", section, flags=re.MULTILINE)
    return {label: (int(total), buckets) for label, total, buckets in rows}


def test_the_table_lists_every_measured_operation() -> None:
    assert set(_table()) == set(COSTS)


@pytest.mark.parametrize("label", list(COSTS))
def test_an_operation_costs_what_the_table_says(label: str, tmp_path: Path) -> None:
    action, has_ocr = COSTS[label]
    replay: Replay = AnyView() if has_ocr else WithoutOcr()
    client = httpx.Client(transport=httpx.MockTransport(replay))
    gallica = Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))
    logger, handler = logging.getLogger("gallica"), _Buckets(logging.DEBUG)
    level = logger.level
    _COUNTED.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            action(gallica, tmp_path)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    buckets = ", ".join(f"`{name}` {n}" for name, n in sorted(_COUNTED.items())) or "aucune"
    assert _table()[label] == (sum(_COUNTED.values()), buckets)
