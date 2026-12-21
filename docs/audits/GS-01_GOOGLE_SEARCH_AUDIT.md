# GS-01 — Google Search Technical Audit

- **Date:** 2026-12-21
- **Scope:** Offline, audit-only review of company Google Search discovery
- **Decision:** **NO-GO** for independent production acceptance

## Executive summary

Company Google Search has useful foundations: deterministic query loading,
atomic legacy CSV replacement, bounded filtering, shared registry identity
resolution, cross-source deduplication, and focused offline tests. It is not
production-ready under ADR-01 Phase I.

Three confirmed P0 defects prevent acceptance. A blocked page or ordinary
per-query failure can still produce a `SUCCESS` authoritative run; the Search
session holds a 120-second writer lease but never starts its heartbeat; and the
Search acceptance limit is process-local rather than transactionally enforced
by the registry. Search also inherits Maps-specific finalization, lacks a
source-specific verified publication contract, and keeps contact enrichment
outside authoritative company/provenance records.

Google Maps was not changed or exercised. No browser, network, registry,
dataset, export, credential, migration, or production operation was used.

## Scope and method

The audit followed the progressive-disclosure path in `AGENTS.md`, then traced
only the company Search entry points and their direct dependencies:

- discovery and result parsing: `utils/google_search_discovery.py` and
  `utils/google_search_client.py`;
- identity and authoritative lifecycle:
  `company_registry/search_authoritative.py`, the reused Maps session,
  registry service, qualification, exports, and unified export;
- downstream contacts: `utils/enrich_search_emails.py` and
  `utils/search_email_fallback.py`;
- focused tests and the historical Phase 3C.2 record.

Evidence labels used below:

- **Confirmed defect:** deterministic from current code or an offline test.
- **Confirmed gap:** required production capability is absent or disconnected.
- **Hypothesis/unknown:** needs approved live or representative-data evidence.

## Current flow

`utils.google_search_discovery` loads company queries, drives Google result
pages, extracts candidate official sites, filters and deduplicates domains, and
then either writes the legacy CSV or resolves observations through
`AuthoritativeSearchSession`. The authoritative session reuses
`AuthoritativeMapsSession`; registry decisions therefore use shared company and
branch identity. Separate CSV enrichment utilities can later visit websites or
perform bounded Google email fallback. Search completion does produce a
run-scoped verified generic discovery artifact, and a generic manifest-last
unified exporter can combine completed registry runs. Neither supplies an
explicit Search publication/acceptance contract.

## Confirmed strengths

- `load_queries`, `normalize_discovery`, and `merge_discoveries` provide
  deterministic normalization and repeatable legacy output.
- `atomic_write_discoveries` and the enrichment writers replace CSVs atomically.
- `search_observation` uses `GOOGLE_SEARCH` provenance, and
  `AuthoritativeSearchSession.resolve` reaches the shared schema-v8 registry
  resolver. Existing offline tests confirm exact cross-source company reuse and
  conservative shared-domain handling.
- Result filtering rejects known aggregators, social sites, Google-owned result
  URLs, non-HTTP schemes, and obvious content paths.
- Direct email enrichment checkpoints every attempt, distinguishes terminal
  network failures from a clean not-found result, and caps lifetime retries.
- `company_registry/exports.py::export_new_companies` provides a verified
  generic discovery projection, and
  `company_registry/unified_export.py::export_unified_leads` produces immutable,
  manifest-last combined datasets from explicitly selected `SUCCESS` runs.

These are implementation facts, not evidence that a Search run is safe to mark
successful.

## Findings

### P0 — blocks independent production acceptance

#### GS01-01 — Incomplete discovery can be finalized as `SUCCESS`

- **Classification:** Confirmed defect
- **Evidence:** In `utils/google_search_discovery.py::discover_companies`, a
  detected block/verification page sets `should_stop_all` and returns the rows
  accumulated so far. Ordinary per-query exceptions are logged and swallowed.
  Neither path records a failed/partial query. In
  `utils/google_search_discovery.py::run_search_discovery`, every normal return
  calls `AuthoritativeSearchSession.complete()`.
- **Impact:** A blocked, aborted, or partly failed campaign can receive a
  verified export and terminal `SUCCESS`, making absence of results
  indistinguishable from complete discovery.
- **Required phase:** R1. Add durable query terminal states and fail-closed run
  outcome derivation. A source interruption must be `INTERRUPTED`/`FAILED` or a
  truthfully defined non-success state, never implicit success.

#### GS01-02 — Search never maintains its inherited writer lease

- **Classification:** Confirmed defect
- **Evidence:** `company_registry/search_authoritative.py::AuthoritativeSearchSession`
  inherits the schema-v8 session and its 120-second lease.
  `company_registry/maps_authoritative.py::start_heartbeat` is not invoked by
  `utils/google_search_discovery.py` or the Search session. Registry writes and
  terminal transitions are lease-fenced. `run_search_discovery` suppresses a
  secondary exception from `session.fail()`.
- **Impact:** A run lasting beyond the initial lease can lose write/finalization
  authority. The attempted failure transition can then fail too, leaving an
  expired `RUNNING` row rather than a truthful terminal state.
- **Required phase:** R1. Give Search an explicit lifecycle wrapper that starts,
  verifies, and stops heartbeat ownership and has tested expired-lease recovery.

#### GS01-03 — Acceptance budgets are not durable or transactional

- **Classification:** Confirmed defect
- **Evidence:** `utils/google_search_discovery.py::discover_companies` uses
  `RunAcceptanceBudget`, an in-memory counter. The CLI limit is not passed as
  `new_company_limit` to
  `company_registry/search_authoritative.py::AuthoritativeSearchSession`, and
  Search supplies no `query_index`. The run row therefore has no durable global
  limit and no per-query limit for
  `company_registry/service.py::RegistryService.resolve_with_metadata` to
  enforce with the decision transaction.
- **Impact:** Crash/restart or separately launched continuation work can exceed
  the intended acceptance budget. The database cannot prove the budget used to
  produce the run.
- **Required phase:** R1. Persist the exact global budget, optional per-query
  budgets, and configuration hash; enforce NEW acceptance in the registry
  transaction.

### P1 — required before production acceptance

#### GS01-04 — Search inherits Maps-specific finalization and publications

- **Classification:** Confirmed defect/gap
- **Evidence:** Search inherits
  `company_registry/maps_authoritative.py::AuthoritativeMapsSession.complete`.
  That method calls `company_registry.qualification::assess_run`, whose query
  explicitly selects only `GOOGLE_MAPS` observations, and then publishes the
  discovery, employment, and mission artifacts. Search consequently finalizes
  Maps-shaped empty qualification exports rather than a Search-specific
  publication contract. The generic unified exporter exists but is a separate
  manually selected operation.
- **Impact:** Export verification can succeed while certifying irrelevant empty
  qualified artifacts. ADR-01's source-specific verified export is not met,
  and combined export is not tied to Search acceptance.
- **Required phase:** R2. Define Search source-specific artifacts and manifest,
  then explicitly compose the existing unified exporter after successful
  independent source runs. Do not change Maps finalization.

#### GS01-05 — Query execution has no durable ledger or exact run configuration

- **Classification:** Confirmed gap
- **Evidence:** Search never calls inherited `configure_queries`, query
  start/finish methods, or per-query telemetry, and never passes `query_index`
  to resolution. Its session configuration is consequently not the query list
  actually executed. The same default `queries.txt` is used by Maps and company
  Search despite ADR-01 requiring separate query files.
- **Impact:** Completeness, retries, query-level failure isolation, exact
  reproducibility, and source input separation cannot be proven.
- **Required phase:** R1. Add a Search-owned query-file default and durable
  normalized query ledger with exact configuration checks and terminal states.

#### GS01-06 — No Search production release/recovery path is defined

- **Classification:** Confirmed gap with a safe current default
- **Evidence:** Search CLI authoritative modes do not expose the guarded
  production-registry authorization used by the Maps release path.
  `company_registry/maps_authoritative.py::validate_authoritative_paths`
  therefore rejects the canonical production registry. Search also has no
  dedicated verified-backup, preflight, terminal recovery, or release wrapper.
- **Impact:** Accidental production mutation is currently denied, which is
  desirable, but there is no auditable route to independent production
  acceptance or recovery.
- **Required phase:** R2. Design a Search-only release wrapper and acceptance
  checklist after R1 passes. Reuse safe registry/export primitives without
  modifying the Maps release command.

#### GS01-07 — Provider authorization is implicit, not an auditable contract

- **Classification:** Confirmed governance gap
- **Evidence:** `utils/google_search_discovery.py::create_chrome_driver` and
  `search_query` hard-code browser-based Google Search. The run record and
  export do not persist provider, execution mode, operator authorization, or
  approved network scope. Website enrichment and Google email fallback are
  separate commands with separate network behavior.
- **Impact:** Code proves the provider used but cannot prove which live network
  activities were approved for a campaign. Discovery and enrichment authority
  can be conflated operationally.
- **Required phase:** R2. Persist provider/mode in exact run configuration and
  require explicit, separate launch authorization for discovery and each
  enrichment stage. This is not a request to add another provider.

#### GS01-08 — Candidate-site verification is heuristic only

- **Classification:** Confirmed limitation; prevalence unknown
- **Evidence:** `utils/google_search_client.py::extract_organic_results` locates
  organic blocks via current CSS patterns.
  `utils/google_search_discovery.py::is_suitable_company_result` uses
  denylisted domains, title fragments, and path patterns rather than positive
  official-site evidence. Opaque `/goto` URLs are not browser-resolved in
  company discovery; failed local resolution leaves a Google URL that the
  company filter rejects.
- **Impact:** Unlisted directories/content pages can be accepted and valid
  official sites can be dropped. The real error rate is not established.
- **Required phase:** R3. Build a frozen, reviewed extraction/label corpus and
  acceptance thresholds before any approved live canary.

#### GS01-09 — Legacy mode suppresses fatal discovery failures

- **Classification:** Confirmed defect
- **Evidence:** `utils/google_search_discovery.py::discover_companies` prints
  and returns on browser creation failure outside authoritative mode, and
  catches ordinary query failures. `main` then writes/prints the returned result
  without a failing process outcome.
- **Impact:** Automation can interpret a failed legacy run as successful and
  publish a partial or unchanged CSV.
- **Required phase:** R1. Use typed outcomes and non-zero exits; retain atomic
  checkpoint recovery without treating a checkpoint as completion.

#### GS01-10 — Legacy deduplication can conflate companies sharing a domain

- **Classification:** Confirmed design defect in non-authoritative paths
- **Evidence:** `merge_discoveries` keys rows by normalized domain.
  `utils/known_companies.py::KnownCompanies` uses the strongest available
  identity, which for Search rows is normally domain. The authoritative registry
  is more conservative and can retain shared-domain evidence for review.
- **Impact:** Distinct companies or branches sharing a corporate domain can be
  silently removed before authoritative identity resolution.
- **Required phase:** R2. Make registry decisions the only accepted production
  deduplication authority. Keep CSV deduplication explicitly legacy/noncanonical.

#### GS01-11 — Contact enrichment is outside authoritative provenance

- **Classification:** Confirmed integration gap
- **Evidence:** `utils/enrich_search_emails.py::enrich_search_emails` and
  `utils/search_email_fallback.py::search_email_fallback` read and checkpoint
  CSV identities. They do not write registry observations/assessments linked to
  company, source run, provider, query, or immutable export manifest. Search
  finalization does not invoke them.
- **Impact:** Contact evidence, attempts, and failure status cannot be traced
  through the authoritative run or combined verified export. Domain/name CSV
  identity can drift from the shared registry.
- **Required phase:** R2. Define a source-neutral, registry-linked enrichment
  evidence contract and verified projection. Keep enrichment independently
  launchable and failure-isolated.

### P2 — correctness and maintenance

#### GS01-12 — Operator documentation and CLI text still describe schema v4

- **Classification:** Confirmed documentation defect
- **Evidence:** The authoritative CLI help and README examples describe a
  disposable schema-v4 registry, while `open_registry` requires the current
  schema-v8 contract. The historical Phase 3C.2 report is correctly historical
  but cannot establish current readiness.
- **Impact:** Operators can prepare an incompatible database. Validation fails
  before browser creation, so this is misleading rather than destructive.
- **Required phase:** R1 documentation alongside lifecycle remediation.

## Root causes

1. **Subclass reuse without a Search lifecycle contract.** Search subclasses a
   Maps session but does not adopt its required heartbeat/query protocol and
   inherits Maps-only qualification/finalization.
2. **Control flow represents rows, not completion truth.** Discovery returns a
   list for success, blocking, abort, and many query failures, so the caller
   cannot derive a truthful terminal state.
3. **Two authority models remain active.** Process-local CSV/domain state and
   registry-backed identity/budgets coexist, while enrichment remains attached
   to the former.
4. **The historical schema-v4 integration was not promoted to the current
   production contract.** Tests verify useful isolated behaviors but not the
   current durable query, lease, budget, publication, and release requirements.

## Offline test evidence

Command:

```text
.venv/bin/python -m unittest \
  tests.test_google_search_discovery \
  tests.test_search_authoritative_integration \
  tests.test_enrich_search_emails \
  tests.test_search_email_fallback \
  tests.test_incremental_discovery \
  tests.test_company_registry_shadow \
  tests.test_build_leads_identity
```

Result: **106 tests passed in 4.102 seconds**.

The suite confirms parsing/filtering examples, mocked browser behavior, atomic
CSV paths, isolated registry resolution, cross-source identity, in-memory
limits, and enrichment checkpoints. It does not invalidate the findings above:
there are no Search tests that require heartbeat survival, durable query
terminal states, registry-enforced Search budgets, blocked-page non-success,
Search-specific export semantics, or a protected release/recovery flow.

## Prioritized remediation sequence

No remediation is approved by this audit.

1. **R1 — truthful independent execution (P0 + adjacent failure semantics):**
   define Search run/query states; separate query file/configuration; start and
   fence heartbeat; persist and transactionally enforce budgets; make block,
   abort, browser loss, and query exceptions non-success; update schema-v8 text.
2. **R2 — independent production contract:** create Search-specific verified
   exports and release/recovery gates; record provider/mode authorization;
   integrate source-neutral registry-linked enrichment; retain the existing
   combined exporter as an explicit post-success composition step.
3. **R3 — quality acceptance:** freeze a representative query/result corpus,
   measure official-site precision/recall and contact outcomes, then run a
   separately approved isolated canary with explicit thresholds.
4. **R4 — acceptance decision:** run the full independent Search acceptance
   matrix. Only a passing decision may unlock ADR-01 Phase II hybrid design.

R1/R2 should use Search-owned orchestration or source-neutral primitives. They
must not alter the stabilized Maps command or its acceptance contract merely to
make Search fit.

## Remaining unknowns

- Current live Google markup, consent/block frequency, pagination behavior, and
  selector stability were not tested.
- Official-site precision/recall and `/goto` false-negative frequency are
  unmeasured on a representative corpus.
- Registry outcomes against protected production data, including real
  cross-source collisions, were not inspected.
- Website reachability, email yield, deliverability, and fallback quality are
  unmeasured.
- External provider terms and the operator's campaign-specific authorization
  records are outside this repository and were not assessed.
- No current Search load, crash/restart, lease-expiry, or protected recovery
  evidence exists.

## Decision and boundary

**NO-GO:** Google Search does not meet independent production acceptance under
ADR-01 Phase I. Do not start live Search, production mutation, remediation, or
hybrid development from this report. The next work must be separately approved;
Google Maps remains protected and unchanged.
