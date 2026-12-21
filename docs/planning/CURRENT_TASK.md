# Current task

## Status

There is **no active implementation, audit, migration, or live operation**.
GS-02 Google Search Remediation Architecture Design and GS02-IMP-00 completed
on 2026-12-21. Google Search remains **NO-GO** for independent production
acceptance.

No further implementation task is approved. Do not change source/tests/schema,
launch a browser, make live requests, mutate production, or begin hybrid work
without a new explicit task.

## Current evidence

The [`GS-01 audit`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) is the canonical
defect evidence. The
[`GS-02 design`](GS-02_REMEDIATION_DESIGN.md) is the canonical remediation
architecture, stable task sequence, browser assessment, acceptance criteria,
and rollback plan. Core lifecycle remediation reuses schema v8; proposed
provider/classification and contact evidence require separate explicit v9 and
v10 migrations.

GS02-IMP-00 added the isolated offline baseline in
`tests/test_gs02_imp00_compatibility.py`. Its three Maps browser/release/export
compatibility locks pass. Its blocked-page, missing-heartbeat, and non-durable-
budget Search contracts are deliberate `expectedFailure` reproductions; an
unexpected success fails the suite so each owning remediation task must update
the contract explicitly. Focused Search/Maps/release/export validation ran 106
tests successfully with those three expected failures. No application or schema
code changed.

## Proposed next task

**GS02-IMP-01 — Add the Search-only query parser/default and exact run-
configuration model**, pending explicit operator approval. Later task IDs remain
unapproved and must follow the dependency order in the GS-02 design.

ADR-01 Phase II remains gated until Search passes independent production
acceptance. Google Maps remains protected and unchanged.
