# Current task

## Status

FINAL-02 Final Release Validation completed on 2026-12-24 with **NO-GO**. The
OP-01 schema-v11 pilot registry and publication passed all requested read-only
checks, but the designated operational registry is schema v8 and contains one
stale `RUNNING` Maps run with an expired lease.

The exact evidence, artifact hashes, and minimum corrective actions are in
[`FINAL-02_RELEASE_VALIDATION.md`](FINAL-02_RELEASE_VALIDATION.md). The scope
freeze in [`FINAL-01_SCOPE_FREEZE.md`](FINAL-01_SCOPE_FREEZE.md) remains in
force. Deferred backlog items are not reopened.

## Confirmed blockers

1. Schema v8 remains compatible with the Maps layer, but the frozen manual
   Search and Website Verification path requires schema v11. No migration was
   executed.
2. Discovery run `batch04_deep_20261103_001` remains `RUNNING` despite an
   expired writer lease. It requires an approved lifecycle resolution; direct
   database editing is prohibited.

There is no active implementation or operation. Corrective maintenance,
backup, migration, renewed validation, and FINAL-03 each require explicit
approval. Do not launch a browser, make external requests, scrape, mutate a
registry, publish replacements, commit, or push without that approval.
