# Roadmap

| Order | Task | Status | Exit condition |
| --- | --- | --- | --- |
| 1 | GS-00 documentation restructuring | Complete | Canonical tracked docs, archive index, and validation report |
| 2 | ADR-01 Phase I / Option B direction | Accepted; application unchanged | Independent Maps/Search target architecture recorded; Maps remains protected |
| 3 | GS-01 Google Search technical audit | Complete; NO-GO | Evidence-backed audit published; no application changes |
| 4 | GS-02 Search remediation architecture design | Complete; remediation unapproved | Stable task sequence, provider gate, browser assessment, acceptance and rollback contracts documented |
| 5 | GS02-IMP-00 compatibility/defect test baseline | Complete | Maps contracts frozen and GS-01 P0 defects reproduced offline |
| 6 | GS02-IMP-01 Search query/configuration contract | Complete | Separate Search default/parser and exact configuration model pass focused offline tests |
| 7 | GS02-IMP-02 Search-owned coordinator | Complete | Search no longer inherits Maps session behavior; exact configuration, v8 lease/lifecycle composition, heartbeat, and cleanup pass offline tests |
| 8 | GS02-IMP-03 query ledger and result telemetry | Complete | v8 query attempts, unique result telemetry, query-linked decisions, and typed outcomes pass offline tests |
| 9 | GS02-IMP-04 truthful run outcomes and exit semantics | Complete | Durable query/result/decision evidence selects terminal state; incomplete and failed live runs exit non-zero |
| 10 | GS02-IMP-05 transactional budgets and registry deduplication | Complete | Global/per-query limits commit atomically with accepted registry decisions; authoritative Search bypasses legacy dedup |
| 11 | GS02-IMP-06 eligible resume and orphan reconciliation | Complete | Exact configuration, ledger, lease, and durable budget state gate recovery; stale running work reconciles atomically |
| 12 | GS02-IMP-07 schema-v9 audit evidence and provider gate | Complete | Exact authorization rejects before run/browser; immutable metadata and append-only authorization evidence pass offline tests |
| 13 | GS02-IMP-08 explicit Search browser readiness/lifecycle | Complete | Explicit compatible local paths, isolated profiles, bounded replacement, typed interruption, and cleanup pass offline tests |
| 14 | GS02-IMP-09 official-site classifier and review routing | Complete | Versioned deterministic decisions, immutable bounded evidence, and ACCEPT-only registry resolution pass offline tests |
| 15 | GS02-IMP-10 Search publication and recovery | Complete | Search-owned manifest-last projection, truthful finalization, and non-overwriting recovery pass offline tests |
| 16 | GS02-IMP-11 guarded release, backup, and shared release lock | Complete | Maps/Search wrappers serialize by registry; Search preflight, verified backups, and publication checks pass offline regressions |
| 17 | GS02-IMP-12 schema-v10 contact evidence and adapters | Complete | Authorized enrichment runs and immutable registry-linked contact observations pass offline regressions without changing discovery or Maps contracts |
| 18 | GS02-IMP-13 explicit contact/combined exports and WV-03 final offline acceptance | Complete offline; OFFLINE GO | Explicit enrichment-run selection and the full 1,070-test Search/Website Verification regression pass with Maps and schema-v8-v10 compatibility preserved |
| 19 | MI-03 provenance-aware identity handoff | Complete offline; full suite pass | V3 typed identity provenance and conservative corroboration replace raw-title authority without schema or resolver changes |
| 20 | MI-01 through MI-06 manual saved-HTML import | COMPLETE; repeat-run verified | Exact operator mapping is bound through inspection, authorization, and execution; the isolated repeat resolves the original company as KNOWN with zero additional NEW or budget use |
| 21 | OP-01 bounded operational pilot | Complete | Query produced 9 results: 1 accepted, 8 review, 0 rejected; schema-v11 integrity, foreign keys, all 3 artifact hashes, and conservative branch persistence verified |
| 22 | OP-02 investigation | Complete; no implementation | Improvement opportunities recorded without changing the release candidate |
| 23 | FINAL-01 scope freeze and release documentation | Complete | Existing implementation frozen; release record and bounded FINAL-02 checklist published |
| 24 | FINAL-02 bounded release validation | Complete; NO-GO | OP-01 evidence passed, but the operational registry is schema v8 and has one stale `RUNNING` run |
| 25 | FINAL-03 operational release | Blocked; not approved | Schema-v11 readiness and stale-run resolution are validated, then explicit release approval is granted |

Google Maps remains the stabilized production baseline. Search release scope is
frozen after OP-01 and OP-02; no hybrid or feature-expansion phase is part of
the current release sequence.
See [ADR-01](DECISIONS.md#adr-01--independent-discovery-first-hybrid-later) for
the canonical architecture decision. Roadmap rows summarize gates and do not
duplicate or expand that decision. See the
[GS-01 audit](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) for the current Search
evidence and the
[FINAL-02 validation](FINAL-02_RELEASE_VALIDATION.md) for the current release
decision.

Roadmap presence never grants execution authority. Update status only when the
task's evidence and approval gates are satisfied.
