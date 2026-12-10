"""Regenerate the capability sections of README.md and docs/capabilities.md, the JSON
Schema of the command line output and the MCP tool descriptors.

Run ``python scripts/generate_docs.py`` after changing a public signature;
``--check`` fails when a generated section is out of date.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from gallica import capabilities, cli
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
            default = parameter.get("default")
            # A duration is described by its text (1:00:00), not by a Python string.
            shown = default if parameter["type"].startswith("timedelta") else repr(default)
            rendered.append(f"{parameter['name']}={shown}")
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


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _json_files() -> dict[Path, str]:
    """Machine-readable descriptions generated from the code (roadmap G)."""
    return {
        ROOT / "docs" / "reference" / "cli-output.schema.json": _json(cli.output_schema()),
        ROOT / "agent" / "mcp-tools.json": _json(cli.mcp_tools()),
    }


def update_documents(*, check: bool) -> tuple[Path, ...]:
    targets = {
        ROOT / "README.md": _readme_block(),
        ROOT / "docs" / "capabilities.md": _table_block(),
    }
    stale: list[Path] = []
    for path, content in _json_files().items():
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current == content:
            continue
        if check:
            stale.append(path.relative_to(ROOT))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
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
