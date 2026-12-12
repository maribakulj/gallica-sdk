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

## Doctrine de développement de Gallica SDK

### Finalité

Gallica SDK est une bibliothèque Python destinée aux chercheurs et développeurs souhaitant accéder aux données de Gallica et les intégrer à leurs propres traitements scientifiques.

Le SDK n’est ni une plateforme de recherche, ni un système d’archivage, ni un moteur de traitement documentaire, ni un logiciel de gestion de collections.

### Principes

- Fournir des primitives simples, typées, composables et indépendantes.
- Préserver la fidélité aux données fournies par les API.
- Ne pas réimplémenter les fonctionnalités des bibliothèques scientifiques existantes.
- Ne pas imposer de workflow scientifique.
- Ne pas compenser systématiquement les limitations structurelles des services distants.
- Préférer une limitation documentée à une abstraction complexe.
- Ne pas introduire de fonctionnalité sans cas d’usage identifiable.
- Ne pas confondre robustesse logicielle et certification scientifique des données.

### Règles d’audit

Toute anomalie proposée doit préciser :

1. Le cas d’usage scientifique affecté.
2. Le comportement réellement observé ou le contrat effectivement violé.
3. La probabilité et les conséquences du problème.
4. La responsabilité du SDK, du service distant ou du logiciel consommateur.
5. Le coût de la correction en complexité, maintenance et dépendances.
6. La possibilité de résoudre le problème par une documentation explicite.

Un cas théoriquement possible ne constitue pas, à lui seul, un motif de modification.

Les risques graves de sécurité ou de perte silencieuse de données peuvent néanmoins justifier une correction préventive lorsqu’ils sont plausibles.

### Critère de maturité

Le SDK est considéré comme mature lorsqu’il répond correctement aux usages identifiés, et non lorsqu’il résiste à toutes les situations imaginables.

La suppression de code, la simplification des interfaces et la réduction des responsabilités sont des améliorations au même titre que l’ajout de fonctionnalités.

## Development

The doctrine above governs every change and every review.

- Level 3 of `docs/architecture.md` is frozen: BagIt and RO-Crate exports, revalidation, the Redis limiter backend, the JSON schemas of the CLI and the MCP prototype. Keep them working; add nothing there without an identified use case.
- The Python API is the reference interface: a capability does not need a CLI command or an MCP tool.
- Planted faults (`scripts/planted_faults.py`) cover one guarantee each, in the critical sections of `docs/garanties.md` only.

- `ruff check src tests scripts examples`, `mypy src/gallica examples` (strict), `lint-imports`, `python scripts/generate_docs.py --check` and `pytest -m "not live"` must pass (see `CONTRIBUTING.md`).
- Offline tests replay real gateway responses from `tests/fixtures/gateway` (see `PROVENANCE.json`); recapture them with `scripts/capture_gateway_fixtures.py`, at most one request every few seconds.
- After changing a public signature, run `python scripts/generate_docs.py`.
- Live tests (`pytest -m live`) call the real gateway; keep them few and spaced.
