# Architecture

## Component flow

```text
Google Maps ──> Maps collector ──┐
                                ├─> Company Registry ─> qualification ─> verified exports
Company Google Search ──────────┘

Google job Search ─> Job Search SQLite ─> filter/review/daily workflow exports

Legacy discovery CSVs ─> lead builder/enrichment ─> outreach preparation (no sending)
```

Maps and company Search can share normalized company/branch evidence only when
explicit registry modes are used. Job Search owns separate state and semantics.

## Approved discovery direction

[ADR-01](../planning/DECISIONS.md#adr-01--independent-discovery-first-hybrid-later)
defines the target architecture:

- **Phase I / Option B:** Maps and company Search execute independently with
  separate queries and failure isolation, while sharing the persistent Company
  Registry, cross-source deduplication, appropriate enrichment components, and
  source-specific plus combined verified exports. Maps remains protected.
- **Phase II / Option C:** hybrid campaign orchestration is gated on independent
  Google Search production acceptance. It adds a shared campaign acceptance
  budget while preserving cross-source identity and independent failure
  handling.

This is an approved direction, not a claim that every element is implemented or
accepted. The
[GS-02 remediation design](../planning/GS-02_REMEDIATION_DESIGN.md) describes
the remaining Search target; every implementation, migration, canary, and hybrid
task retains a separate approval gate.

## Maps authoritative lifecycle

1. An operator selects explicit queries, unique run ID, global NEW budget, and
   optional per-query NEW budget through the guarded release path.
2. The release wrapper validates paths and prerequisites and creates/verifies a
   pre-run SQLite backup.
3. One fenced writer lease controls the run. Stable query/result/observation
   identities make retries idempotent.
4. Resolution, entity updates, decision persistence, and applicable durable
   budget increments commit in one SQLite transaction.
5. The lifecycle transitions through `RUNNING` and `FINALIZING` to a terminal
   state. Export manifests are published last and verified against SQLite.
6. `SUCCESS` is fully verified. `PARTIAL` is terminal and may represent a
   verified completion with warnings when the target was reached but query
   failures remain. It is never silently treated as `SUCCESS`.
7. Read-only inspection may propose a new continuation plan. The prior terminal
   run is not resumed.

Guarded Maps and Search release parents acquire the same non-blocking lock for
the resolved registry. It spans source-specific preflight and verified backup,
execution, artifact verification, and the successful post-run backup. This
serializes release processes; it does not replace each run's fenced writer
lease.

## Registry responsibilities

The schema separates company roots, branches, normalized identities, discovery
runs, query ledgers, observations, run decisions, reviews, historical source
records, and immutable policy-versioned qualification assessments. SQLite is
authoritative for authoritative decisions and budgets; CSV/JSON artifacts are
rebuildable projections with verification contracts.

## Publication boundaries

- Discovery exports include only committed, non-review
  `NEW/CREATE_COMPANY` decisions.
- Employment and mission qualification are independent and do not rewrite
  identity decisions.
- Required Maps exports use manifest-last publication and SQLite projection
  verification.
- Required Search exports use their independent `search-discovery-v1`
  manifest-last projection and never synthesize Maps qualification artifacts.
- Terminal export recovery publishes to a separate explicit destination and
  preserves the terminal registry status and historical artifacts.
- Unified leads, email coverage, review queues, and query observability are
  separate downstream/reporting artifacts, not implicit release authorization.

## Failure model

Authoritative errors stop acceptance. Active writer leases fence stale owners;
durable state, not process memory, controls budgets and resume. Runtime registry
opening validates rather than migrates. Browser/network failures may produce an
explicit non-success terminal state, never a false success. Passive shadow
failure must not change legacy decisions.

For paths and symbols, use [`CODE_MAP.md`](CODE_MAP.md). For exact behavioral
rules, use [`INVARIANTS.md`](INVARIANTS.md).
