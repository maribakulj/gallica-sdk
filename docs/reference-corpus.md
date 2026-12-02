# Reference corpus and validation protocol

This project distinguishes three kinds of evidence. A successful deterministic test proves behaviour for the specified input; it does not demonstrate current public service availability.

| Layer | Contents | Current state |
|---|---|---|
| Synthetic responses | `tests/fixtures/reference/responses.json`: 40 explicitly authored cases across 12 operation families, including empty, malformed and blocked responses | Executed by the deterministic suite |
| Synthetic workflows | Search across two SRU pages, corpus acquisition, HTTP denial, targeted resume, image variants and CLI/Python parity | Executed by the deterministic suite |
| Real captures | Versioned selection plan and provenance-bearing recorded public responses | Not acquired in this tranche |

Synthetic identifiers are fictional. The image fixtures only exercise binary signature validation; they are not valid photographic files or proof of image decoding. The manifest/ALTO fixtures exercise the documented semantic minimum, not full standards conformance. Synthetic payloads must never be labelled recorded or live.

## Real-resource target

The inventory `tests/fixtures/reference/live-selection.json` contains eight historical identifiers used by existing live tests, including a periodical parent and an expected dated issue. Their historical test role is preserved, but they have not been independently classified into sampling strata or reacquired.

Target: 40 distinct resource identifiers, with one primary stratum per resource to avoid double counting.

| Primary stratum | Target |
|---|---:|
| OCR monographs | 6 |
| Manuscripts | 5 |
| Periodicals | 6 |
| Iconographic documents | 5 |
| Documents without OCR | 4 |
| Complex pagination | 5 |
| IIIF variants | 5 |
| Unavailable or atypical resources | 4 |

Selection criteria: verify identity, document type, language/period where useful, available representations and applicable rights; include genuinely blank pages, non-Latin OCR when available, duplicate printed labels, multiple same-day issues and genuine absent representations when verified. The sample is purposive and not statistically representative of all Gallica.

## Acquisition procedure

1. Confirm authorized machine access and the current published provider policy. Use the existing shared transport; do not work around a refusal, rotate IPs, or increase parallelism to force access.
2. Select candidates from published catalogue records; verify each identifier and assign exactly one primary stratum. Do not equate catalogue availability with representation availability.
3. For each authorized, small probe record the nominal request, final response URL, HTTP status, observed UTC timestamp, SDK commit, environment, media type, relevant parameters, and content hash. Preserve response bytes only when redistribution rights allow it; otherwise retain provenance and derived assertions or references.
4. Distinguish an observed access denial from a confirmed missing representation, a malformed payload, and a valid empty result. Never transform a 403 into a negative document fact.
5. For checked-in captures, retain immutable bytes, content hashes, expected outcomes, and rights/source documentation. Review expectations independently of the parser implementation. Test real captures offline; keep revalidation of the live endpoint separate.
6. Re-run the exact bounded service probes from an authorized environment and retain independent observations. A historical capture is not current operational evidence.

As of 2026-12-02, the latest [validation run](https://github.com/maribakulj/gallica-sdk/actions/runs/46855839491) on the pagination branch reported 14 failed live tests and 3 passed; all eleven independently split primitive probes returned HTTP 403. The [diagnostic artifact](https://github.com/maribakulj/gallica-sdk/actions/runs/46855839491/artifacts/15590168514) is retained. The successful cases may represent correctly classified restrictions rather than successful downloads. There are zero new verified real captures in this inventory.

## Offline execution

```bash
pytest -q tests/test_reference_responses.py tests/test_reference_workflows.py
pytest -m "not live"
```

The test corpus is deliberately kept separate from release attestations. No claim of live compatibility, service-wide exhaustiveness, independent agent benchmarking or real-resource coverage follows solely from this suite.
