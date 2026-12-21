# Current task

## Status

There is **no active implementation or audit**. GS-00 documentation
restructuring is complete. The exact next task is **GS-01 — Google Search
Technical Audit**, pending explicit operator approval.

Do not execute GS-01, implement fixes, launch a browser, or make live requests
until approved.

## GS-01 minimum context after approval

Read, in order:

1. [`../../AGENTS.md`](../../AGENTS.md)
2. [`../INDEX.md`](../INDEX.md)
3. this file
4. [`../modules/GOOGLE_SEARCH.md`](../modules/GOOGLE_SEARCH.md)
5. only the Search source/tests linked from that module page

## Proposed audit outcome

Produce an evidence-backed, documentation-only assessment of company Google
Search discovery covering current entry points and modes, schema-v8 registry
compatibility, deduplication, budgets/lifecycle/failure semantics, atomic
outputs/recovery, browser/network safety, tests, documentation drift, and gaps
relative to Maps. Separate confirmed facts, defects, risks, and unknowns.

GS-01 is audit/planning scope: follow READ → PLAN → APPROVAL before any later
implementation. Default to offline/read-only inspection. Do not modify source,
tests, query files, registries, datasets, exports, credentials, or live systems.

## Approval gate

Required operator decision: approve or revise GS-01 scope. Until then, stop at
the existing documentation baseline.

