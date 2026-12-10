# Releasing gallica-sdk

Releases are published by `.github/workflows/release.yml` from a Git tag, with PyPI Trusted Publishing (OIDC): no API token is stored anywhere. Ordinary CI never publishes.

| Tag | What happens |
|---|---|
| `vX.Y.ZrcN` (or `aN`, `bN`) | tests, build, validation, upload to **TestPyPI** |
| `vX.Y.Z` | tests, build, validation, upload to **PyPI** after a maintainer approves the `pypi` environment, then a GitHub release with the changelog section, the files and the SBOM |
| manual run | tests, build and validation only |

The build job refuses a tag that is not on `main`, or when the last run of the `live` workflow on `main` failed or is older than 8 days. Its tools (`build`, `hatchling`, `twine`, `packaging`) are pinned with their hashes in `.github/requirements/release.txt`. It checks that the tag equals `project.version`, that `CHANGELOG.md` has a `## X.Y.Z - ...` section (dated `YYYY-MM-DD` for a final release), that the license metadata is right, then installs the wheel and the sdist in clean environments and runs `gallica capabilities`. It then audits the runtime dependencies of the wheel with `pip-audit` (a known vulnerability stops the release) and writes its CycloneDX SBOM, attached to the GitHub release as `gallica-sdk-X.Y.Z.cdx.json` (`scripts/audit_dependencies.sh`; the same audit runs in CI on every pull request). Publishing jobs upload exactly the files built by that job; they do no checkout and no build.

## One-time setup

GitHub (repository settings → Environments):

- `testpypi`: deployment tags `v*`;
- `pypi`: deployment tags `v*`, required reviewer: the maintainer.

PyPI and TestPyPI (account settings → Publishing → add a pending publisher), once each:

| Field | Value |
|---|---|
| PyPI project name | `gallica-sdk` |
| Owner | `maribakulj` |
| Repository | `gallica-sdk` |
| Workflow name | `release.yml` |
| Environment | `pypi` on PyPI, `testpypi` on TestPyPI |

The pending publisher turns into a normal one at the first upload.

## Release candidate

1. On a branch, set `project.version` to `X.Y.ZrcN` in `pyproject.toml` and make sure `CHANGELOG.md` has a `## X.Y.Z - Unreleased` section. Merge it.
2. Run the `live` workflow on `main` and wait for it to be green.
3. Tag and push: `git tag vX.Y.ZrcN origin/main && git push origin vX.Y.ZrcN`.
4. Check the candidate from a clean environment (TestPyPI does not mirror `httpx`, so dependencies come from PyPI):

   ```bash
   python -m venv rc && . rc/bin/activate
   pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ "gallica-sdk==X.Y.ZrcN"
   gallica capabilities > /dev/null
   python -c "import gallica; print(gallica.__version__)"
   ```

   Then run the examples and, once, `pytest -m live tests/live` from a checkout of the tag against the installed package.

## Final release

1. On a branch, set `project.version` to `X.Y.Z` and date the changelog section (`## X.Y.Z - YYYY-MM-DD`). Merge it.
2. Tag and push `vX.Y.Z`.
3. Approve the `pypi` deployment in the workflow run. The package goes to PyPI, then the GitHub release is created.
4. Check `pip install gallica-sdk==X.Y.Z` from a clean environment.

A version uploaded to PyPI cannot be replaced. If something is wrong, fix it and release a new patch version; yank the broken one on PyPI if needed.
