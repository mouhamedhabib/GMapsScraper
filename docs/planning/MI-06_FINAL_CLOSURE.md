# MI-06 manual-import final closure

## Decision

The MI-01 through MI-06 manual saved-HTML import infrastructure milestone is
**COMPLETE** as of 2026-12-24. This is an offline infrastructure decision, not
a production Search approval. Production remains **NO-GO** pending separately
approved operational validation.

## Implementation and validation sequence

| Stage | Result |
| --- | --- |
| MI-01 | Added inspect-first import of one locally saved Google Search result page, exact input/configuration evidence, schema-v11 authoritative resolution, required Website Verification, transactional budgets, and manifest-last Search publication. |
| MI-02 | Real-HTML validation found that a raw Search title could cross the Website Verification boundary as authoritative identity. The result was treated as a confirmed defect, not acceptance evidence. |
| MI-03 | Replaced raw-title authority with typed identity provenance and V3 corroboration. Search titles are evidence-only; exact operator identities are authoritative; the matched first-party identity reaches the unchanged resolver. The then-current full offline suite passed 1,088 tests. |
| MI-04 | The isolated V3 real-HTML canary completed without external requests: discovery and Website Verification were `SUCCESS`, with 0 accepted, 8 review, 1 rejected, 0 companies, and 0 NEW budget consumed. This demonstrated conservative fail-closed behavior. |
| MI-05 / MI-05B | Bound operator-confirmed identities by exact result key through CLI inspection, persisted configuration, authorization, and execution. The focused suite passed 101 tests; the subsequent isolated run produced 1 NEW, 2 rejected, and 6 review outcomes. |
| MI-06 | Repeated the same import against the same isolated registry with fresh run IDs and exact authorization. The run produced 1 KNOWN, 0 NEW, 2 rejected, and 6 review outcomes, consumed no NEW budget, and preserved the original company identity. |

The latest previously completed full regression recorded for this closure is
**1,093 passing tests**. MI-06 did not repeat that suite because it introduced
no code changes and the approved task explicitly excluded an unnecessary full
rerun.

## Independent MI-06 evidence

The repository `verify_search_dataset()` verifier passed for both datasets
against the shared isolated schema-v11 registry. It reconstructed each
manifest and required artifact from SQLite and found no manifest or byte
differences.

| Run | Status | Accepted CSV | Review CSV | Resolver outcome | NEW consumed |
| --- | --- | ---: | ---: | --- | ---: |
| `manual-search-canary-003-mi05b` | `SUCCESS` | 1 | 6 | `NEW/CREATE_COMPANY` | 1 |
| `manual-search-canary-003-mi06-repeat` | `SUCCESS` | 0 | 6 | `KNOWN/MATCH_ONLY` | 0 |

Both resolver decisions reference authoritative company ID
`28057311-4c8b-5402-958f-9e8854432f25`. The repeat query ledger records
`committed_new_count = 0`; the registry contains exactly one company.

The manifest hashes independently matched the bytes on disk:

| Run | Artifact | SHA-256 |
| --- | --- | --- |
| MI-05B | `accepted_companies.csv` | `d4ba84998f427857738dac39ba27d0e06f15ffa9ea2afe5422feba17d519294a` |
| MI-05B | `review_candidates.csv` | `7719ea507d2b85e3571cc0db9c922a859b451fcca3aac92790714433af545a70` |
| MI-05B | `run_summary.json` | `666573230724079143317164b9c10100237972acd468101279133613f9f083f6` |
| MI-06 | `accepted_companies.csv` | `d515e20d3d29136c0a1ab717649e06a46541bff0a8de788003e0ff537e3b03a1` |
| MI-06 | `review_candidates.csv` | `6f24042c1ee5a709eef475589fef7c396d0a1eb00febc9a1f6b709d8e513b82f` |
| MI-06 | `run_summary.json` | `0d5ce90524baea44914209e2bbc911d9bd626617c56d06bac738b6019326a6bf` |

The repeat Website Verification run was `SUCCESS` on
`website-evidence-v3` / `website-verification-v3`. SQLite
`PRAGMA integrity_check` returned `ok`, `PRAGMA foreign_key_check` returned no
rows, and the final outcome counts were KNOWN 1, NEW 0, REJECTED 2, REVIEW 6.

## Boundary

The exact operator procedure, authorization contract, limitations, and pilot
prerequisites are canonical in
[`../workflows/MANUAL_SEARCH_IMPORT.md`](../workflows/MANUAL_SEARCH_IMPORT.md).
No external request, production access, schema migration, protected-registry
change, commit, or push was part of MI-06 closure.
