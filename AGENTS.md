# Agent instructions

`gallica-sdk` is a thin, typed Python client for Gallica (BnF) through the official API gateway `https://openapi.bnf.fr`. Do not add other network layers, undocumented endpoints or requests to `gallica.bnf.fr`.

## Before using the SDK

1. Read `gallica --pretty capabilities` (or `Gallica.capabilities()`): every public call with its parameters, gateway services and constraints, derived from the code.
2. Read `agent/recipes.json` for common compositions.
3. Use the typed API rather than building gateway URLs by hand.

## Rules

- One `Transport` pacing applies to the whole process; do not add concurrency that bypasses it.
- SRU `maximum_records` and `page_size` are between 1 and 50.
- Per-view text (`Page.text`) is preferred to whole-document text (`Document.text`): the latter skips views without text, so its pieces do not match view numbers. `Page.text` returns `""` both for a view without text and for a view that does not exist; check `page_count()` when unsure.
- `Corpus.fetch` needs `views` (numbers or `"all"`) for text, ALTO and images; `"all"` means one request per view and per artifact.
- Service errors are typed (`GallicaError` subclasses); `retryable` tells whether trying again can help.
- PDF is not supported.

## Development

- `ruff check src tests scripts`, `mypy src/gallica` (strict) and `pytest -m "not live"` must pass.
- Offline tests replay real gateway responses from `tests/fixtures/gateway` (see `PROVENANCE.json`); recapture them with `scripts/capture_gateway_fixtures.py`, at most one request every few seconds.
- After changing a public signature, run `python scripts/generate_docs.py`.
- Live tests (`pytest -m live`) call the real gateway; keep them few and spaced.
