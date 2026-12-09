from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path("scripts/validate_release.py")
spec = importlib.util.spec_from_file_location("validate_release", SCRIPT)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_project_metadata_is_valid() -> None:
    version = str(module.project_metadata()["version"])
    assert module.validate() == version
    assert module.validate(tag=f"v{version}") == version


def test_development_version_is_rejected_for_release(monkeypatch: pytest.MonkeyPatch) -> None:
    project = dict(module.project_metadata())
    project["version"] = "9.9.0.dev0"
    monkeypatch.setattr(module, "project_metadata", lambda: project)

    assert module.validate() == "9.9.0.dev0"
    with pytest.raises(ValueError, match="development version"):
        module.validate(require_release=True)


def test_tag_must_match_project_version() -> None:
    with pytest.raises(ValueError, match="does not match"):
        module.validate(tag="v9.9.9")


def test_release_needs_a_changelog_section(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    monkeypatch.setattr(module, "CHANGELOG", changelog)
    project = dict(module.project_metadata())
    monkeypatch.setattr(module, "project_metadata", lambda: project)

    changelog.write_text("# Changelog\n\n## 2.0.0 - Unreleased\n\n- change\n", encoding="utf-8")
    project["version"] = "2.0.0rc1"
    assert module.validate(tag="v2.0.0rc1") == "2.0.0rc1"

    project["version"] = "2.0.0"
    with pytest.raises(ValueError, match="release date"):
        module.validate(tag="v2.0.0")

    changelog.write_text("# Changelog\n\n## 2.0.0 - 2027-01-15\n", encoding="utf-8")
    assert module.validate(tag="v2.0.0") == "2.0.0"

    project["version"] = "3.0.0"
    with pytest.raises(ValueError, match="no '## 3.0.0"):
        module.validate(tag="v3.0.0")


def test_classifier_stays_beta_until_a_final_one_point_zero() -> None:
    """Roadmap § 5.1: the refonte is published as Beta pre-releases; only a final 1.x
    may claim Production/Stable."""
    import tomllib

    from packaging.version import Version

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = Version(project["version"])
    statuses = [c for c in project["classifiers"] if c.startswith("Development Status")]
    stable = version.major >= 1 and not version.is_prerelease
    assert statuses == [
        "Development Status :: 5 - Production/Stable" if stable else "Development Status :: 4 - Beta"
    ]
