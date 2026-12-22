# Current task

## Status

There is **no active implementation, audit, migration, or live operation**.
GS-02 Google Search Remediation Architecture Design and GS02-IMP-00 completed
on 2026-12-21; GS02-IMP-01 through GS02-IMP-07 completed on 2026-12-22. Google
Search remains **NO-GO** for independent production acceptance.

No further implementation task is approved. Do not change source/tests/schema,
launch a browser, make live requests, mutate production, or begin hybrid work
without a new explicit task.

## Current evidence

The [`GS-01 audit`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) is the canonical
defect evidence. The
[`GS-02 design`](GS-02_REMEDIATION_DESIGN.md) is the canonical remediation
architecture, stable task sequence, browser assessment, acceptance criteria,
and rollback plan. Core lifecycle remediation reuses schema v8; proposed
provider/classification evidence uses explicit schema v9; contact evidence
requires a later explicit v10 migration.

GS02-IMP-00 added the isolated offline baseline in
`tests/test_gs02_imp00_compatibility.py`. Its three Maps browser/release/export
compatibility locks pass. Its blocked-page, missing-heartbeat, and non-durable-
budget Search contracts are deliberate `expectedFailure` reproductions; an
unexpected success fails the suite so each owning remediation task must update
the contract explicitly. Focused Search/Maps/release/export validation ran 106
tests successfully with those three expected failures. No application or schema
code changed.

GS02-IMP-01 added `utils/search_run_config.py` and focused tests in
`tests/test_search_run_config.py`. Company Search now has a strict independent
`search_company_queries.txt` default, normalized ordered query plan, exact raw-
file/query-list digests, and versioned configuration hash covering current run
inputs. The model is validated before session/browser construction and exposed
in the run result. It is intentionally not persisted and does not wire the v8
query ledger; those are dependent coordinator/ledger tasks. Focused validation
ran 186 tests successfully with the same three IMP-00 expected failures. No
schema, dependency, browser, production, or Maps application change occurred.

GS02-IMP-02 replaced Search's inheritance from `AuthoritativeMapsSession` with
an independent coordinator over schema-v8 storage, resolution, lifecycle, and
writer-lease primitives. The runtime now supplies and persists the exact IMP-01
configuration hash, starts the Search heartbeat before discovery, checks health
around queries and resolution, fences transitions, and releases its lease on
success and failure paths. The missing-heartbeat IMP-00 reproduction is now a
passing contract; the false-success and non-durable-budget reproductions remain
expected failures owned by later tasks. Focused Search and Maps compatibility
validation ran 125 tests successfully with those two expected failures. No
schema, dependency, browser, production, or Maps application change occurred.

GS02-IMP-03 creates the exact ordered Search query ledger atomically with a
fresh run and reuses schema-v8 attempt, unique-result, result-outcome, and
query-decision-link primitives. Authoritative discovery now returns typed query
results for successful, empty, blocked, consent-aborted, timed-out, network-
interrupted, failed, and interrupted attempts. Known incomplete discovery is
durable and raises before publication, so the blocked false-success IMP-00
contract now passes. Focused Search, registry-observability, and Maps
compatibility validation ran 141 tests successfully with only the non-durable-
budget contract remaining an expected failure. No schema, dependency, browser,
production, or Maps application change occurred.

GS02-IMP-04 derives terminal Search status from the schema-v8 ordered query
ledger plus persisted result and decision evidence. Complete plans become
`SUCCESS`; recoverable incomplete plans with verified partial artifacts become
terminal `PARTIAL`; recoverable stops without partial evidence become
`INTERRUPTED`; fatal failures become `FAILED`. Incomplete and failed live paths
now return non-zero, while legitimate empty results remain successful. A
process-local target is explicitly insufficient for `SUCCESS` until IMP-05.
Focused Search, lifecycle, registry-observability, and Maps compatibility
validation ran 149 tests successfully with only the non-durable-budget contract
remaining an expected failure. No schema, dependency, browser, production, or
Maps application change occurred.

GS02-IMP-05 persists the exact global and optional per-query NEW limits on each
fresh Search run and delegates acceptance to the existing schema-v8 immediate
registry transaction. Entity/decision creation and per-query accounting now
commit or roll back together; only a newly committed non-review
`NEW/CREATE_COMPANY` consumes capacity. Process-local budget objects and legacy
CSV/domain deduplication are not acceptance authorities. Durable target
exhaustion can truthfully complete a run without executing remaining queries.
Focused Search, registry-budget/observability, and Maps compatibility validation
ran 163 tests successfully with no expected failures. No schema, dependency,
browser, production, or Maps application change occurred.

GS02-IMP-06 adds explicit Search resume only for an exact `INTERRUPTED` run.
The schema-v8 resume transaction now validates the configuration hash, ordered
query ledger, global/per-query limits, eligible query states, inactive lease,
and durable checkpoint before reacquiring ownership. Successful query states
are skipped, interrupted work is retried, and durable budgets and registry
identity remain authoritative across restart. Search-only orphan reconciliation
atomically fences an expired `RUNNING` row, marks stale `RUNNING` queries
`INTERRUPTED`, transitions the run, and releases its recovery token; repeated
exact reconciliation is idempotent. Focused Search/Registry/Maps validation ran
82 tests successfully. The full offline suite passed 988 tests. No schema,
dependency, browser, production, or Maps application change occurred.

GS02-IMP-07 adds the explicit schema-v9 migration for immutable Search run
metadata, append-only START/RESUME/RECOVER authorization events, and bounded
result-classification evidence. Authoritative company Search now requires an
exact, unexpired operator authorization JSON before registry/session or browser
construction; provider, operation, run, query/configuration digests, mode,
budgets, page scope, classifier, URL family, and manual-verification scope are
matched fail closed. Fresh and resumed audit evidence is recorded in the same
transaction as run creation or lease acquisition; recovery can append its own
event. Runtime opening remains compatible with schema v8 so Maps does not
require a production migration, while authorized Search requires v9 evidence.
Focused Search/Registry validation passed 92 tests; focused Maps/release
compatibility validation passed 92 tests; the full offline suite passed 993
tests. No production migration, browser, network, dependency, publication,
commit, or push occurred.

## Proposed next task

**GS02-IMP-08 — Add Search browser configuration, explicit local driver
resolution, lifecycle wrapper, and readiness preflight**, pending explicit operator
approval. Later task IDs remain unapproved and must follow the dependency order
in the GS-02 design.

ADR-01 Phase II remains gated until Search passes independent production
acceptance. Google Maps remains protected and unchanged.
