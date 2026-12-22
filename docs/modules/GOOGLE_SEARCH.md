# Google Search module

## Purpose and current status

There are two distinct Google Search systems:

1. **Company discovery** in `utils/google_search_discovery.py`, which finds
   likely official company sites and can feed legacy CSV or shared-registry
   paths.
2. **Job discovery** in `job_search/discovery.py`, documented separately in
   [`JOB_SEARCH.md`](JOB_SEARCH.md).

GS-01 completed an offline technical audit on 2026-12-21. Company discovery is
implemented but is **NO-GO for independent production acceptance**. Its audited
P0 blockers were false-success completion after incomplete discovery, an
inherited writer lease with no Search heartbeat, and process-local rather than
durable acceptance budgets. IMP-02 and IMP-04 resolve the first two contracts;
IMP-05 resolves the durable-budget contract. See the canonical
[`GS-01 audit`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) for evidence and phased
remediation. GS-02 defines the remediation architecture and stable task
sequence. GS02-IMP-00 freezes the audited P0 defects as offline expected-failure
contracts without remediating them. GS02-IMP-01 adds an independent query
parser/default and exact schema-free run-configuration identity. GS02-IMP-02
adds a Search-owned coordinator and resolves the missing-heartbeat defect for
fresh runs. GS02-IMP-03 adds typed query outcomes and durable schema-v8 query,
result, and decision-link telemetry. GS02-IMP-04 adds truthful run-outcome
derivation and non-zero live CLI semantics. GS02-IMP-05 adds transactional
global/per-query budgets and registry-only authoritative deduplication.
GS02-IMP-06 adds exact eligible resume and atomic orphan reconciliation. Do
not infer Maps capabilities for Search. GS02-IMP-07 adds schema-v9 immutable
run metadata/classification storage, append-only authorization events, and an
exact fail-closed provider authorization gate.

## Confirmed implementation surface

Targeted source inspection confirms:

- `utils/google_search_discovery.py` provides query loading, browser creation,
  organic-result extraction, URL/title filtering, atomic legacy CSV writes,
  incremental discovery, and CLI parsing.
- `utils/search_run_config.py` provides the strict company Search query plan,
  raw-file and canonical-list digests, and versioned exact configuration hash.
- `utils/search_query_outcomes.py` defines typed query/discovery/run contracts,
  durable-evidence run derivation, and fail-closed live exceptions.
- `utils/provider_authorization.py` validates the versioned exact Search
  authorization document before authoritative session or browser construction.
- Its CLI exposes legacy defaults plus registry/shadow/authoritative-related
  options, including an explicit interrupted-run resume ID.
- `company_registry/search_authoritative.py` defines `search_observation()` and
  an independent `AuthoritativeSearchSession` coordinator that composes shared
  schema-v8 registry, lifecycle, and writer-lease primitives.
- `company_registry/search_run_metadata.py` transactionally records v9 Search
  metadata and START/RESUME/RECOVER authorization evidence.
- `company_registry/PHASE_3C2.md` records an older offline authoritative Search
  contract and shared cross-source resolution evidence.
- Focused tests include `tests/test_google_search_discovery.py` and
  `tests/test_search_authoritative_integration.py`.

These facts establish code presence, not a current production-readiness claim.

## Public interfaces and outputs

- Module CLI: `python -m utils.google_search_discovery`.
- Company Search now defaults to `search_company_queries.txt`; Maps remains on
  `queries.txt` and job discovery remains on `google_queries.txt`. No operator
  query list is seeded or approved by this change, so supply an explicit file.
- Legacy default output: `CSV_FILES/google_search_companies.csv` with company,
  website, source, query, and result-URL evidence.
- Authoritative registry modes require explicit database, run, export, and
  operator authorization-document inputs. GS-01 verified
  their current gaps; the GS-02 target remains unimplemented. Older
  README/Phase 3C.2 examples may be stale.

## Dependencies

Selenium/Chrome, Google result pages, URL/domain normalization, legacy known-
company inputs, optional shared registry integration, and downstream lead
building. Company Search does not itself establish email availability.

## Verified local browser environment

GS-02 verified without launching a browser:

- installed Chrome and local DEB: `151.0.7922.169-1`;
- Selenium and undetected-chromedriver binaries: `151.0.7922.138`;
- Selenium `4.22.0`; undetected-chromedriver `3.5.5`.

Maps uses its existing undetected-chromedriver factory and one long-lived
driver per worker. Company Search currently uses standard Selenium with
implicit Selenium Manager resolution and one driver per invocation. The GS-02
design preserves Maps and proposes explicit reuse of the existing local
Chrome/driver for isolated Search sessions. Browser availability does not grant
provider authorization. See the design for paths, compatibility limits,
profiles, cleanup, and resource implications.

## Current acceptance boundary

- Search reaches the schema-v8-compatible shared resolver and cross-source
  identity logic. Authorized Search runs require schema v9 for audit evidence.
  Fresh and eligible resumed runs own heartbeat start, health checks, fenced
  transitions, and lease release. Resume requires an `INTERRUPTED` row with an
  inactive lease and exact configuration hash, ordered ledger, budgets, and
  eligible query states. `SUCCESS`, `PARTIAL`, `FAILED`, and direct expired
  `RUNNING` takeover are rejected.
- Search-only orphan reconciliation validates the same exact state in one
  immediate transaction, protects active writers, converts stale `RUNNING`
  queries and the run to `INTERRUPTED`, releases its recovery token, and is
  idempotent when repeated. When supplied, a separate exact RECOVER
  authorization event is appended transactionally. The operation remains
  programmatic until the separately approved release gate exists.
- Missing, expired, mismatched, or overbroad company-discovery authorization
  fails before run or browser construction. The v9 registry stores canonical
  non-secret configuration metadata plus authorization ID/scope/document
  digests and references; it does not authenticate an approver or establish
  external provider policy.
- The IMP-01 configuration is validated before Search session/browser creation
  and its exact hash is persisted on the run. Ordered query rows, attempt states,
  unique result keys/outcomes, and query-decision links are now durable.
- Legitimate empty results are distinct from verification/consent aborts,
  timeout, network interruption, unexpected failure, and process interruption.
  Full query completion becomes `SUCCESS`; verified partial evidence plus a
  recoverable stop becomes `PARTIAL`; recoverable stops without partial evidence
  become `INTERRUPTED`; fatal failures become `FAILED`. Incomplete and failed
  live modes return non-zero. A durably exhausted global target can complete
  successfully when no earlier query failure exists.
- Exact global and optional per-query NEW limits are persisted at run creation.
  Only a newly committed non-review `NEW/CREATE_COMPANY` transaction consumes
  capacity; duplicates, known/updated entities, branches, and review outcomes do
  not. Authoritative Search bypasses legacy CSV/domain deduplication.
- The independent coordinator temporarily preserves the existing Maps-shaped
  finalization artifacts. This is not Search-specific verified publication and
  must not be used to claim Maps parity; IMP-10 owns that replacement.
- Contact enrichment remains a separate CSV workflow rather than authoritative
  registry-linked evidence.
- Filtering quality and current live Google behavior remain unmeasured.
- GS02-IMP-00 through GS02-IMP-07 are complete. No later Search remediation,
  schema migration, live request, production operation, or hybrid work is
  approved. GS02-IMP-08 is the exact next proposed task and awaits operator
  approval.

## Relevant tests and documentation

- `tests/test_google_search_discovery.py`
- `tests/test_search_run_config.py`
- `tests/test_search_query_ledger.py`
- `tests/test_search_run_lifecycle.py`
- `tests/test_search_transactional_budget.py`
- `tests/test_search_resume_recovery.py`
- `tests/test_search_provider_authorization.py`
- `tests/test_search_authoritative_integration.py`
- `tests/test_gs02_imp00_compatibility.py` (Maps compatibility locks and Search
  P0 remediation contracts)
- `tests/test_search_email_fallback.py` (downstream fallback, not discovery
  equivalence)
- [`../audits/GS-01_GOOGLE_SEARCH_AUDIT.md`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md)
  (current findings, evidence, and recommendation)
- [`../planning/GS-02_REMEDIATION_DESIGN.md`](../planning/GS-02_REMEDIATION_DESIGN.md)
  (unimplemented target architecture and stable task sequence)
- [`../../company_registry/PHASE_3C2.md`](../../company_registry/PHASE_3C2.md)
  (historical evidence)
- [`../planning/CURRENT_TASK.md`](../planning/CURRENT_TASK.md)
