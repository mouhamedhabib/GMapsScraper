# Google Search module

## Purpose and current status

There are two distinct Google Search systems:

1. **Company discovery** in `utils/google_search_discovery.py`, which finds
   likely official company sites and can feed legacy CSV or shared-registry
   paths.
2. **Job discovery** in `job_search/discovery.py`, documented separately in
   [`JOB_SEARCH.md`](JOB_SEARCH.md).

GS-01 completed an offline technical audit on 2026-12-21. Company discovery is
implemented but is **NO-GO for independent production acceptance**. Its P0
blockers are false-success completion after incomplete discovery, an inherited
writer lease with no Search heartbeat, and process-local rather than durable
acceptance budgets. See the canonical
[`GS-01 audit`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) for evidence and phased
remediation. GS-02 defines the remediation architecture and stable task
sequence. GS02-IMP-00 freezes the audited P0 defects as offline expected-failure
contracts without remediating them. Do not infer Maps capabilities for Search.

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
- Registry modes accept explicit database/run/export inputs. GS-01 verified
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

- Search reaches the schema-v8 shared resolver and cross-source identity logic,
  but does not meet the durable query, budget, lease, outcome, publication, or
  release contract required for production.
- Search inherits Maps-specific finalization; this is not source-specific
  verified Search publication and must not be used to claim Maps parity.
- Contact enrichment remains a separate CSV workflow rather than authoritative
  registry-linked evidence.
- Filtering quality and current live Google behavior remain unmeasured.
- GS02-IMP-00 is complete. No Search remediation, schema migration, live
  request, production operation, or hybrid work is approved. GS02-IMP-01 is the
  exact next proposed task and awaits operator approval.

## Relevant tests and documentation

- `tests/test_google_search_discovery.py`
- `tests/test_search_authoritative_integration.py`
- `tests/test_gs02_imp00_compatibility.py` (Maps compatibility locks and Search
  P0 expected-failure contracts)
- `tests/test_search_email_fallback.py` (downstream fallback, not discovery
  equivalence)
- [`../audits/GS-01_GOOGLE_SEARCH_AUDIT.md`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md)
  (current findings, evidence, and recommendation)
- [`../planning/GS-02_REMEDIATION_DESIGN.md`](../planning/GS-02_REMEDIATION_DESIGN.md)
  (unimplemented target architecture and stable task sequence)
- [`../../company_registry/PHASE_3C2.md`](../../company_registry/PHASE_3C2.md)
  (historical evidence)
- [`../planning/CURRENT_TASK.md`](../planning/CURRENT_TASK.md)
