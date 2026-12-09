"""Every test cited as the proof of a guarantee exists (roadmap J)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = re.compile(r"`(tests/[\w/]+\.py)(?:::(\w+))?`")


def _functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def test_every_cited_test_exists() -> None:
    page = (ROOT / "docs" / "garanties.md").read_text(encoding="utf-8")
    references = REFERENCE.findall(page)
    assert len(references) >= 50
    for file, name in references:
        path = ROOT / file
        assert path.is_file(), file
        if name:
            assert name in _functions(path), f"{file}::{name}"


def test_tests_cited_by_the_other_pages_exist() -> None:
    for page in (ROOT / "docs").glob("*.md"):
        for file, name in REFERENCE.findall(page.read_text(encoding="utf-8")):
            assert (ROOT / file).is_file(), (page.name, file)
            if name:
                assert name in _functions(ROOT / file), (page.name, f"{file}::{name}")
