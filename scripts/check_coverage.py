"""Branch coverage floors of the validation layers (roadmap § 6: >= 95 % on
formats, identity and validation; the total floor is ``fail_under`` in pyproject).

    pytest -m 'not live' --cov=gallica --cov-report=json
    python scripts/check_coverage.py coverage.json
"""

from __future__ import annotations

import json
import sys

FLOOR = 95.0
LAYERS = ("src/gallica/formats/", "src/gallica/identity.py", "src/gallica/parsing.py")


def main(path: str) -> int:
    with open(path, encoding="utf-8") as stream:
        files = json.load(stream)["files"]
    failed = False
    for layer in LAYERS:
        covered = total = 0
        for name, data in files.items():
            if name.replace("\\", "/").startswith(layer):
                summary = data["summary"]
                covered += summary["covered_lines"] + summary["covered_branches"]
                total += summary["num_statements"] + summary["num_branches"]
        if total == 0:
            print(f"{layer}: no data")
            failed = True
            continue
        percent = 100 * covered / total
        print(f"{layer}: {percent:.1f} %")
        failed |= percent < FLOOR
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
