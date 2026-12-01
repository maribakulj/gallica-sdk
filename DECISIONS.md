# Stabilization decisions

Status: proposed, not accepted architecture changes. No production change in the audit tranche.

| ID | Proposed choice | Alternatives / open question |
|---|---|---|
| D01 | Preserve Python, httpx, synchronous client and thin facades. | No full rewrite, async or extra network layer. |
| D02 | Retain a small exception hierarchy and structured classification. | Confirm documented negative responses per service; retain httpx information. |
| D03 | Use a shared, injectable quota limiter with a service registry. | Exact policies, endpoint grouping, byte accounting and effective date need external confirmation. |
| D04 | Keep JSONL initially, journal per artifact, lock single writer. | SQLite only if tests/measurements justify. Specify file/journal crash gap and legacy manifest migration. |
| D05 | Separate request identity from content identity; variant-specific paths. | Path migration and compatibility reviewed before implementation. |
| D06 | Preserve view qualifiers or reject them explicitly; keep page() as compatible view alias. | Validate actual identifier grammar. |
| D07 | Expose all matching issues explicitly; define behavior of issue() on ambiguity. | Preserve convenience method where possible. |
| D08 | Distinguish support, observation, applicability; keep partial run reports separate from release attestation. | Decide schema version and compatibility. |
| D09 | Derive mechanically available signatures, keep semantic declarations explicit. | Avoid generic workflow engine or RDF ontology. |
| D10 | Release gates prioritize correctness, not feature count. | MCP, async, PDF and comparative research not release blockers. |

Any deliberate public API change updates the public API audit, compatibility tests, changelog, and related contracts in the same PR.
