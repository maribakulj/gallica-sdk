# Audit baseline 0.2.0

## Provenance and limitations

- Baseline: `280a8b9ccecdaaf378c4bdb94d7dbdce7148f791` (main).
- Package: 0.2.0rc1; Python >= 3.11; httpx is the sole runtime dependency.
- Static review of client, document, periodical, ark, parsing, transport, corpus, evidence, reference, operational, agent, public API docs, and live tests.
- Git clone failed in the audit environment (DNS resolution of github.com unavailable). GitHub file access works. No local full test execution, coverage figure, or live service verdict is claimed.
- GitHub combined commit statuses returned an empty list; the available workflow-run lookup returned no PR-triggered run for the baseline. This does not establish that the main CI passed or failed.
- CI configuration: Python 3.11–3.14; Ruff, strict mypy, non-live pytest, 85% branch coverage floor, docs generation check, Windows/macOS smoke, package, notebooks and live tests. These are configured gates, not measured outcomes.

## Findings

| ID | Priority | Static finding | Test / next verification |
|---|---|---|---|
| A01 | P0 | SRU missing numberOfRecords and query diagnostics can become empty successful results. | test_sru_missing_counter_is_not_empty_search; test_sru_diagnostic_is_not_empty_search |
| A02 | P0 | OAIRecord returns empty DC when no DC element exists. | test_oai_missing_record_is_not_success |
| A03 | P0 | ContentSearch defaults missing countResults to zero. | test_content_search_missing_counter_is_not_empty_search |
| A04 | P0 | Most calls use an unpaced default bucket; no global limit or byte budget. | Confirm current BnF quotas, endpoint membership, unit and window; then deterministic clock tests. |
| A05 | P0 | Corpus appends its manifest after all artifacts for one ARK; interruption loses reuse evidence for previously written artifacts. | test_interrupted_document_reuses_committed_artifacts |
| A06 | P1 | Distinct image widths share image.jpg and overwrite previous artifacts. | test_distinct_image_variants_do_not_overwrite |
| A07 | P1 | ALTO root alone is accepted, without a Layout/Page. | test_alto_root_alone_is_not_an_alto_document; validate real dialects before deciding structural minimum. |
| A08 | P1 | Image content-type alone is accepted, regardless of bytes. | test_image_media_type_does_not_prove_image_content |
| A09 | P1 | Arbitrary JSON with an id can be accepted as an unknown IIIF manifest. | test_arbitrary_json_identifier_is_not_iiif_manifest |
| A10 | P1 | Future observation timestamps are classified fresh. | test_future_observation_is_not_fresh |
| A11 | P1 | Evidence compatibility with consumer contract is not checked; aggregate tests and all-or-nothing attestation obscure partial availability. | Scope/compatibility design and CI-report tests. |
| A12 | P1 | Categories live test does not catch actual HTTP 403 like the IIIF Presentation test does. | Mock HTTP 403; confirm documented expected classification. |
| A13 | P1 | OCR HTML is written to text.txt; arbitrary nonempty HTML can pass text/TOC validation. | Inspect representative valid and invalid HTML before establishing a reliable discriminator. |
| A14 | P1 | ARK normalization discards qualifiers; Page is a view; Issues returns only the first matching issue. | Document identifier grammar and multiplicity before changing the public surface. |
| A15 | P2 | Descriptive constraints/signatures/statuses live in multiple Python registries. | Inventory sources and assess drift; not every duplication is a defect. |

The dedicated regression file is `tests/test_audit_020_regressions.py`. Twelve tests are defined: ten expected to fail on the baseline and two controls expected to pass. These are static predictions, not execution results. No xfail or skip is used. The draft audit branch is intentionally not mergeable as a finished feature.

## Reproduction (offline)

```bash
python -m pip install -e '.[dev]'
python -m pytest -q tests/test_audit_020_regressions.py
ruff check src tests
mypy src/gallica
pytest -m 'not live' --cov=gallica --cov-report=term-missing
python scripts/generate_docs.py --check
```

Run the original non-live suite separately if measuring the baseline before the new regression file, preferably from a clean checkout of the baseline commit. Do not reduce coverage or suppress failures. Live runs are separate from synthetic tests and must respect confirmed upstream quotas.

## Observed CI result (2026-12-01)

[CI run 46679219109](https://github.com/maribakulj/gallica-sdk/actions/runs/46679219109) on audit commit `20e183a` confirmed all ten predicted red tests and both positive controls. The non-live suite reported 11 failed, 150 passed, 7 deselected; branch-inclusive coverage 89.39% (above 85% floor). The eleventh failure was the pre-existing `test_attestation_resolves_current_operational_freshness`, whose fixed September observation is compared to the actual current date. This is a time-dependent test defect, not evidence that the SDK freshness window is wrong.

Ruff flagged an import order issue in the new test file (corrected separately). Mypy and the test matrix were not completed on this run. Package and platform smoke jobs passed. Live: 6 failed, 1 passed; HTTP 403 responses affected SRU, Categories, OCR and corpus retrieval. The notebooks job also failed on SRU HTTP 403. These observations refer to this GitHub runner, not universal availability. No new manual live probes were initiated.

The audit regression tests remain deliberately red until their corresponding fixes. Focused fixes branch from main, carrying only relevant regression tests; this draft is a record of the defects, not a merge candidate.
