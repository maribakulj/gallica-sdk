#!/usr/bin/env bash
# Audit the runtime dependencies of a built wheel and write its CycloneDX SBOM.
#
#   scripts/audit_dependencies.sh dist/gallica_sdk-*.whl sbom.cdx.json
#
# The wheel is installed in an environment without pip, so that the SBOM lists
# exactly what `pip install gallica-sdk` brings. pip-audit then checks those pinned
# versions against the PyPI and OSV advisories and fails on any known vulnerability.
set -euo pipefail
wheel=$1
sbom=$2
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python -m venv "$work/tools"
"$work/tools/bin/python" -m pip install --quiet "pip-audit>=2.7,<3" "cyclonedx-bom>=4,<8"
python -m venv --without-pip "$work/runtime"
"$work/tools/bin/python" -m pip --python "$work/runtime/bin/python" install --quiet "$wheel"
"$work/tools/bin/python" -m pip --python "$work/runtime/bin/python" freeze --exclude gallica-sdk > "$work/requirements.txt"
cat "$work/requirements.txt"
"$work/tools/bin/pip-audit" --requirement "$work/requirements.txt" --no-deps --strict --progress-spinner off
"$work/tools/bin/cyclonedx-py" environment "$work/runtime/bin/python" \
  --pyproject pyproject.toml --mc-type library --output-format JSON --output-file "$sbom"
