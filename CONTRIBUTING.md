# Contributing

Thank you for helping. Bug reports with a minimal script and the ARK involved are the most useful contribution.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate          # PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'
```

## Checks

Run these before opening a pull request. CI runs them on Python 3.11 to 3.14 on Linux, and the same offline tests on macOS and Windows.

```bash
ruff check src tests scripts examples
mypy src/gallica examples
python scripts/generate_docs.py --check   # regenerate with: python scripts/generate_docs.py
pytest -m 'not live'
```

Branch coverage must stay above 93 % in total and 95 % on each validation layer (`formats`, `identity`, `parsing`), as checked in CI by `scripts/check_coverage.py`. Layer contracts are checked by `lint-imports`.

## Generative and mutation tests

`tests/test_properties.py` (Hypothesis) feeds every parser random and mutated responses: each must return a valid model or its own typed error. `tests/adversarial/` holds one case per defect found by the audit, each now passing, next to control cases built on real gateway responses; a new defect is added there as `known_defect` (a strict `xfail`) until its fix lands.

The pure layers (`gallica.formats`, `gallica.identity`, `gallica.geometry`, `gallica.ids`, `gallica.parsing`) are mutation-tested with mutmut, configured in `pyproject.toml`. Run it in an environment where `gallica` is **not** installed, since mutmut imports its own mutated copy:

```bash
python -m venv /tmp/mut && /tmp/mut/bin/pip install httpx pytest hypothesis "mutmut>=3.10,<4"
/tmp/mut/bin/mutmut run && /tmp/mut/bin/mutmut results
```

The `mutation` workflow fails below 95 % of mutants detected. Mark a mutant `# pragma: no mutate` only when it cannot change behaviour (an equivalent mutant), never to raise the score.

## Guarantees

[`docs/garanties.md`](docs/garanties.md) lists what the SDK promises, each promise with the tests that check it. `scripts/planted_faults.py` breaks the code on purpose and checks that the cited test fails. Each guarantee of the critical sections (responses, identity, search, quotas, corpus) needs one fault (`tests/test_guarantees.py` checks it); the others do not. Run only yours with `python scripts/planted_faults.py <part of the test name>`.

## Tests against the gateway

`pytest -m live tests/live` sends about 25 requests to the BnF API gateway, spaced at least 2 seconds apart. Run it only when your change touches network behavior, and not in a loop. The weekly `live` workflow runs it on GitHub.

Offline tests replay real gateway responses from `tests/fixtures/gateway` (see `PROVENANCE.json`). To add one, add it to `CAPTURES` in `scripts/capture_gateway_fixtures.py` and run the script with its name: one request.

## Rules for changes

- Every request goes through `Transport`; no new HTTP client, no parallelism that bypasses the rate limiter, no browser user agent or anti-bot workaround.
- A service error must raise a `GallicaError` subclass, never return an empty value.
- Public API changes follow [`docs/public-api.md`](docs/public-api.md): update `tests/test_public_api.py`, the docs and `CHANGELOG.md` in the same pull request.
- A new public method needs an entry in `src/gallica/agent.py` (`capabilities()`); `tests/test_agent_contracts.py` checks this.
- Keep pull requests focused, with tests for every behavior change.

## Releases

See [`docs/releasing.md`](docs/releasing.md).
