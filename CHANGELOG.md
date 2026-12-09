# Changelog

All notable changes to `gallica-sdk` will be documented in this file.

The project follows semantic versioning for public release candidates and releases.

## 0.9.0 - Unreleased

The 1.0 refonte described in [`docs/feuille-de-route-v1.md`](docs/feuille-de-route-v1.md) breaks the API of `1.0.0rc1`. That candidate, published on TestPyPI only, is withdrawn: its changes (listed in the 1.0.0 section below) ship in the `0.9.0` beta series, and 1.0 follows once the roadmap's exit criteria are met.

### Changed

- Development status is `4 - Beta`; the next version is `0.9.0b1`.

- Default pacing is derived from the quotas published by the BnF on [api.bnf.fr](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica) (read on 2026-12-09), using 80 % of each: global 0.5 s (150/min published), SRU 7.5 s, Categories 7.5 s, ALTO and whole-document text 12.5 s, per-view text 3.75 s, precomputed images 1.5 s, IIIF Image and `info.json` 0.75 s, each IIIF Presentation resource 15 s (5/min published).
- Categories, the IIIF manifest and the IIIF `alto.xml` resource now have their own buckets (`categories`, `iiif_manifest`, `iiif_alto`), matching the published per-operation envelopes. The IIIF manifest was only bound by the global interval before, which could exceed its published quota.
- The IIIF Image byte budget uses decimal units, as published: 12,000,000 bytes per rolling minute (80 % of 15 MB) instead of 15 MiB.

### Added

- `gallica.quotas`: the published quota table with its source and date, and `intervals_for(share)` / `image_bytes_for(share)` to derive a limiter from a chosen fraction of it.
- `docs/feuille-de-route-v1.md`: the roadmap to 1.0.
- `tests/adversarial/`: the adversarial bench of the roadmap (chantier A1). Each known defect is a strict `xfail` pinned to its failure signature, next to a control case built on a real gateway response; a fix turns its case green and must remove the marker.
- `scripts/measure_gateway.py` and the `mesures` workflow (by hand or monthly): about twenty spaced requests from a public network that compare the gateway with its public documentation (IIIF size limits, `max` as `pct:50`, version headers, SRU `collapsing`) and publish a report (roadmap, chantier A4).

## 1.0.0 - Unreleased

Planned first stable release; these changes, first tagged as `1.0.0rc1`, ship in the 0.9.0 betas. Upgrading from 0.2: see [`docs/migration.md`](docs/migration.md).

### Changed

- All requests go through the BnF API gateway (`https://openapi.bnf.fr`) instead of `gallica.bnf.fr`. `Gallica(base_url=...)` selects another gateway instance and is validated.
- Every error is a typed `GallicaError` subclass: `GallicaConnectionError`, `GallicaHTTPError` (`GallicaNotFoundError`, `GallicaGoneError`, `GallicaAccessError`, `GallicaBlockedError`, `GallicaRateLimitError`, `GallicaServerError`), `GallicaResponseError` (`GallicaQueryError`, `GallicaIncompleteResultsError`). No `httpx` exception escapes. Each error says whether it is `retryable`.
- Every service is now paced, not only plain text and large images: a thread-safe limiter shared by the whole process applies a global interval, one interval per service and a byte budget per minute for IIIF images. `Transport(intervals=...)` uses the new bucket names. `Retry-After` is honoured up to `max_retry_wait` instead of without limit. HTTP 500 is no longer retried, and `GallicaServerError.retryable` is true only for 502, 503 and 504.
- `Gallica(transport=...)` is keyword-only.
- `Page.text()` returns plain text for one view (`""` when the view has no text, which used to raise); `Document.text()` separates pages with `\f`.
- `Document.iiif_manifest()` returns the gateway's IIIF Presentation 3 manifest.
- `Corpus.fetch()`: text is fetched view by view and needs `views` like ALTO and images; `views="all"` reads the pagination first; images are named by width; each file is fsynced and recorded in an `artifacts.jsonl` journal before the next request; resume checks size and SHA-256; one writer per directory (`CorpusLockedError`); only service errors are recorded per artifact. `CorpusItemResult.text_path` became `text_paths`. Corpora written by 0.2 are not resumed.
- `capabilities()` is derived from the code (signatures, types, defaults) and lists the gateway services and constraints of each operation.

### Added

- `ContentSearchItem.view`: the view number of a ContentSearch hit (`"PAG_64"` → 64).
- `Page.iiif_alto()` and `Page.precomputed_image(size)`.
- `Periodical.years()`, `Periodical.issues(year)` and `Periodical.issues_on(date)`.
- `Transport`, `RateLimiter`, `shared_rate_limiter` and `DEFAULT_INTERVALS` exported from `gallica`.
- Offline tests replaying real gateway responses, runnable examples tested offline, and a weekly live test workflow against the gateway.
- Tag-driven release workflow (`release.yml`): release candidates go to TestPyPI, final versions to PyPI through Trusted Publishing after a maintainer's approval, then to a GitHub release.

### Fixed

- SRU diagnostics, missing record counts and records beyond the announced total raise instead of returning partial results; `search_all()` and `search_text_all()` raise `GallicaIncompleteResultsError` when the service stops early.
- An OAIRecord answer about another document than the one requested raises `GallicaResponseError`; a record without Dublin Core raises instead of returning empty metadata.
- ARK normalization requires a Gallica ARK name (two or more lowercase letters, then a digit): words such as `"hello"` or `"services"` and uppercase forms are rejected; gateway URLs are accepted.
- `Periodical.issue()` raises when several issues share a date instead of returning the first.
- Corpus `views` accept integers only (not `True` or `2.5`).
- ALTO with a wrong `ISO-8859-1` declaration over UTF-8 content is corrected.

### Fixed after the 1.0.0rc1 acceptance test

- `Periodical.issue()` and `issues_on()` accept a `datetime` (or pandas `Timestamp`) and use its day; they used to answer "no issue".
- Arguments are checked before any request: wrong types raise `TypeError` (a `bool` or a float where an integer is expected, a query that is not a string, a date that is not a `date`), out-of-range or empty values raise `ValueError`. `Gallica.corpus("bpt6k...")` with a single string raises `TypeError`.
- `Corpus.fetch()` reads each document's pagination before page-level artifacts and records views beyond it as `ViewNotFound` failures, instead of storing an empty text as a success.
- `search_all()` and `search_text_all()` raise `GallicaIncompleteResultsError` when the total changes or pages overlap or repeat, instead of returning duplicated or missing results.
- `GallicaRateLimitError.retry_after` is `None` when the service sent no `Retry-After`.
- `manifest.jsonl` paths are relative to the corpus directory; `fetch("")` raises `ValueError`.
- `capabilities()` describes `SearchResults.write_jsonl`; `gallica --version`.
- Docs: `Document.text()` skips views without text, so its pieces do not match view numbers.
- Integer arguments accept any integer type (`numpy.int64` from a DataFrame included), never `bool`, floats or strings; `Corpus.fetch()` raises `TypeError` for views or `image_width` of the wrong type; a pandas `NaT` date raises `ValueError`.
- `search_all()` and `search_text_all()` compare each page with the previous one only, so memory stays bounded on long traversals; a repetition of an older, non-adjacent page is no longer detected.

### Removed

- The programmable reference, operational contracts and live evidence layer: `programmable_reference()`, `ReferenceSpec`, `operational_contract()`, `operational_contracts()`, `OperationalContract`, `evidence()`, `capability_evidence()`, `evidence_freshness()`, `build_evidence_attestation()`, `load_evidence_attestation()` and their types; the `gallica reference` and `gallica contract` commands.

## 0.2.0rc1 - 2026-09-08

### Added

- typed Python access to Gallica SRU, Categories, OAIRecord, Pagination, Toc, Issues, ContentSearch, plain OCR text, ALTO, IIIF Image and IIIF Presentation services;
- `Gallica.categories()` with typed search refinements, approximate-count semantics, official Categories → CQL field mapping and raw JSON preservation;
- structured `Document.pagination()` access with navigation metadata, image/audio view counts and logical page labels while preserving raw XML;
- `Document.toc()` with explicit preservation of legacy HTML versus TEI XML table-of-contents representations;
- `Document.iiif_manifest()` with explicit IIIF Presentation v2/v3 detection, version-specific validation, canvas counts and raw JSON preservation without lossy v2→v3 normalization;
- typed `IIIFImageInfo` returned by `Page.iiif_info()`, with explicit Image API version detection, identifier, contexts, protocol, advertised profile URIs, positive dimensions and raw JSON preservation;
- `Document`, `Page`, `Periodical` and resumable `Corpus` abstractions;
- lazy SRU pagination and search-result handoff to corpus workflows;
- JSONL export for search results;
- resumable corpus downloads with atomic writes, manifest tracking and per-artifact failure isolation;
- machine-readable capability contracts and agent recipes;
- programmable Gallica service reference with JSON Schema;
- capability → service → evidence graph;
- run-specific JSONL live observations with explicit `operational` versus `environment-limited` service outcomes;
- live-validation provenance, observation timestamps and evidence freshness classification;
- resolved operational contracts combining signature, output semantics, expected errors, services, evidence and freshness;
- `operational_contract()` and `operational_contracts()` plus JSON export support;
- JSON-first `gallica` CLI for reference/capability inspection, SRU search, Categories, metadata, Pagination, Toc and typed IIIF Presentation/Image inspection;
- PEP 561 `py.typed` marker for downstream type checkers;
- user guides for search, documents/pages, periodicals, corpus, quotas, errors and CLI usage;
- generated canonical capability sections in `README.md` and `docs/capabilities.md` with a CI anti-drift check;
- explicit `docs/public-api.md` audit of the intended 0.2 release boundary;
- deterministic public-API lock tests for root exports, facade call signatures and public result-model fields;
- Apache License 2.0 repository and PEP 639 package metadata;
- distribution validation requiring Apache-2.0 metadata and the license file in both wheel and sdist;
- executable notebooks for search/metadata, resumable corpus workflows, and document structure/IIIF inspection;
- CI execution of the reference notebooks against public Gallica services;
- release metadata/tag validator;
- release-candidate workflow that builds and retains validated wheel/sdist artifacts;
- guarded TestPyPI Trusted Publishing boundary that consumes the exact validated release-candidate artifacts in a separate OIDC-only job;
- isolated wheel and sdist installation checks with `pip check`;
- installed CLI smoke checks from both wheel and sdist;
- installed `py.typed` verification from both wheel and sdist;
- `twine check` validation for built distributions;
- CI for Python 3.11 through 3.14, Ruff, mypy strict, coverage, wheel/sdist packaging, Windows/macOS smoke tests and public Gallica smoke tests.

### Changed

- the package version advanced from `0.2.0.dev0` to the first release candidate, `0.2.0rc1`;
- release-candidate validation now rejects development versions when run manually;
- TestPyPI publication is isolated from build machinery, requires GitHub OIDC, a `testpypi` environment, the repository variable `TESTPYPI_PUBLISH_ENABLED=true`, an explicit manual publish input and execution from `main`;
- CI evidence attestations now require one observation for every declared live test and use schema 2.0 with separate test and service outcomes; legacy schema-1.0 attestations remain readable without being promoted to operational evidence;
- live evidence declarations no longer embed historical timestamps, commits or workflow runs; run-specific provenance exists only in generated attestations;
- human capability documentation is now projected from the canonical capability/service graph instead of maintaining a second hand-written API inventory;
- the first-release public Python surface has been audited and deliberately frozen before 0.2.0 rather than being treated as an accidental consequence of imports;
- release validation now treats license agreement between source metadata, wheel and sdist as a hard requirement;
- `Document.page_count()` is now a projection of the structured `Pagination.image_views` contract rather than a separate XML parsing path;
- project positioning expanded from a Python-only SDK to a verified programmable reference plus Python SDK;
- package version is exposed as `gallica.__version__` and used in the HTTP `User-Agent`;
- programmable reference schema advanced to 2.0 to advertise the operational-contract export;
- README is a navigable entry point to task-focused documentation rather than the only user guide;
- package CI validates both wheel and source-distribution installation paths.

### Known limitations

- automated PDF access is intentionally unsupported until a reproducible public contract is validated;
- IIIF Presentation public machine access is currently environment-limited from some cold external runners even though the BnF documents the v2 manifest endpoint;
- page-level corpus downloads require explicit views and never imply all pages;
- no MCP, async public API, Parquet/DataFrame export or implicit high-volume concurrency is provided yet;
- `main` still lacks enforced branch protection/rulesets;
- TestPyPI Trusted Publishing must still be configured externally and the guarded publication path must be exercised successfully before the final release;
- production PyPI publication remains intentionally disabled until the final release boundary is configured.
