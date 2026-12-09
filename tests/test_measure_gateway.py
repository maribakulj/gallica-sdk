"""Offline checks of the measurement script (``scripts/measure_gateway.py``)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "gateway"


@pytest.fixture(scope="module")
def measure() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_gateway", ROOT / "scripts" / "measure_gateway.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


def test_reads_jpeg_dimensions_of_a_real_iiif_image(measure: ModuleType) -> None:
    assert measure.image_size((FIXTURES / "iiif_image.jpg").read_bytes()) == (200, 336)


def test_reads_png_dimensions(measure: ModuleType) -> None:
    header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x72\x00\x00\x00\xc0"
    assert measure.image_size(header) == (114, 192)


def test_rejects_non_images(measure: ModuleType) -> None:
    assert measure.image_size(b'{"error": "x"}') is None


@pytest.mark.parametrize(
    ("requested", "percent", "expected"),
    [
        ((1252, 2103), True, (626, 1052)),  # max and pct:100 are treated as pct:50
        ((1252, 2103), False, (893, 1500)),  # 1500 px per side, proportionally
        ((800, 1344), False, (800, 1344)),  # within the limits
        ((3000, 1000), False, (1500, 500)),
    ],
)
def test_expected_size_applies_the_published_limits(
    measure: ModuleType, requested: tuple[int, int], percent: bool, expected: tuple[int, int]
) -> None:
    assert measure.expected_size((1252, 2103), requested, percent=percent) == expected
