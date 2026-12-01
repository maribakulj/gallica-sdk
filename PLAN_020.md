# Plan 0.2.0 stabilization

Goal: a small reliable Gallica SDK and evidence-aware programmable reference. Each tranche has an independent regression test, review and documented acceptance criteria.

| Step | Scope | Depends on | Exit condition | State |
|---|---|---|---|---|
| 0 | Baseline, contradictory static audit, regression counterexamples | — | Reproducible baseline and expected failures reviewed | In progress; audit files and regression tests authored, execution pending |
| 1 | Review invariants, decisions and compatibility | 0 | Approve or revise CONTRACTS and DECISIONS | Proposed |
| 2 | Shared transport quotas and retry policy | 1 | Verified policies and offline clock tests | Not started |
| 3 | Diagnostics, absence, payload validity, pagination | 1 | No false successes in regression fixtures | Not started |
| 4 | Corpus journal, variant identity and provenance | 2, 3 | Crash/restart and corruption tests pass | Not started |
| 5 | Identifiers, views, issues, IIIF distinctions | 1, 3 | Granularity and multiplicity preserved | Not started |
| 6 | Evidence scope, partial observations, applicability | 2–5 | Independent observations and compatible attestations | Not started |
| 7 | Structured machine contracts and CLI parity | 6 | Schema and runtime semantics agree | Not started |
| 8 | Representative fixtures and bounded live validation | 2–7 | Verified scenarios and honest service limitations | Not started |
| 9 | Distribution, governance, release | 8 | Release-readiness gates and package verification | Not started |

## Merge discipline

The audit draft contains intentionally red tests and must not be merged as a passing baseline. Review the counterexamples and their observed results. Then carry tests into focused correction PRs together with the corresponding implementation, or maintain a reviewed integration branch until all included regression tests pass. Do not use blanket xfail/skip or relax coverage to make CI green.

The default CI already includes live and notebook jobs on pull requests. Avoid additional manual live runs until quota policy is verified. Full local baseline and coverage remain pending due to inaccessible git clone in the current audit environment.

First correction PR after review: implement the verified transport policy (Step 2); diagnostics (Step 3) can progress independently once contracts are accepted. No new endpoints until correctness is consolidated.
