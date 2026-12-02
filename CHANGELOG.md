# Changelog

All notable changes to `gallica-sdk` will be documented in this file.

The project follows semantic versioning for public release candidates and releases.

## Unreleased

### Added

- Default shared limiters meter completed IIIF Image response bodies in a rolling 60-second window (10,000,000-byte admission threshold); image attempts are serialized and failed reads are counted when observable. A response may cross the admission threshold before its size is known.
- Transport accepts at most 64 MiB per final response by default, checks Content-Length and streamed decoded/downloaded byte counts, and preserves HTTP status/Retry-After for oversized error bodies. Configurable local protections, not an IP-wide provider quota guarantee.
- Capability parameters are derived from Python signatures, including argument kind, defaults and return annotations. Semantic declarations, service links and evidence links share one registry. Optional numeric bounds and conditional corpus service requirements are machine-readable. The documentation generator also synchronizes the checked-in JSON reference.
- `parse_identifier()` and `GallicaIdentifier` preserve opaque selectors; `Document.view()` and `views()` distinguish explicit digital view orders from logical printed labels.
- `Periodical.issues(year)` and `issues_on(when)` return distinct reported issues rather than discarding same-day multiplicity.
- Corpus artifact provenance now includes the canonical source request, service, ARK, local recording time, stored representation, transformation and per-artifact contract version. Historical unknown fields remain null.
- Metadata JSON includes decoded source XML, with a metadata-specific contract revision; existing projected metadata without XML is reacquired when requested.

### Fixed

- SRU and ContentSearch validate requested page sizes/offsets and reject premature empty pages. Iterators reject changing totals and repeated indistinguishable pages rather than silently ending an incomplete traversal. SRU validates optional record/continuation positions against the returned page; no snapshot guarantee is implied.
- Default transports share process-local cumulative request pacing across global, search, document, IIIF Presentation, text and HD image dimensions. Every retry reserves a slot. Explicit legacy intervals remain instance-local.
- Bound retry counts and retry waits, reject invalid settings, propagate finite HTTP 429 cooldowns across shared clients and fail without retrying early when the server wait exceeds the local budget. No claim of IP-wide or byte-quota enforcement.
- Separate SRU, Pagination, Toc, OAIRecord, ALTO, IIIF information/image, ContentSearch excerpts/geometry/iteration and Issues probes. Primitive contracts link only their corresponding evidence; corpus composition has separate evidence. Attestation contract revision 2 binds explicit fixture scopes and does not promote legacy aggregate observations.
- Future or inconsistent evidence timestamps cannot be classified fresh; UTC-aware timestamps and matching SDK/evidence contract versions are required for current applicability. Attestations use schema 3.0.
- Failed live jobs preserve diagnostic reports, raw observations and JUnit results without emitting a complete attestation. OCR observation is independent of ContentSearch/Issues; explicit HTTP 403 from OCR and Categories is recorded as environment-limited.
- Document-level constructors reject qualified identifiers instead of silently removing selectors; duplicate Pagination orders and malformed Issues entries are rejected. `Periodical.issue()` raises on multiple distinct matching issues.
- Corpus acquisitions persist each artifact outcome before processing the next one; resume can recover completed artifacts after interruption within a document. The document manifest remains a summary, with an additional `artifact-events.jsonl` journal.
- Width-specific JPEG paths prevent variant overwrites; verified legacy image files are copied without redownloading or changing their original SDK provenance.
- Corpus storage uses unique temporary files, file synchronization and an OS-level single-writer lock. Journal/storage failures propagate and malformed journal lines do not prevent recovery.
- ALTO now requires a Layout containing a Page; blank pages remain supported.
- IIIF image validation checks recognized binary signatures against the requested format and declared image media type; unsupported formats fail before network access. This is not a full image decoder.
- IIIF Presentation rejects unrelated JSON, incompatible declared types and invalid canvas identifiers/types.
- SRU protocol diagnostics, absent/invalid counters and responses with more records than declared now raise `GallicaResponseError` rather than silently accepting a misleading result.
- ContentSearch rejects absent/invalid counters and responses with more items than declared; valid empty results remain supported.
- OAIRecord without a Dublin Core element is rejected instead of yielding empty metadata.
- The current-attestation test no longer assumes a fixed historical date is recent.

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
