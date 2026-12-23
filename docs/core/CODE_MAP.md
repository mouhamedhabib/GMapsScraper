# Code map

Use this map to narrow inspection. Symbol names are preferred over fragile line
numbers.

| Area | Primary paths | Important interfaces |
| --- | --- | --- |
| Maps CLI | `maps.py` | `run_maps_discovery()`, `GMapsScraper`, `main()` |
| Maps browser collection | `utils/google_maps_scraper.py` | `GoogleMaps`, `MapsReadiness`, `MapsQueryState` |
| Maps worker coordination | `utils/threading_controller.py` | `FastSearchAlgo` |
| Controlled Maps release | `local_release.py` | `execute_release()`, `create_verified_backup()`, `verify_sqlite_backup()`, `build_maps_command()` |
| Controlled Search release | `search_release.py` | `execute_search_release()`, `build_search_command()` |
| Shared release serialization | `company_registry/production_lock.py` | `production_release_lock()`, `production_release_lock_path()` |
| Maps authoritative session | `company_registry/maps_authoritative.py` | `AuthoritativeMapsSession`, `recover_finalizing_run()`, `verify_finalized_run()` |
| Terminal inspection | `company_registry/partial_inspection.py` | `inspect_terminal_run()` and CLI entry point |
| Terminal export recovery | `company_registry/export_recovery.py` | `recover_terminal_run_exports()` |
| Company Search | `utils/google_search_discovery.py`, `utils/official_site_classifier.py`, `utils/search_browser.py`, `utils/search_run_config.py`, `utils/search_query_outcomes.py`, `utils/provider_authorization.py` | versioned official-site classification, explicit browser preflight/lifecycle, exact query/configuration identity, typed outcomes, `validate_provider_authorization_document()`, `discover_companies()`, `run_search_discovery()`, `main()` |
| Search registry coordinator/recovery | `company_registry/search_authoritative.py`, `search_run_recovery.py`, `search_run_metadata.py` | `AuthoritativeSearchSession`, exact interrupted-run resume, transactional authorization evidence, durable query/result and budget snapshots, `reconcile_orphaned_search_run()` |
| Search publication/recovery | `company_registry/search_exports.py`, `search_export_recovery.py` | `publish_search_run()`, `verify_search_run_publication()`, `recover_finalizing_search_run()`, `recover_terminal_search_exports()` |
| Contact evidence/export | `company_registry/contact_evidence.py`, `contact_exports.py`, `utils/contact_authorization.py` | authorized enrichment lifecycle, append-only observations, explicit manifest-last export |
| Registry schema/storage | `company_registry/schema.py`, `storage.py` | `SCHEMA_VERSION`, `open_registry()`, `open_registry_readonly()`, explicit `initialize_registry()`/`migrate_registry()` |
| Registry resolution | `company_registry/models.py`, `normalization.py`, `resolver.py`, `repository.py`, `service.py` | `IdentityObservation`, `Resolution`, `RegistryService` |
| Lifecycle/leases | `company_registry/run_lifecycle.py`, `run_lease.py` | guarded transitions and writer fencing |
| Maps qualification | `company_registry/qualification.py` | `QualificationPolicy`, `assess_maps_company()`, `assess_run()` |
| Required exports | `company_registry/exports.py` | `export_new_companies()`, `export_qualified_leads()`, `verify_run_exports()` |
| Review/reporting | `company_registry/email_reporting.py`, `query_observability.py`, `unified_export.py` | read-only report/export builders and explicit discovery/contact combined export CLI |
| Job discovery | `job_search/discovery.py`, `storage.py`, `schema.py` | `discover_jobs()`, `main()` |
| Daily job workflow | `job_search/daily_workflow.py` | `run_workflow()`, `build_report()`, `main()` |
| Lead preparation | `utils/build_leads.py`, `company_enrichment.py`, `finalize_enrichment.py` | CLI entry points; CSV boundary |
| Outreach preparation | `utils/build_outreach.py`, `utils/build_outreach_queue.py` | file preparation only |

## Focused test navigation

- Maps lifecycle/release: `tests/test_maps_authoritative_integration.py`,
  `test_local_release.py`, `test_maps_runtime_controls.py`,
  `test_terminal_export_recovery.py`, `test_partial_run_inspection.py`.
- Maps data/safety: `test_maps_result_collection.py`,
  `test_maps_website_navigation_safety.py`, `test_maps_geography_validation.py`,
  `test_company_registry_query_budget.py`, and
  `test_company_registry_query_observability.py`.
- Company Search: `test_search_run_config.py`, `test_search_query_ledger.py`,
  `test_search_run_lifecycle.py`, `test_search_transactional_budget.py`,
  `test_search_resume_recovery.py`, `test_search_provider_authorization.py`,
  `test_search_browser.py`, `test_official_site_classifier.py`,
  `test_search_exports.py`, `test_search_release.py`,
  `test_google_search_discovery.py`, and
  `test_search_authoritative_integration.py`;
  `test_contact_evidence.py`, `test_contact_exports.py`, and
  `test_search_independent_acceptance.py` cover the enrichment/export and
  independent offline acceptance layers.
- Shared release locking: `tests/test_production_lock.py` plus
  `tests/test_local_release.py` and `tests/test_search_release.py`.
- Registry: files beginning `tests/test_company_registry_` plus source-specific
  integration tests.
- Job Search: `tests/test_job_search.py` and focused `job_search` feature tests.
