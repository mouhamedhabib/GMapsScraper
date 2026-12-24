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

`search_release.py` is the guarded company Search path for an existing schema-v9
non-protected registry. It requires exact START/RESUME provider authorization,
safe isolated paths, explicit compatible browser components, exact positive
`--max-pages-per-query` and `--max-runtime-seconds` controls, a verified
pre-run backup, verified `SUCCESS` publication, and a verified post-run backup. Its
presence does not approve a live operation or production mutation. OP-01 is
complete, but production readiness is not declared. FINAL-02 is limited to the
separately approved, bounded validation in the
[`FINAL-01 checklist`](../planning/FINAL-01_SCOPE_FREEZE.md#final-02-bounded-validation-checklist).
FINAL-03 requires its own approval after successful FINAL-02 evidence.

Guarded Maps and Search run/resume operations use the same non-blocking lock for
the resolved registry from pre-backup validation through execution, artifact
verification, and successful post-run backup. Lock contention fails closed.
Process death releases kernel ownership; a leftover lock file is evidence, not
proof of an active owner. Direct concurrent activation remains unsupported.

## Rollback and reporting

Rollback/recovery follows the run-specific approved procedure and verified
backups; do not improvise destructive file replacement. Report exact state,
artifacts, hashes/verification outcomes, warnings, and remaining risks without
copying sensitive records into documentation.
