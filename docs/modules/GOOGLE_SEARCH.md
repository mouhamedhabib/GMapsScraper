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
GS02-IMP-08 adds explicit Search-only Chrome/ChromeDriver configuration,
major-version/readiness checks, isolated profiles, bounded replacement, and
typed browser interruptions without changing Maps.
GS02-IMP-09 adds `official-site-v1`, bounded immutable classification evidence,
and explicit ACCEPT/REVIEW/REJECT routing before registry resolution.
GS02-IMP-10 replaces Maps-shaped finalization with Search-owned manifest-last
publication and adds fenced `FINALIZING` plus read-only terminal export recovery.
GS02-IMP-11 adds the guarded Search release wrapper, verified pre/post backups,
explicit browser readiness, and registry-level serialization shared with Maps.
GS02-IMP-12 adds schema-v10 independently authorized contact-enrichment runs,
append-only company/discovery/enrichment-linked contact observations, and
fail-closed optional adapters for direct-site and Google fallback enrichment.
GS02-IMP-13 adds explicit manifest-last contact export, versioned combined
export selection, the end-to-end independent offline acceptance scenario, and
current operator documentation.

MI-03 repairs the shared Website Verification identity handoff used by both
automated Search and manual saved-HTML import. Raw Search titles are now typed,
provenance-bearing non-authoritative evidence. V3 verification accepts only
when bounded title or exact operator identity, first-party page identity, and
domain brand corroborate; ambiguity routes to review and established conflicts
still reject. The unchanged resolver receives the matched first-party identity.
See the exact [MI-03 decision matrix](../planning/MI-03_IDENTITY_HANDOFF_DESIGN.md).

MI-05B exposes that existing operator-identity contract only through the
manual saved-HTML import CLI. Both `inspect` and `run` accept an explicit JSON
mapping file; its normalized digest is identical across inspection, persisted
manual configuration, exact website-verification authorization, and execution.
Invalid, conflicting, unknown-key, or changed mappings fail closed. Omission
and an empty object retain the existing title-evidence behavior. The guarded
automated Search CLI is unchanged.

MI-06 independently verified the initial and repeat manual-import publications
against their shared isolated registry. The repeat resolved the same candidate
as `KNOWN/MATCH_ONLY` to the original company ID, committed no NEW decision,
consumed no NEW capacity, and preserved a one-company registry. The
manual-import infrastructure milestone is complete; exact usage and gates are
in the [manual-import workflow](../workflows/MANUAL_SEARCH_IMPORT.md), with
final evidence in the [MI-06 closure](../planning/MI-06_FINAL_CLOSURE.md).

OP-01 then completed a bounded operational pilot for `entreprise informatique
Monastir Tunisie`: 9 results produced 1 automatic acceptance (Iminfo), 8 review
candidates, and 0 rejects without operator identities. Schema-v11 integrity,
zero foreign-key violations, all 3 artifact hashes, one company, and one valid
Monastir branch were verified; questionable Tunis branch evidence was not
persisted. OP-02 recorded improvement opportunities without implementation.
The implementation is now frozen under
[`FINAL-01`](../planning/FINAL-01_SCOPE_FREEZE.md).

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
- `utils/search_browser.py` owns explicit local binary resolution, version
  compatibility, isolated/profile-locked sessions, replacement, and cleanup.
- Its CLI exposes legacy defaults plus registry/shadow/authoritative-related
  options, including an explicit interrupted-run resume ID.
- `company_registry/search_authoritative.py` defines `search_observation()` and
  an independent `AuthoritativeSearchSession` coordinator that composes shared
  schema-v8 registry, lifecycle, and writer-lease primitives.
- `company_registry/search_run_metadata.py` transactionally records v9 Search
  metadata and START/RESUME/RECOVER authorization evidence.
- `company_registry/search_exports.py` derives, publishes, and verifies the
  immutable `search-discovery-v1` dataset from committed registry evidence.
- `company_registry/search_export_recovery.py` provides fenced `FINALIZING`
  recovery and non-overwriting terminal export recovery.
- `search_release.py` validates exact configuration/authorization, schema v9,
  safe paths, browser readiness, backups, terminal status, and Search publication.
- `company_registry/production_lock.py` provides the non-blocking shared release
  lock used by both guarded source wrappers.
- `company_registry/contact_evidence.py` provides schema-v10 enrichment-run
  lifecycle, immutable cohort identity, append-only contact evidence, and the
  explicit-identity adapters used by both enrichment methods.
- `utils/contact_authorization.py` validates exact operation/provider/run/configuration/
  cohort authorization before a contact-enrichment run is created.
- `company_registry/contact_exports.py` publishes immutable contact evidence
  only from explicit successful enrichment-run IDs; `unified_export.py`
  preserves discovery-only v1 and emits combined v2 only for explicit contact
  selections.
- `company_registry/PHASE_3C2.md` records an older offline authoritative Search
  contract and shared cross-source resolution evidence.
- Focused tests include `tests/test_google_search_discovery.py` and
  `tests/test_search_authoritative_integration.py`.

These facts establish code presence, not a current production-readiness claim.

## Public interfaces and outputs

- Module CLI: `python -m utils.google_search_discovery`.
- Guarded release CLI: `python search_release.py run|resume`; this interface
  does not itself authorize a live operation.
- Both CLIs expose `--max-pages-per-query` and `--max-runtime-seconds`. The
  values are persisted in the canonical run configuration, matched exactly by
  provider authorization, and enforced with a monotonic invocation deadline.
  Omitting the page flag preserves the prior effective ceiling; runtime
  defaults to 300 seconds.
- Company Search now defaults to `search_company_queries.txt`; Maps remains on
  `queries.txt` and job discovery remains on `google_queries.txt`. No operator
  query list is seeded or approved by this change, so supply an explicit file.
- Legacy default output: `CSV_FILES/google_search_companies.csv` with company,
  website, source, query, and result-URL evidence.
- Authoritative registry modes require explicit database, run, export, and
  operator authorization-document inputs. Verified authoritative output is
  `search-discovery-v1/<run-id>/` containing accepted companies, review
  candidates, a run summary, and a manifest committed last. Older README/Phase
  3C.2 examples may be stale.

## Dependencies

Selenium/Chrome, Google result pages, URL/domain normalization, legacy known-
company inputs, optional shared registry integration, and downstream lead
building. Company Search does not itself establish email availability.

## Verified local browser environment

GS-02 verified without launching a browser:

- installed Chrome and local DEB: `151.0.7922.169-1`;
- Selenium and undetected-chromedriver binaries: `151.0.7922.138`;
- Selenium `4.22.0`; undetected-chromedriver `3.5.5`.

Maps uses its unchanged undetected-chromedriver factory and one long-lived
driver per worker. Company Search uses standard Selenium with explicit
preflighted Chrome and ChromeDriver paths, matching major versions, and one
isolated temporary profile per run. An optional persistent profile is
Search-only, windowed, permission-protected, and single-process locked. A
browser may be replaced at most once; creation/readiness/cleanup failures are
typed and cannot become empty success. Browser availability does not grant
provider authorization. A live driver handshake remains unperformed.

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
- Search completion projects only committed non-review Search
  `NEW/CREATE_COMPANY` decisions into accepted companies. Durable review
  outcomes retain classifier and routing reasons. The summary and manifest bind
  query states, budgets, authorization/provenance identifiers, classifier and
  provider versions, row counts, hashes, accepted IDs, ledger digest, status,
  and registry schema. No Maps employment/mission artifacts are synthesized.
- `SUCCESS` or `PARTIAL` is written only after the Search dataset verifies.
  Interrupted publication remains `FINALIZING`; a fenced recovery can rebuild
  and verify it before deriving the durable terminal outcome. Recovery from an
  already terminal `SUCCESS`/`PARTIAL` run requires an explicit new destination,
  never overwrites differing content, and leaves database status unchanged.
- Guarded Search release requires an existing schema-v9-or-newer non-protected registry,
  exact START/RESUME authorization, safe isolated exports, compatible explicit
  Chrome/driver readiness, explicit authorized page/runtime ceilings, and a
  verified pre-run backup. The shared registry
  lock remains held through subprocess completion, verified `SUCCESS`
  publication, and the verified post-run backup. Contention fails before backup
  or browser/database mutation; process death releases kernel ownership.
- Contact enrichment remains independently authorized and cannot change its
  source discovery run. On schema v10, direct-site and Google fallback adapters
  can append immutable company-linked evidence; legacy CSV execution remains
  unchanged when no adapter is supplied. Contact and combined exports require
  explicit successful enrichment-run IDs, reject source mismatch, and never
  select an unscoped latest value. Omission preserves the unified v1 contract.
- General official-site precision and current live Google behavior remain
  unmeasured beyond the bounded OP-01 pilot. Website Verification V3 requires
  provenance-aware
  candidate identity plus independent first-party and domain corroboration;
  domain-only, self-validating page identity, lookalike domains, and ambiguous
  identities cannot reach `ACCEPT`.
- Historical Website Verification V2 runs and observations remain readable and
  immutable. New runs require V3 evidence/classifier versions, the
  `provenance-aware-identity-v1` configuration, and provider policy v2; exact
  incompatible authorization is rejected before fetching.
- GS02-IMP-00 through GS02-IMP-13 and MI-01 through MI-06 are complete. The
  latest recorded full offline suite is the previously completed 1,093-test
  pass; FINAL-01 did not rerun it. OP-01 is complete, OP-02 is documentation-
  only, and FINAL-02 read-only production-registry readiness validation remains
  pending separate approval. Production readiness is not yet declared.

## Relevant tests and documentation

- `tests/test_google_search_discovery.py`
- `tests/test_search_run_config.py`
- `tests/test_search_query_ledger.py`
- `tests/test_search_run_lifecycle.py`
- `tests/test_search_transactional_budget.py`
- `tests/test_search_resume_recovery.py`
- `tests/test_search_provider_authorization.py`
- `tests/test_search_browser.py`
- `tests/test_official_site_classifier.py`
- `tests/test_search_exports.py`
- `tests/test_search_release.py`
- `tests/test_production_lock.py`
- `tests/test_search_authoritative_integration.py`
- `tests/test_gs02_imp00_compatibility.py` (Maps compatibility locks and Search
  P0 remediation contracts)
- `tests/test_search_email_fallback.py` (downstream fallback, not discovery
  equivalence)
- `tests/test_enrich_search_emails.py`
- `tests/test_contact_evidence.py`
- `tests/test_contact_exports.py`
- `tests/test_search_independent_acceptance.py`
- [`../audits/GS-01_GOOGLE_SEARCH_AUDIT.md`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md)
  (current findings, evidence, and recommendation)
- [`../planning/GS-02_REMEDIATION_DESIGN.md`](../planning/GS-02_REMEDIATION_DESIGN.md)
  (target architecture and stable task sequence)
- [`../planning/MI-03_IDENTITY_HANDOFF_DESIGN.md`](../planning/MI-03_IDENTITY_HANDOFF_DESIGN.md)
  (provenance-aware identity policy and exact decision matrix)
- [`../../company_registry/PHASE_3C2.md`](../../company_registry/PHASE_3C2.md)
  (historical evidence)
- [`../planning/CURRENT_TASK.md`](../planning/CURRENT_TASK.md)
