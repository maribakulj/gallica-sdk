# Changelog

All notable changes to `gallica-sdk` will be documented in this file.

The project follows semantic versioning for public release candidates and releases.

## 0.9.0 - Unreleased

The 1.0 refonte described in [`docs/feuille-de-route-v1.md`](docs/feuille-de-route-v1.md) breaks the API of `1.0.0rc1`. That candidate, published on TestPyPI only, is withdrawn: its changes (listed in the 1.0.0 section below) ship in the `0.9.0` beta series, and 1.0 follows once the roadmap's exit criteria are met.

### Changed

- Scope, after the development doctrine of `AGENTS.md`: `docs/architecture.md` describes three levels (documents, corpus, archiving and tooling) and freezes the third. The CLI no longer has to cover every capability (`gallica.cli.NOT_IN_CLI` is removed). Planted faults cover one guarantee each, in the critical sections only (45 instead of 121). The proposed ruleset no longer requires `redis-backend`.
- **CLI output** (breaking): every call writes one JSON envelope, `{"ok": true, "command", "data", "identity", "provenance", "warnings"}` or `{"ok": false, "error": {"type", "message", "retryable", "status", "reference", "not_before"}}`. `data` serializes the typed result field by field; `--raw` adds the responses as received; `--strict` refuses unverifiable responses. Exit codes: 0 success, 1 error, 2 invalid argument, 3 retryable, 4 identity. New commands `text`, `evidence`, `years`, `issues`; each command maps to a capability (`gallica.cli.COMMANDS`).
- `Document.text()` emits a `DeprecationWarning`: the BnF marks the whole-document text service as deprecated. Use `Page.text()` or `Page.alto()` per view.
- Development status is `4 - Beta`; the next version is `0.9.0b1`.

- Default pacing is derived from the quotas published by the BnF on [api.bnf.fr](https://api.bnf.fr/fr/conditions-dutilisation-et-quotas-des-api-gallica) (read on 2026-12-09), using 90 % of each: global 0.44 s (150/min published), SRU 6.67 s, Categories 6.67 s, ALTO and whole-document text 11.1 s, per-view text 3.33 s, precomputed images 1.33 s, IIIF Image and `info.json` 0.67 s, each IIIF Presentation resource 13.3 s (5/min published).
- Categories, the IIIF manifest and the IIIF `alto.xml` resource now have their own buckets (`categories`, `iiif_manifest`, `iiif_alto`), matching the published per-operation envelopes. The IIIF manifest was only bound by the global interval before, which could exceed its published quota.
- A 429 pause now lasts the whole `Retry-After` for every client of the limiter, even when the caller does not wait that long (it used to be cut to `max_retry_wait`). While more than `max_retry_wait` seconds of pause remain, calls raise `GallicaRateLimitError` at once without sending anything.
- A request already waiting for its slot when a pause starts no longer leaves during the pause: `RateLimiter.acquire()` re-reserves a slot after it. New `RateLimiter.pause_remaining()`.
- The IIIF Image byte budget uses decimal units, as published: 13,500,000 bytes per rolling minute (90 % of 15 MB) instead of 15 MiB.
- Responses are checked against what was requested. Images: their own header gives format and size (JPEG, PNG, WebP), truncated files are refused, the format must be the one requested and the width the one requested (or the published 1500 px cap). Plain text: HTML, JSON and XML error bodies are refused, a declared charset is applied strictly and undeclared text is decoded as UTF-8, then Windows-1252, without replacement characters. ALTO: a known namespace, exactly one page of positive size, unique identifiers, word boxes inside the page, `WC` between 0 and 1. IIIF v3 canvases need an `id` and a positive size or duration. ContentSearch boxes must lie inside their page and scores be finite; `nqamoyen` must be a percentage; pagination view orders must be 1, 2, 3… without repeats.
- Resuming a corpus reads its notices as on receipt, OAI header included: a stored notice whose header names another document is fetched again. The notice is parsed once instead of twice.
- The corpus index no longer reads every known absence after each stored artifact: 68 ms per artifact at 100,000 absences before, one lookup now.
- `docs/quotas.md` gives what each common operation costs in requests, by quota bucket, and how long a corpus takes at the default pace; `tests/test_request_costs.py` checks the table.
- Resuming a corpus validates its IIIF manifests as on receipt (context, type, canvases, rights, and the ARK of every canvas) instead of only their `id`.
- Sound-only documents (`nbVueImages` 0, `nbVueAudio` > 0) are accepted.
- `Page.iiif_info()` keeps the size of the image for the regions and tiles of the same view, and an image asked wider than it is uses that size: one `info.json` request less each time.
- `search_all` and `search_text_all` detect a record of any earlier page, identified by its ARK, not only of the previous page.
- JPEG headers: reading stops at the end-of-image marker, so zero padding after it no longer raises an error (found by the mutation tests).
- An XML response declaring an unknown encoding raises `GallicaResponseError` instead of `LookupError` (found by the generative tests).
- `DublinCoreRecord` copies its fields into a read-only mapping: changing the source mapping no longer changes the record.
- `Corpus`: `pagination.xml` is stored byte for byte as received, and the artifact fingerprint includes the gateway base URL (artifact contract 3), so resuming from another gateway fetches again. Corpora written before are fetched again once.

### Added

- SRU records keep what the service says besides Dublin Core: `SearchResults.items` are `SearchRecord`s with their absolute `position` (the gateway numbers `recordPosition` from 0 in every page; the SDK checks the sequence and `nextRecordPosition`), their `ark` (`extraRecordData/uri`, which must agree with `dc:identifier`), and `extra` (`typedoc`, `nqamoyen` checked as a percentage, `firstIndexationDate`…). `total_uncollapsed` gives `numberOfRecordsDecollapser`; `search(collapsing=False)` and `search_all(collapsing=False)` list records without grouping.
- `DocumentMetadata` reads the whole OAIRecord: `datestamp`, `set_specs`, `document_type` (`typedoc`), `provenance`, `first_indexation_date` (as served), `announced_views` (« Nombre total de vues »), `catalogue_ark` and `catalogue_url`, `visibility_rights`. A non-numeric `nqamoyen` is an error instead of `None`; a record of another document raises `GallicaIdentityError`.
- `PaginationPage.width` and `height`: the size of each view's image (`image_width`, `image_height`), checked positive. A pagination that lists a different number of views than `nbVueImages` is refused (checked on a monograph, a print and a press issue).
- IIIF Presentation 3 manifests are read (`gallica.formats.iiif`): `manifest.canvases` (`IIIFCanvas`: view, label, size or duration, image service), checked to be views 1, 2, 3… in order, and `manifest.rights` (`Rights`: rights URI, required statement, providers).
- `Page.evidence(query)`: every occurrence of a query on a view as an `Evidence` (region in image pixels, IIIF region URL within the published size limit, canvas fragment, permalink, ALTO string id, identity status, retrieval time). `gallica.geometry`: `CoordinateSpace` and `Region`, whose scaling refuses spaces of different aspect ratios.
- TEI tables of contents are read (`gallica.formats.toc`): `toc.entries` (`TocEntry`: title, printed page label, target view, level, entry id), and `toc.identity` compares `text/@id` and the link targets with the ARK number.
- `Gallica(application=...)` and `Transport(application=...)` append an application identifier to the `User-Agent`.
- The `gallica` logger records each response (DEBUG) and each retry (WARNING) with structured `gallica_*` fields; `gallica.logs.JsonFormatter` writes them as JSON lines. No handler is installed and no telemetry is sent.
- CI audits the runtime dependencies with `pip-audit`; releases carry a CycloneDX SBOM (`scripts/audit_dependencies.sh`).
- Architecture decision records in `docs/adr/`; module layers are `import-linter` contracts checked in CI, and every gateway path, permalink and catalogue address comes from `gallica.routes` (`PATHS`, `permalink`).
- Corpus export (`gallica.export.export_bag`, `gallica export`): a BagIt 1.0 bag whose payload is an RO-Crate 1.1. Every file is checked against the journal before it is copied; the bag is built aside and renamed; the license is required and never guessed. CI validates exports with `bagit` and `rocrate-validator` (extra `validation`).
- Interruption tests of the corpus: a Hypothesis property (500 draws) crashes a run at any disk write, before, during or after it, once or twice, then checks that resuming gives the files of an uninterrupted run, a consistent journal, no further request and a valid export.
- `Corpus.fetch_iter()` yields each document's result without keeping them; resume looks artifacts up in a SQLite index of the journal (`.artifacts-index.sqlite`, a cache rebuilt from the journal when missing, damaged or out of step), so memory no longer grows with the corpus. `scripts/bench_corpus_scale.py` and the `scale` workflow check one million artifacts resumed without network in under 10 minutes and 500 MB.
- Branch coverage floors: 93 % in total, 95 % on each validation layer (`formats`, `identity`, `parsing`; `scripts/check_coverage.py` in CI). `parsing` joins the mutation-tested layers.
- Corpus runs and plans (roadmap F1, F2): every run has a `run_id` (UUIDv7) carried by each journal and manifest line, and a plan (gateway, documents, artifacts, views, image width) identified by `plan_id`, the SHA-256 of its canonical JSON; `runs.jsonl` records each run's start with its plan and its end. `Corpus.fetch_iter` returns a `CorpusRun` that knows both before the first document; `CorpusReport` carries them. Manifest version 4.
- The roadmap traceability table (§ 8) gives the state of every audit point with the tests that close it, checked to exist; a test keeps the `Beta` classifier until a final 1.x.
- `scripts/mcp_server.py`: a dependency-free prototype MCP server (stdio) serving one tool per CLI command from `agent/mcp-tools.json` and returning the CLI envelope as `structuredContent` (roadmap phase 5).
- The command line output is described by a JSON Schema 2020-12 generated from the dataclasses (`docs/reference/cli-output.schema.json`, `gallica.schema`), validated by the tests against the real output of every command; `agent/mcp-tools.json` gives one MCP tool descriptor per command; each command names a capability (roadmap G).
- Exports refuse a directory that is not a corpus instead of creating it.
- An ALTO file whose document number is padded with zeros (`alto.081426`) is no longer refused as another document's.
- A corpus records a document as having no OCR only when every service asked agrees: `hasContent=false` in the pagination, no OCR quality in the notice, and neither ALTO nor text for the first, middle and last views (six requests at most). The pagination alone is wrong for some documents, and a single HTTP 500 can be an incident: both made a corpus skip existing OCR and call itself complete. `CorpusAbsence.checked_at` and `probed_views` say when and where; an absence recorded without `probed_views` is asked again.
- A refused access (HTTP 401 or 403) to the ALTO is recorded as a failure, no longer as an absence of OCR.
- Resuming a corpus is about 13 % faster: the index keeps the lines of the journal as they are.
- `manifest.jsonl` gave truncated paths for a corpus written in the current directory (`.`).
- `Retry-After: 0`, or a date in the past, no longer makes the retries immediate: they wait 1, 2, then 4 seconds.
- A refused TLS certificate is not retried, and its `GallicaConnectionError` is not `retryable`.
- `SQLiteLimiterBackend`: an image transfer longer than a minute could erase the bytes another process had reserved.
- An issue whose label and `dayOfYear` give two different days has no date and says why (`Issue.problem`); it used to get the day of the service, or to make the whole year unreadable. `issue()` and `issues_on()` then raise an error rather than answer that no issue was published that day.
- A refused ALTO file is kept on the error (`GallicaResponseError.content`).
- Exports and `corpus-status` no longer count a file that the checks of a later version refused. An export no longer deletes the `.partial` directory of another one.
- `normalize_ark` accepts `www.gallica.bnf.fr`, addresses without `https://` and `gallica.bnf.fr/iiif/ark:/…`.
- A redirection from http to https is followed between the default ports only.
- New commands: `gallica corpus` downloads documents into a resumable corpus (exit code 5 when some artifacts failed), `gallica alto` gives the OCR of a view with its boxes, `gallica image` saves a view. New options: `--base-url`, `--application`. Ctrl-C ends with the JSON envelope and exit code 130. `gallica issues` gives `problem`.
- Scale bench: `bench_corpus_scale.py` prints and limits the processor time (`--max-cpu-seconds`, 400 s in the `scale` workflow) instead of the duration, which is mostly the wait for the disk (198 to 899 s for a million artifacts on GitHub runners).
- `Corpus.status()`, `export_bag` and `export_csv` read the journal as a stream: their memory no longer grows with the corpus (about 50 MB instead of 4 GB for a million artifacts). New `Corpus.status_iter()` gives the status one document at a time.
- **Breaking.** `gallica corpus-status` prints a summary (counts by state, first incomplete documents); `--all` prints every artifact as before. In exports, the rows of the table and the lines of the journal are grouped by document.
- The documentation says how to install the SDK while it is not on PyPI. Two stray images are gone from the repository.
- The corpus journal and manifest keep the OCR date and software written in each ALTO file (`ocr_date`, `ocr_software`).
- **Breaking.** Only IIIF 3 is read, the version the gateway serves: `version` is gone from `IIIFPresentationManifest` and `IIIFImageInfo`, and `IIIFImageInfo.profiles` is `profile`.
- `scripts/planted_faults.py` breaks each guarantee of `docs/garanties.md` on purpose and checks that the test cited for it fails (CI job `guarantees`): each of the 119 cited tests has its fault. Nine tests that missed theirs are stronger.
- The published quotas are compared with the text of the public page itself, kept in the tests and read again each week by the `live` workflow.
- The command line and the MCP server write UTF-8 on every system. On Windows, a redirected output took the encoding of the system, and a title it cannot write (Cyrillic, for example) ended in an error without the JSON envelope.
- `capabilities()` names every service a call may use: `Page.alto` may also read the pagination and the text, `Page.image` the `info.json`. The recipe that locates a word uses `Page.evidence`.
- The public API page lists the documented names outside `gallica` itself (limiter backends, exports, `JsonFormatter`, pacing helpers) and the exit codes.
- `scripts/capture_gateway_fixtures.py` captures the fixtures it is given instead of all of them, and an outage no longer replaces one.
- The `live` workflow also runs the examples. The proposed ruleset requires the jobs `guarantees` and `export-validation`.
- The byte budget of images counts each image in advance, so transfers under way are known to every thread and process. **Breaking** for a backend of your own: `LimiterBackend.reserve()` takes `expected` and `record_transfer()` takes `transfer`.
- The `gallica` commands of one user share their pacing through a state file (`GALLICA_LIMITER` chooses another one, or `off`). `gallica search --ungrouped` lists documents one by one.
- `Transport(max_transfer_seconds=600)` bounds a whole response. A client of your own without a `User-Agent` gets the one of the SDK. A wall clock set back no longer blocks `SQLiteLimiterBackend`.
- **Breaking.** One faulty record no longer makes a page of results unreadable: it is given without an ARK and says why (`SearchRecord.problem`), and the report of a walk lists it. An irregular pagination keeps its counts but gives no page number (`Pagination.anomalies`).
- **Breaking.** `collapsing` is `True` by default instead of `None`, and always sent: same results, but the grouping is explicit.
- `Pagination.views_of("12r")` finds the views of a page or folio. `cql_quote()` writes a value as a CQL string. `ResourceRef` reads the links of the address bar (`.item.r=…`, `.item.zoom`, `/date184001`). A document not found under an ARK whose check character is wrong says so.
- **Breaking.** `Periodical.issues()`, `issues_on()` and `issue()` return `Issue` objects: ARK, label, date, precision, document. An issue that the service dates only by its year (an almanac, given as day 1) no longer passes for an issue of 1 January. `Periodical.all_issues()` compares the list with the total announced. Several issues on one day raise `GallicaAmbiguousIssueError`.
- **Breaking.** A table of contents keeps every link of an entry (`TocEntry.targets`) and the titles of its parts (`section`); the tables of sound recordings are read, and `TocDocument.unread_links` counts what is not.
- Notices keep the language of each value (`values("rights", lang="fre")`, `languages`), `publication_years` reads `dc:date`, `first_indexation_date` is a `date`, `periodical_ark` links an issue to its title. Two contradictory view counts no longer make a notice unreadable.
- `Page.image(region=…)` returns part of a view at full resolution, `height=` sets the height, `Page.tiles()` cuts a view into regions the gateway serves without reduction; `Region.from_alto()` and `Region.padded()`. `gif` is no longer accepted: the gateway does not offer it.
- The issues of a year are read again after ten minutes instead of being kept as long as the process lives.
- **Breaking.** `Page.alto()` and `Page.iiif_alto()` return an `AltoPage`: text with the words cut by a line break joined (`text()`), blocks, lines and words with their box and confidence, OCR date and software. The bytes are in `.xml`.
- **Breaking.** Exports say what is not in them. The bag carries `runs.jsonl`, the responses as received, the failures and the absences, a completeness sentence (`bag-info.txt` and crate) and one `CreateAction` per run; its `data/` directory is itself a corpus that `Corpus.status` reads. The CSV table has a row per failure and absence (`outcome`, `error`).
- **Breaking.** Exports no longer present the notice's `dc:rights` as a copyright notice: it is exported as Dublin Core (`dcRights`, column `dc_rights`), and the rights URI and required statement of the IIIF manifest, when stored, as `license` and `creditText` (columns `rights_uri`, `required_statement`).
- A read-only corpus can be exported.
- **Breaking.** New corpus format (a corpus begun with 0.9 is fetched again on resume). Every response is kept as received beside what the SDK derives from it (`oai_record.xml`, `text.received.txt`, `alto.received.xml`), and the journal records its SHA-256, the transformation, the identity, the encoding and the address that answered. `metadata.json` no longer embeds `raw_xml` and holds every field of the notice.
- Corpus: a document without OCR is recorded as such (`CorpusAbsence`, state `absent`) without a request, instead of one HTTP 500 per view; a view without text has the outcome `empty`; a 500 on the ALTO of a document with OCR is `retryable`.
- `Gallica.corpus()` accepts the result of `search()` or `search_all()` and records the query, its report and the records left out. The plan carries the strict mode, and each run the pacing applied.
- `Corpus.fetch(iiif_manifest=True)` stores the manifest, with the rights URI and the required statement.
- **Breaking.** `temporal` values say what the dates prove: `one-run`, `same-notice`, `notice-changed`, `unknown`.
- **Breaking.** `IdentityStatus.PARTIAL`: `verified` now means that the response gives the full ARK (and the view or year asked). ALTO, TEI tables of contents and ContentSearch positions, which carry only the ARK's number or the view, become `partial`, and so does `Evidence.identity`. `IdentityEvidence.scopes` says what matched.
- New `fetch_text`, `fetch_alto`, `fetch_image`, `fetch_metadata`, `fetch_pagination` and `fetch_iiif_manifest` return a `Fetched`: the value with the bytes as received, the address that answered, the time, the identity, the encoding and the transformation.
- `Page.alto` raises `GallicaNoOcrError` for a document without OCR, which used to look like a server failure (HTTP 500), when the pagination says so and the view has no text.
- Strict mode: a ContentSearch without hits is no longer refused. A total that changes during `search_all` is reported (`complete_with_drift`) whatever the mode: strict mode is about identity only.
- **Breaking.** Search results are made of `SearchRecord` only: iterating over `SearchResults` or `search_all()` gives them, `SearchResults.records` too; `SearchResults.items` and `SearchWalk.items()`/`next_item()` are gone. `record.title`, `values()`, `first()` still work; the notice is `record.dublin_core`. `record.ark` and `results.arks` used to ignore the ARK of press issues, so that the documented search-to-corpus recipe built an empty corpus for the press. New: `results.without_ark`, `record.periodical_ark`, `link`, `provenance`. `write_jsonl` adds `position` and `extra`, and writes atomically. `gallica search` outputs `records` where it output `items`.
- `Page.image` no longer fails on a view narrower than the requested width (1000 px by default): the gateway refuses to enlarge, so the image comes at the view's own width.
- Redirections are checked instead of followed blindly: one that leads to another document, another view or another host raises the new `GallicaRedirectError` (`location`, `ark`) without being requested. The text or image of another document could be returned as the one asked for. Redirections within the same resource are followed and paced.
- `Corpus.fetch` waits out the pauses the gateway asks for, up to `max_pause` (one hour by default), then asks for the same artifact again; beyond, it stops with `GallicaRateLimitError` and nothing more is recorded as failed. A long `Retry-After` used to fail every remaining artifact.
- `search_all` can be taken up: after a failed request the same walk asks for the same page again, and `start_record` goes on from the `next_record` of a report. An interrupted walk no longer looks finished, and its report is always there. New status `limited` when `limit` stops the walk before the total.
- CLI: argument errors, system errors and unforeseen ones get the JSON envelope too. `corpus-status` refuses a directory that is not a corpus.
- CSV export: titles, rights and sources are written as the notice gives them. `spreadsheet_safe=True` (`export_csv`, `export_bag`) or `--spreadsheet-safe` puts an apostrophe before one that starts like a spreadsheet formula.
- JSON or TEI nested beyond Python's stack, `NaN` in JSON and absurd `Retry-After` values are refused or bounded instead of escaping as `RecursionError` or `ValueError`.
- Documents with sound and images are no longer refused (found by the observations of documentary bench A3). The ranks of their pagination (`ordre`) also count the sound views, which are not listed; the images are still requested as `f1`, `f2`…: the new `PaginationPage.view` gives that number, and `order` stays the service's rank. A width or height of `-1` in the pagination means "unknown" (`None`) instead of failing the document. A TEI table of contents whose `text/@id` is padded with zeros (`tdm.0127780` for `bpt6k127780h`) is no longer a contradiction. Real responses are fixtures.
- Documentary bench A3: the first selection (`bench/documents.csv`, 46 documents in 18 of 27 strata) drawn from the public SRU by the `banc` workflow; the remaining strata need a hand pick.
- SRU results with press issues or partners' records no longer fail the whole page (found by the first selection of documentary bench A3 on the public gateway). A press issue's record cites its title's list of issues (`…/date`) as its only Gallica identifier: that no longer contradicts `uri`, `DublinCoreRecord.ark` is `None` for it, and the title is in the new `periodical_arks` (`document_arks` gives the others). A partner's record has an OAI identifier of its repository as `uri`: its `ark` is `None` and `extra["link"]` gives the document. Real responses of both kinds are now fixtures.
- Exports carry, for each document, its title, rights (`dc:rights`) and source (`dc:source`) as its stored notice gives them (roadmap F8): `copyrightNotice` and `creditText` in the RO-Crate, columns of `artifacts.csv`, a new table inside the bag. `export_csv()` and `gallica export-csv` write that table alone.
- Resume revalidates every stored file with the current validators before reusing it, and fetches again what they refuse (`"event": "rejected"` in the journal). Freshness (roadmap F4): `max_age` and `revalidate="if-changed"` (reads each notice; fetches the whole document again when its OAI `datestamp` changed). Temporal consistency (roadmap F5): each record keeps the `datestamp` read by its run (`version`), and each document gets `temporal`: `consistent`, `mixed` or `unknown`.
- `Corpus.status()` and `gallica corpus-status` (roadmap F6): expected against stored artifacts, document by document, without network: `stored`, `failed` (with the error type), `damaged` or `missing`; `verify=True` also checks every SHA-256.
- `docs/garanties.md`: every guarantee with the tests that prove it; `tests/test_guarantees.py` checks that each cited test exists (roadmap J).
- Documentary bench (roadmap A3): `bench/strata.json` (27 strata of the roadmap, 58 documents), `scripts/document_bench.py` (`select` from the public SRU, `observe` every artifact's issue and identity, `check` against a reviewed oracle) and the `banc` workflow, run from a public network.
- `RedisLimiterBackend` (extra `redis`): the limiter state in a Redis server, for several machines behind one public address; one Lua script per operation, timed by the server clock. The `redis-backend` CI job runs the shared property suite on a real server.
- The rate limiter keeps its state in a backend (`gallica.limiting`): in memory by default, or `SQLiteLimiterBackend`, a SQLite file shared by the processes of one machine (`RateLimiter(backend=...)`). Both satisfy the same property tests; a test runs four real processes on one file.
- `search_all()` returns a `SearchWalk`: still an iterator of `DublinCoreRecord`, with `items()` for `SearchRecord`s and a `report` (`SearchReport`: status `complete`, `complete_with_drift` or `incomplete`, totals at start and end, times, anomalies) once the walk ends. An exhaustive walk asks the total again at the end (one more SRU request); a change is reported as drift, and is an error in strict mode.
- Identity of responses (`gallica.identity`, [`docs/identite.md`](docs/identite.md)): the identifiers each response carries (OAI header, `idUPN`, `info.json` and manifest ids, ALTO `@ID`, `fileName` and `Page/@ID`, ContentSearch `p_id`, `parentArk` and date of Issues) are compared with the request. Results carry an `identity` field (`verified`, `unverifiable` or `contradicted`); a contradiction raises the new `GallicaIdentityError`, and `Gallica(strict=True)` also refuses unverifiable responses.
- `ResourceRef` (`gallica.ids`): a lossless reference to a Gallica link (view, view range, format suffix, periodical date, query), with `permalink()`, and a check of the NOID check character that ends every Gallica ARK.
- `gallica.formats`: pure parsers for image headers, plain text and ALTO.
- `Pagination.raw_content`: the response body as received.
- Generative tests (Hypothesis) of every parser: any input gives a valid model or the parser's typed error, and no parsed number is NaN or infinite.
- Mutation testing of `gallica.formats`, `gallica.identity` and `gallica.ids` (mutmut, configured in `pyproject.toml`; workflow `mutation`): 99 % of mutants detected, floor 95 %. Equivalent mutants are marked `# pragma: no mutate`. The coverage floor rises to 90 %.
- `gallica.quotas`: the published quota table with its source and date, and `intervals_for(share)` / `image_bytes_for(share)` to derive a limiter from a chosen fraction of it (default 0.9).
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
