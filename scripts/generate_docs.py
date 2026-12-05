"""Regenerate the capability sections of README.md and docs/capabilities.md.

Run ``python scripts/generate_docs.py`` after changing a public signature;
``--check`` fails when a generated section is out of date.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from gallica import capabilities
from gallica.agent import CapabilitySpec

ROOT = Path(__file__).resolve().parents[1]
BEGIN = "<!-- BEGIN GENERATED: canonical-capabilities -->"
END = "<!-- END GENERATED: canonical-capabilities -->"


def _signature(spec: CapabilitySpec) -> str:
    rendered: list[str] = []
    for parameter in spec["parameters"]:
        if parameter.get("kind") == "keyword" and "*" not in rendered:
            rendered.append("*")
        if parameter.get("required", False):
            rendered.append(parameter["name"])
        else:
            rendered.append(f"{parameter['name']}={parameter.get('default')!r}")
    return f"{spec['call']}({', '.join(rendered)}) -> {spec['returns']}"


def _escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _readme_block() -> str:
    lines = [BEGIN, "```text", *(_signature(spec) for spec in capabilities()), "```", END]
    return "\n".join(lines)


def _table_block() -> str:
    lines = [
        BEGIN,
        "| Appel | Description | Services de la passerelle | Contraintes |",
        "|---|---|---|---|",
    ]
    for spec in capabilities():
        services = "<br>".join(f"`{_escape(service)}`" for service in spec["services"]) or "aucun"
        constraints = "<br>".join(_escape(item) for item in spec["constraints"])
        lines.append(
            f"| `{_escape(_signature(spec))}` | {_escape(spec['description'])} | {services} "
            f"| {constraints} |"
        )
    lines.append(END)
    return "\n".join(lines)


def _replace(text: str, block: str, *, path: Path) -> str:
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError(f"{path} must contain exactly one generated capability block")
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END)
    return text[:start] + block + text[end:]


def update_documents(*, check: bool) -> tuple[Path, ...]:
    targets = {
        ROOT / "README.md": _readme_block(),
        ROOT / "docs" / "capabilities.md": _table_block(),
    }
    stale: list[Path] = []
    for path, block in targets.items():
        current = path.read_text(encoding="utf-8")
        expected = _replace(current, block, path=path)
        if current == expected:
            continue
        if check:
            stale.append(path.relative_to(ROOT))
        else:
            path.write_text(expected, encoding="utf-8")
    return tuple(stale)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail instead of rewriting")
    stale = update_documents(check=parser.parse_args().check)
    if stale:
        names = ", ".join(str(path) for path in stale)
        raise SystemExit(f"generated documentation is stale: {names}; run scripts/generate_docs.py")


if __name__ == "__main__":
    main()
