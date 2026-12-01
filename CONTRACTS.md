# Proposed stabilization contracts

Status: draft for review. These are intended invariants, not claims that main already satisfies them. Existing public compatibility rules remain until explicitly revised.

| ID | Invariant | Acceptance oracle |
|---|---|---|
| I01 | Identifier granularity is not silently discarded. | Qualified identifiers preserved or rejected explicitly; document projection deliberate. |
| I02 | Digital views are distinct from logical page labels. | Fixture with repeated or nonnumeric page labels. |
| I03 | Valid empty results are supported. | Explicit zero-result SRU and ContentSearch controls. |
| I04 | Invalid responses or diagnostics cannot be successful absence. | Missing counters, diagnostics, missing records. |
| I05 | HTTP success alone does not establish representation validity. | Synthetic invalid responses with HTTP 200. |
| I06 | Output format reflects the actual representation. | HTML, XML, JSON and image fixtures with incorrect media types. |
| I07 | Transformations are explicit and raw source is preserved or retrievable. | Compare source and projected metadata. |
| I08 | All network operations share the transport policy. | Mock transport and endpoint coverage. |
| I09 | Every request respects all applicable verified quota policies within the limiter scope. | Simulated clock, overlapping policy groups. |
| I10 | Retries count against applicable request budgets. | Mock 429/503 and retry sequence. |
| I11 | Reuse requires identity and verified content integrity. | Altered/truncated artifact and changed parameters. |
| I12 | Previously committed artifacts survive interruption of another artifact. | KeyboardInterrupt on second view. |
| I13 | Distinct representation variants do not overwrite implicitly. | Two different image widths in one corpus. |
| I14 | Observations identify service, scope, environment and contract version. | Observation schema and validation. |
| I15 | Test result and service outcome are independent. | Simulated blocked response with passing handling test. |
| I16 | Evidence is not fresh or applicable outside its time and compatibility scope. | Future dates, stale dates, incompatible versions. |
| I17 | Machine contracts match actual implemented behavior. | Signature/schema checks and executable constraints. |
| I18 | Costly bulk work is explicit. | Missing view selection rejected; no implicit network operations in handle constructors. |

## Semantic distinction

A valid empty response must satisfy its own service contract. Missing fields are not evidence of absence. A documented no-resource response may be represented as absence only if its meaning is explicit. Unknown payloads are protocol errors. Preserve HTTP status and original exceptions when useful; classify errors consistently for corpus and CLI.

A minimal content validator should reject unrelated payloads without rejecting legitimate historic dialects; full standards conformance is not the SDK's mission.

## Quota scope

No guarantee of compliance across arbitrary processes or hosts sharing an IP. A shared limiter can guarantee only its own accounted traffic, within verified policy definitions. Byte-based caps require an explicit accounting rule and cannot be guaranteed prospectively for responses of unknown size without bounding or reserving transfer.
