# Technical decisions

This file records durable decisions, not implementation narration. Historical
evidence remains in the archive.

## ADR-01 — Independent Discovery First, Hybrid Later

- **Status:** Accepted
- **Scope:** Target discovery architecture; this decision does not approve
  implementation, GS-01 execution, live operations, or hybrid development.

### Phase I — Option B: independent discovery

- Run Google Maps and company Google Search independently with separate query
  files and isolated source failures.
- Preserve the stabilized Maps pipeline.
- Use the persistent Company Registry for cross-source company identity and
  deduplication.
- Reuse enrichment components only where their contracts are appropriate to
  both sources.
- Produce source-specific verified exports and a combined verified export.

### Phase II — Option C: hybrid orchestration

Hybrid campaign orchestration may begin only after Google Search passes its
independent production acceptance criteria. It will add a shared campaign
acceptance budget and combined verified exports while retaining cross-source
company identity resolution and independent source failure handling.

Phase II requires a separately approved design and implementation task.

## Existing decisions

| ID | Decision | Status |
| --- | --- | --- |
| D-001 | Model company and branch identity separately; a branch is not automatically a new-company lead. | Accepted |
| D-002 | Use exact deterministic evidence; shared domain alone cannot merge companies. | Accepted |
| D-003 | Preserve historical provenance and `LEGACY_UNKNOWN`/unknown first-seen semantics. | Accepted |
| D-004 | Runtime registry open validates only; initialization and migration are explicit operations. | Accepted |
| D-005 | SQLite is authoritative for authoritative decisions and NEW budgets; filesystem exports are verified projections. | Accepted |
| D-006 | Enforce global and optional per-query NEW budgets transactionally with the qualifying decision. | Accepted for Maps |
| D-007 | Fence authoritative Maps with one durable writer lease and exact configuration checks. | Accepted for Maps |
| D-008 | Publish required exports manifest-last and verify them against SQLite before declaring success. | Accepted for Maps |
| D-009 | Keep truthful terminal states. Target-achieved `PARTIAL` can be completion with warnings but remains `PARTIAL` with non-zero compatibility exit. | Accepted for Maps |
| D-010 | Resume only eligible `INTERRUPTED` runs with exact configuration; inspect `PARTIAL` read-only and use a separately approved continuation run. | Accepted for Maps |
| D-011 | Verify SQLite backups, not merely their presence. Recovery publishes to a separate destination and preserves source state. | Accepted for Maps |
| D-012 | Keep qualification independent from identity and keep employment/mission assessment independent and policy-versioned. | Accepted |
| D-013 | Treat Google Maps as stabilized but not defect-free; protect its pipeline while auditing Search. | Current strategy |
| D-014 | Do not claim Maps reliability capabilities for Google Search without supporting evidence. | Current strategy |
| D-015 | Use tracked `AGENTS.md` + `docs/` as canonical documentation; retain ignored legacy context only as noncanonical history. | Accepted in GS-00 |
| D-016 | Use progressive disclosure and one canonical location per current fact; preserve phase reports in place and index them. | Accepted in GS-00 |
| D-017 | Treat provider Search titles as non-authoritative identity evidence. Website acceptance requires provenance-aware candidate identity corroborated by independent first-party identity and domain brand; ambiguity reviews and established conflicts reject. | Accepted in MI-03 |
| D-018 | Freeze the existing implementation for release. Before FINAL-03, reopen implementation only for a confirmed data-integrity, incorrect-acceptance, duplicate-persistence, or core-operational blocker; defer all quality and acceptance-rate improvements. | Accepted in FINAL-01 |

When a decision changes, append or supersede it explicitly; do not silently
rewrite historical evidence.
