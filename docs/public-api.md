# Public API and compatibility (1.x)

From 1.0.0, `gallica-sdk` follows [semantic versioning](https://semver.org): within the 1.x line, a minor or patch release does not remove or rename anything public, does not change a public signature incompatibly, and does not change what a method returns or raises for the same upstream answer, except to fix a bug.

## What counts as public

- every name in `gallica.__all__`;
- the documented methods, properties and dataclass fields of those objects;
- the names documented in four other modules: `SQLiteLimiterBackend` and `RedisLimiterBackend` (`gallica.limiting`), `export_bag` and `export_csv` (`gallica.export`), `JsonFormatter` (`gallica.logs`), and `intervals_for` and `image_bytes_for` (`gallica.quotas`);
- the `gallica` command (its subcommands, options, JSON keys and exit codes);
- the corpus directory layout, journal (`artifacts.jsonl`) and manifest (`manifest.jsonl`) formats, as described in [`corpus.md`](corpus.md);
- the error class raised for each documented situation ([`errors.md`](errors.md)) and the `retryable` classification.

Not public, and free to change in any release:

- names starting with `_`, and modules other than `gallica` itself (`gallica.parsing`, `gallica.transport`, `gallica.routes`, ...), even when importable, except what `gallica` re-exports and the names listed above;
- exact URLs and query parameters sent to the gateway;
- default pacing intervals and retry delays (they may become slower or faster to follow the gateway);
- error message texts;
- fields that only exist inside `raw_xml` / `raw_json` payloads;
- whitespace and key order in CLI output.

Adding things is compatible: new methods, new optional keyword arguments, new dataclass fields with a default, new error subclasses of an existing class, new keys in `capabilities()` entries and in CLI output.

## Public surface

| Group | Names |
|---|---|
| Client and handles | `Gallica`, `Document`, `Page`, `Periodical`, `Issue`, `IssueList`, `Corpus` |
| Search models | `SearchResults`, `SearchRecord`, `SearchWalk`, `SearchReport`, `SearchStatus`, `DublinCoreRecord`, `Categories`, `CategoryValue` |
| Document models | `DocumentMetadata`, `Pagination`, `PaginationPage`, `TocDocument`, `TocEntry`, `TocTarget`, `ContentSearchResults`, `ContentSearchItem`, `ContentSearchMatch`, `IIIFPresentationManifest`, `IIIFCanvas`, `Rights`, `IIIFImageInfo`, `ResourceRef` |
| OCR | `AltoPage`, `AltoBlock`, `AltoLine`, `AltoWord`, `AltoBox` |
| Queries | `cql_quote`, `CATEGORY_CQL_FIELDS` |
| Responses and identity | `Fetched`, `IdentityEvidence`, `IdentityStatus`, `IdentityScope` |
| Geometry and citation | `Evidence`, `Region`, `CoordinateSpace` |
| Corpus | `CorpusRun`, `CorpusReport`, `CorpusItemResult`, `CorpusArtifactRecord`, `CorpusAbsence`, `CorpusArtifactFailure`, `CorpusStatusReport`, `CorpusStatusWalk`, `CorpusDocumentStatus`, `CorpusArtifactState`, `CorpusLockedError` |
| Errors | `GallicaError` and its subclasses listed in [`errors.md`](errors.md) |
| Network | `Transport`, `RateLimiter`, `shared_rate_limiter`, `DEFAULT_INTERVALS` |
| Description | `capabilities`, `CapabilitySpec`, `__version__` |

`tests/test_public_api.py` checks `gallica.__all__`, the dataclass field names and the parameter names, kinds and defaults of the main methods. A change that breaks them fails CI; a deliberate change must update that test, this page and `CHANGELOG.md` in the same pull request.

## Design rules kept stable

- Network work happens only when a data method is called; `Gallica.document()`, `Document.page()`, `Gallica.periodical()` and `Gallica.corpus()` make no request, except `Gallica.corpus(search_all(...))`, which reads the whole search.
- Options after the first argument are keyword-only (`search(query, maximum_records=...)`, `page.image(width=...)`, `corpus.fetch(output, text=True, ...)`).
- View numbers start at 1.
- Results are frozen dataclasses; XML-based models keep `raw_xml`, JSON-based models keep `raw_json`, and `TocDocument` keeps `raw` because its payload may be HTML or TEI.
- Argument errors raise `ValueError` or `TypeError` before any request; service errors raise `GallicaError` subclasses; no `httpx` exception escapes (the original one is kept as `__cause__`).
- The API is synchronous. All requests go through one `Transport`, paced by a process-wide `RateLimiter` unless another is supplied.

## Deprecation

Before removal in the next major version, a public name is deprecated for at least one minor release: it keeps working, emits `DeprecationWarning`, and the changelog names its replacement.
