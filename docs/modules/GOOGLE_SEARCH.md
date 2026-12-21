# Google Search module

## Purpose and current status

There are two distinct Google Search systems:

1. **Company discovery** in `utils/google_search_discovery.py`, which finds
   likely official company sites and can feed legacy CSV or shared-registry
   paths.
2. **Job discovery** in `job_search/discovery.py`, documented separately in
   [`JOB_SEARCH.md`](JOB_SEARCH.md).

Company discovery is implemented, but its present technical correctness,
operational safety, and parity with stabilized Maps are **not yet confirmed by
a current end-to-end audit**. GS-01 is the exact next audit, pending approval.
Do not infer Maps capabilities for Search.

## Confirmed implementation surface

Targeted source inspection confirms:

- `utils/google_search_discovery.py` provides query loading, browser creation,
  organic-result extraction, URL/title filtering, atomic legacy CSV writes,
  incremental discovery, and CLI parsing.
- Its CLI exposes legacy defaults plus registry/shadow/authoritative-related
  options.
- `company_registry/search_authoritative.py` defines `search_observation()` and
  `AuthoritativeSearchSession`, reusing part of the Maps authoritative base.
- `company_registry/PHASE_3C2.md` records an older offline authoritative Search
  contract and shared cross-source resolution evidence.
- Focused tests include `tests/test_google_search_discovery.py` and
  `tests/test_search_authoritative_integration.py`.

These facts establish code presence, not a current production-readiness claim.

## Public interfaces and outputs

- Module CLI: `python -m utils.google_search_discovery`.
- Legacy default output: `CSV_FILES/google_search_companies.csv` with company,
  website, source, query, and result-URL evidence.
- Registry modes accept explicit database/run/export inputs. Exact schema,
  lifecycle, recovery, budget, and safety behavior must be re-verified in GS-01
  against current code; older README/Phase 3C.2 examples may be stale.

## Dependencies

Selenium/Chrome, Google result pages, URL/domain normalization, legacy known-
company inputs, optional shared registry integration, and downstream lead
building. Company Search does not itself establish email availability.

## Known limitations and GS-01 unknowns

- Current schema-v8 compatibility and authoritative lifecycle parity are not
  yet audited.
- Durable global/per-query budgets, lease fencing, partial semantics, backup
  verification, and terminal export recovery must not be claimed for Search
  merely because Maps supports them.
- Ranking/article/aggregator filtering exists but coverage and false positive/
  negative behavior need current evaluation.
- Browser verification, timeout, pagination, checkpoint, and atomicity failure
  paths require focused review.
- Tests and docs may reflect earlier schema-v4-era behavior.
- No live Google request or production data access is authorized for GS-01
  unless separately approved; the proposed audit is offline/read-only first.

## Relevant tests and documentation

- `tests/test_google_search_discovery.py`
- `tests/test_search_authoritative_integration.py`
- `tests/test_search_email_fallback.py` (downstream fallback, not discovery
  equivalence)
- [`../../company_registry/PHASE_3C2.md`](../../company_registry/PHASE_3C2.md)
  (historical evidence)
- [`../planning/CURRENT_TASK.md`](../planning/CURRENT_TASK.md)

