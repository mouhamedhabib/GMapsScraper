# Google Maps module

## Purpose and status

Google Maps discovers business/place evidence and feeds the shared company
registry. It is the stabilized production pipeline, not a defect-free system.
The independent local registry is schema v8 and the guarded release path has
offline regression and isolated live-canary evidence. No live run is currently
approved.

The accepted stabilization work includes FIX-01 through FIX-06. The repository
does not retain a trustworthy one-document mapping from each FIX identifier to
an individual change, so this page preserves their verified aggregate outcomes
without inventing that mapping:

- registry-backed deduplication with company/branch separation;
- durable discovery/query evidence and fenced runtime safety;
- SQLite-enforced global and optional per-query NEW acceptance budgets;
- truthful terminal and partial-completion semantics;
- verified SQLite backups and protected-resource checks;
- manifest-backed authoritative exports and separate-destination recovery;
- focused/full offline regression evidence and isolated live-canary history;
- Batch 10 target completion verified with warnings, represented as terminal
  `PARTIAL` rather than relabeled `SUCCESS`.

## Relevant source and interfaces

- `maps.py` — CLI and `run_maps_discovery()`.
- `utils/google_maps_scraper.py` — `GoogleMaps` browser/result collection.
- `utils/threading_controller.py` — worker scheduling and terminal observability.
- `local_release.py` — guarded `run`, `resume`, `inspect`, backup, and export
  recovery orchestration; run/resume hold the registry-derived shared release
  lock without changing Maps command construction.
- `company_registry/production_lock.py` — release-parent serialization shared
  with guarded Search; it complements the per-run writer lease.
- `company_registry/maps_authoritative.py` — authoritative session, lease,
  configuration, lifecycle, and finalization.
- `company_registry/partial_inspection.py` — read-only terminal inspection and
  continuation planning.
- `company_registry/export_recovery.py` and `exports.py` — publication,
  verification, and recovery.

Public operational entry points are `python maps.py` for the general CLI and
`.venv/bin/python local_release.py <command>` for guarded local operation. A
documented command is not authorization to execute it.

## Dependencies

Python, Selenium/Chrome/ChromeDriver, the shared company registry, filesystem
export/backup locations, query specifications, and optional website extraction.
Maps uses one authoritative writer and may use browser/network resources only
after explicit approval.

## Tests

Start with the exact behavior under change. Key suites include:

- `tests/test_maps_authoritative_integration.py`
- `tests/test_local_release.py`
- `tests/test_maps_runtime_controls.py`
- `tests/test_terminal_export_recovery.py`
- `tests/test_partial_run_inspection.py`
- `tests/test_company_registry_query_budget.py`
- `tests/test_company_registry_query_observability.py`
- `tests/test_gs02_imp00_compatibility.py` (browser, release-command, and
  three-artifact publication compatibility locks)
- Maps geography, result collection, website navigation, resource, audit, and
  legacy-safety tests under `tests/`.

All write tests must use temporary isolated resources. Live Maps calls are not
part of offline verification.

The shared release lock is non-blocking and held from run-selection/pre-backup
checks through artifact verification and the successful post-run backup. A
contending guarded Maps or Search release fails before backup or launch. Kernel
ownership ends on normal exit or process death; the retained lock file is not
ownership.

## Operational constraints

Use [`../workflows/RELEASE.md`](../workflows/RELEASE.md) and the current
preflight evidence in [`../phase7/BATCH03_OPERATOR_PREFLIGHT.md`](../phase7/BATCH03_OPERATOR_PREFLIGHT.md).
The preflight is evidence, not standing launch approval. Never reuse Batch 02
queries/budgets implicitly, resume a terminal `PARTIAL`, or treat a non-zero
completion-with-warnings exit as an unverified fatal failure.

## Known limitations

- Google ranking, consent/verification pages, browser stability, source result
  availability, and website behavior remain external uncertainties.
- Fast mode omits website/contact-page enrichment; Deep mode adds time and
  network/browser risk and requires explicit opt-in.
- Qualification does not prove an opening, mission, deliverability, consent, or
  contact ownership.
- Historical telemetry may lack counters that were not durably recorded.
- Batch 03 still needs operator-approved queries, run ID, global budget,
  per-query limit, and launch approval.

## Related documentation

- [`../core/DATA_CONTRACTS.md`](../core/DATA_CONTRACTS.md)
- [`../core/INVARIANTS.md`](../core/INVARIANTS.md)
- [`../archive/INDEX.md`](../archive/INDEX.md) for detailed phase evidence
- [`../../LOCAL_USAGE.md`](../../LOCAL_USAGE.md) for detailed command examples
