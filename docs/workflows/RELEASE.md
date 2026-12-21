# Release and operational safety

This document defines gates; it does not authorize a release.

## Protected resources

- Canonical production and shadow company registries.
- `data/local_registry/`, its registry, backups, exports, cache, and logs.
- Job-search operational SQLite state and generated reports.
- Historical CSV/XLSX/JSON datasets, manifests, and phase evidence.
- Query files, credentials, browser profiles, and external services.

## Required Maps gates

1. Explicit task approval with exact query file, unique run ID, global NEW
   budget, optional/required per-query budget, mode, and destination.
2. Read-only validation of schema, integrity, foreign keys, query specs, run-ID
   uniqueness, and absence of conflicting writer/finalizer state.
3. Browser/driver/environment readiness appropriate to the approved mode.
4. Verified pre-run SQLite backup created by the guarded launch path.
5. One fenced writer, exact configuration, and protected output paths.
6. Truthful terminal status and SQLite verification of required manifests/CSVs.
7. Verified post-run backup for successful guarded releases.

Use `local_release.py` for the guarded Maps path and consult
[`../modules/GOOGLE_MAPS.md`](../modules/GOOGLE_MAPS.md). The detailed command
examples in `LOCAL_USAGE.md` and phase preflights do not grant approval.

## Terminal handling

- Inspect `SUCCESS` or `PARTIAL` read-only.
- Resume only a genuinely resumable state with the exact stored configuration.
- Never resume terminal `PARTIAL`; a continuation is a new approved run.
- A target-achieved, export-verified `PARTIAL` can be completion with warnings,
  while preserving non-zero compatibility exit and terminal status.
- Recover terminal exports only to an explicit separate destination after
  validation; do not overwrite historical artifacts.

## Google Search boundary

No company Search release path is approved by this document. GS-01 found Search
NO-GO, and GS-02 only designs a future guarded path. Do not transfer Maps
release assumptions or browser availability to Search. A future canary requires
all documented offline gates plus a separate, exact provider authorization and
operator approval.

## Rollback and reporting

Rollback/recovery follows the run-specific approved procedure and verified
backups; do not improvise destructive file replacement. Report exact state,
artifacts, hashes/verification outcomes, warnings, and remaining risks without
copying sensitive records into documentation.
