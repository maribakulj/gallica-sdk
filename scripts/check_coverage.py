"""Branch coverage floors by layer (roadmap § 6: >= 95 % on formats, identity and
validation; the total floor is ``fail_under`` in pyproject). The layers that pace the
requests and write to disk have their own floors, just under what they reach.

    pytest -m 'not live' --cov=gallica --cov-report=json
    python scripts/check_coverage.py coverage.json
"""

from __future__ import annotations

import json
import sys

FLOORS = {
    "src/gallica/formats/": 95.0,
    "src/gallica/identity.py": 95.0,
    "src/gallica/parsing.py": 95.0,
    "src/gallica/search.py": 95.0,
    "src/gallica/limiting.py": 95.0,
    "src/gallica/transport.py": 94.0,
    "src/gallica/corpus.py": 92.0,
    "src/gallica/export.py": 92.0,
}


def main(path: str) -> int:
    with open(path, encoding="utf-8") as stream:
        files = json.load(stream)["files"]
    failed = False
    for layer, floor in FLOORS.items():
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
        print(f"{layer}: {percent:.1f} % (floor {floor:.0f} %)")
        failed |= percent < floor
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
