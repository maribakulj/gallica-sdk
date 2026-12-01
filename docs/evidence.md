# Validation evidence and provenance

`gallica-sdk` distinguishes four things that are easy to conflate: implementation, evidence declaration, live observation and validation attestation.

A capability may exist in Python. The programmable reference links network-facing behavior to a stable live-test evidence ID. During a live run, independent probes record what the public service actually did. Each declared probe has an explicit `scope` identifying the fixture and operation; current attestations bind this scope and the evidence-contract revision (now 2). The previous aggregate IDs `live.vertical_slice` and `live.document_access` are historical only. Older attestations can retain those records, but they are not mapped to current primitive evidence. Incomplete runs retain diagnostic observations and explicit missing evidence IDs. Only after the complete suite passes can CI emit an attestation binding those observations to one exact commit and one exact GitHub Actions run.

The declaration graph is available through:

```python
from gallica import programmable_reference

reference = programmable_reference()
```

and in the checked-in `reference/gallica-reference.json` file.

## Evidence declarations

Each evidence item has a stable ID, a kind, a status and a repository target. Current kinds are:

- `live-test`: a test that calls public Gallica services;
- `example`: a checked-in workflow intended for humans and coding agents.

Declarations are intentionally observation-free. They do not contain a CI timestamp, commit or run URL, because those facts belong to one execution rather than to the capability definition. The published schema still accepts the old optional observation fields so older schema-2.0 reference files remain readable, but the canonical reference no longer writes them.

## Live observations

When `GALLICA_LIVE_EVIDENCE_PATH` is set, the live suite writes one JSONL observation for every declared live-test evidence ID after the relevant assertions have succeeded. One pytest function may record more than one evidence ID when it validates independently classified services. The observation records:

- the stable evidence ID;
- the observation timestamp;
- `service_outcome` as either `operational` or `environment-limited`;
- an optional detail explaining the limitation.

This distinction matters for tests such as Categories and plain OCR. A test can pass because the SDK correctly rejects an HTML/403 or anti-bot response while the upstream service is still not reproducibly machine-accessible from that runner. A green test therefore does not automatically mean an operational service. Plain OCR has its own `live.text_access` evidence ID so an anti-bot response does not incorrectly downgrade ContentSearch or Issues validated by a separate pytest function. HTTP 403 is explicitly classified for Categories and texteBrut; other unexpected status codes or response errors still fail their tests.

## CI attestations

After the complete live suite passes, CI runs:

```bash
python scripts/generate_evidence_attestation.py
```

The generator reads the JSONL observations and refuses to emit an attestation if any declared live-test evidence ID is missing, duplicated or unknown. The uploaded `evidence-attestation.json` uses schema 3.0 and contains:

- the SDK version and explicit evidence-contract revision;

- the exact commit SHA;
- the exact Actions run URL;
- generation timestamp;
- the observation timestamp for each live evidence ID;
- `test_outcome: passed` for the completed validation;
- the separately recorded `service_outcome`;
- the confidence label associated with the declaration;
- optional limitation detail.

CI uploads `live-evidence-results.jsonl`, the JUnit XML and `live-run-report.json` even when the live-test step fails, subject to runner/artifact availability. The diagnostic report includes test outcomes, observations and missing evidence IDs; missing evidence is never inferred to mean a passed test or an unavailable service. Only a successful complete live suite generates `evidence-attestation.json`. Diagnostic reports cannot be loaded as attestations. A failed test remains a CI failure. New independent probes record an explicit HTTP 403 as `environment-limited` before re-raising; an unexpected parsing or assertion failure creates no positive observation. The diagnostic report includes declared fixture scopes. `declared` is a test declaration, not a claim that the test has passed. Historical `passing-in-ci` labels are not current availability guarantees.

The normal CI live job emits the artifact for validated PR/push runs. A dedicated `Live evidence` workflow also runs every Sunday and can be started manually, so external service changes can be detected even when nobody commits code.

Schema 1.0 and 2.0 attestations with timezone-aware timestamps remain loadable for historical inspection. Schema 1.0 only stored a generic `outcome`, so its service outcome is normalized to `unknown`. Neither legacy schema establishes applicability to the current evidence contract.

## Freshness

Without an explicit current attestation, live freshness is intentionally `unknown`:

```python
from gallica import evidence_freshness

assert evidence_freshness()[0]["state"] == "unknown"
```

A downloaded attestation can be loaded and supplied explicitly:

```python
from datetime import date
from gallica import evidence_freshness, load_evidence_attestation

attestation = load_evidence_attestation("evidence-attestation.json")
for item in evidence_freshness(attestation=attestation, as_of=date(2026, 9, 10)):
    print(
        item["id"],
        item["state"],
        item["age_days"],
        item["service_outcome"],
    )
```

Freshness states are `fresh`, `stale`, `failed`, `unknown`, `invalid` and `not-applicable`. A future observation or generation is `invalid`; generation must not precede any observation. All timestamps must carry a timezone; age uses UTC calendar days. With an explicit `as_of` date, the assessment is at UTC calendar-day granularity. Without it, future instants on the current day are also invalid. `applicability` is separately reported as `compatible`, `incompatible`, `unknown` or `not-applicable`. Compatibility requires matching SDK version and evidence-contract revision; it does not prove that the installed code is identical to the recorded commit or that the attestation is authentic. The exact commit and run remain available for independent verification. An incompatible or legacy observation cannot be promoted to fresh evidence. Historical service outcomes are retained, not current availability guarantees. `service_outcome` is reported separately, so a recent `environment-limited` observation is still a fresh observation without being mislabeled as operational. A successful current attestation becomes stale after the declaration's freshness window, currently 14 days for the live tests. That window is project policy, not a BnF guarantee.

Operational contracts accept the same attestation:

```python
from gallica import operational_contract

contract = operational_contract("page_alto", attestation=attestation)
```

Without it, the contract still knows its services and evidence targets, but reports live freshness as `unknown`.

## Capability links

Every declared operational capability has exactly one `capability_evidence` record. It identifies the Gallica service IDs involved, the evidence IDs that validate the behavior, and an optional minimal example.

For example, an agent can inspect `page_alto`, see that it depends on the `alto` service, and resolve the linked evidence to `tests/test_live.py::test_public_gallica_alto`. Composite corpus validation is deliberately separate from primitive validation.

Local handle constructors such as `Gallica.document()` do not require a public network test because they make no network request themselves.

## Authority

This evidence graph and its CI attestations describe what `gallica-sdk` has implemented and observed. BnF documentation and the public Gallica services remain authoritative. When documentation, implementation and live behavior disagree, the discrepancy should be recorded rather than hidden behind an abstraction.
