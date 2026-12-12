"""Every test cited as the proof of a guarantee exists (roadmap J)."""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = re.compile(r"`(tests/[\w/]+\.py)(?:::(\w+))?`")


SCRIPT = ROOT / "scripts" / "planted_faults.py"
spec = importlib.util.spec_from_file_location("planted_faults", SCRIPT)
assert spec is not None and spec.loader is not None
planted_faults = importlib.util.module_from_spec(spec)
sys.modules["planted_faults"] = planted_faults
spec.loader.exec_module(planted_faults)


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


def _rows() -> list[tuple[str, str, set[str]]]:
    """Section, first cell and cited tests of each guarantee."""
    rows = []
    section = ""
    for line in (ROOT / "docs" / "garanties.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.startswith("| "):
            cells = line.split("|")
            if cells[1].strip() != "Garantie":
                tests = {
                    file.removeprefix("tests/") + (f"::{name}" if name else "")
                    for file, name in REFERENCE.findall("|".join(cells[2:]))
                }
                rows.append((section, cells[1].strip(), tests))
    return rows


def test_every_critical_guarantee_has_a_planted_fault() -> None:
    """The faults themselves run in CI: ``python scripts/planted_faults.py``."""
    planted = {fault.test for fault in planted_faults.FAULTS}
    rows = _rows()
    assert {section for section, _, _ in rows} >= set(planted_faults.CRITICAL)
    for section, guarantee, tests in rows:
        if section in planted_faults.CRITICAL and not any(
            guarantee.startswith(start) for start in planted_faults.WITHOUT_FAULT
        ):
            assert tests & planted, f"no planted fault for: {guarantee}"
    cited = set().union(*(tests for _, _, tests in rows))
    assert planted <= cited, "a fault for a test the page does not cite"


def test_planted_faults_apply_to_the_code() -> None:
    for fault in planted_faults.FAULTS:
        text = (planted_faults.PACKAGE / fault.file).read_text(encoding="utf-8")
        assert text.count(fault.old) == 1 and fault.old != fault.new, (fault.file, fault.old)
