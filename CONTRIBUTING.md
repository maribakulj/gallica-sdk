# Contributing

Thank you for helping. Bug reports with a minimal script and the ARK involved are the most useful contribution.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate          # PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'
```

## Checks

Run these before opening a pull request. CI runs them on Python 3.11 to 3.14 on Linux, and runs the corpus, transport and CLI tests on macOS and Windows.

```bash
ruff check src tests scripts examples
mypy src/gallica
python scripts/generate_docs.py --check   # regenerate with: python scripts/generate_docs.py
pytest -m 'not live'
```

Coverage must stay above the floor set in CI.

## Tests against the gateway

`pytest -m live tests/live` sends about 25 requests to the BnF API gateway, spaced at least 2 seconds apart. Run it only when your change touches network behavior, and not in a loop. The weekly `live` workflow runs it on GitHub.

Offline tests replay real gateway responses from `tests/fixtures/gateway` (see `PROVENANCE.json`). To add one, capture it once with `scripts/capture_gateway_fixtures.py`, at a modest pace.

## Rules for changes

- Every request goes through `Transport`; no new HTTP client, no parallelism that bypasses the rate limiter, no browser user agent or anti-bot workaround.
- A service error must raise a `GallicaError` subclass, never return an empty value.
- Public API changes follow [`docs/public-api.md`](docs/public-api.md): update `tests/test_public_api.py`, the docs and `CHANGELOG.md` in the same pull request.
- A new public method needs an entry in `src/gallica/agent.py` (`capabilities()`); `tests/test_agent_contracts.py` checks this.
- Keep pull requests focused, with tests for every behavior change.

## Releases

See [`docs/releasing.md`](docs/releasing.md).
