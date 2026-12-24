# Current task

## Status

MI-06 Final Closure completed on 2026-12-24. The repository verifier rebuilt
and verified both isolated manual-import datasets from the shared schema-v11
registry; all six artifact hashes matched. The repeat run and Website
Verification both finished `SUCCESS`, resolved the accepted candidate as
`KNOWN/MATCH_ONLY` to the original company ID
`28057311-4c8b-5402-958f-9e8854432f25`, created zero companies, and consumed
zero NEW capacity. Final repeat outcomes were KNOWN 1, NEW 0, REJECTED 2, and
REVIEW 6; accepted CSV rows were 0 and review CSV rows were 6. SQLite integrity
was `ok`, foreign-key violations were zero, and the registry contained one
company. The previously completed full regression remains 1,093 passing tests
and was not unnecessarily repeated.

The MI-01 through MI-06 manual-import infrastructure milestone is
**COMPLETE**. See the canonical [closure evidence](MI-06_FINAL_CLOSURE.md) and
[operator workflow](../workflows/MANUAL_SEARCH_IMPORT.md). No external request,
production access, schema migration, protected-registry change, commit, or push
occurred during closure. Production remains **NO-GO** pending separate
operational validation and approval; no follow-on operation is authorized.

MI-05B Operator Identity CLI Integration completed offline on 2026-12-24 with
**FOCUSED OFFLINE PASS**. The manual saved-HTML import `inspect` and `run`
commands now accept `--operator-identities-json`, a flat JSON object mapping
exact eligible result keys to operator-confirmed company names. The importer
reuses the V3 coordinator's typed `OPERATOR_PROVIDED`/`AUTHORITATIVE` contract,
normalizes the mapping once, and binds its exact digest into inspection,
manual-run configuration, website-verification configuration, authorization,
and execution. Empty or omitted mappings preserve prior behavior. Unknown
result keys, invalid names, duplicate/conflicting JSON entries, and changed
mappings after authorization fail closed. The guarded automated Search CLI was
not modified.

The focused command passed 101 tests in 11.445 seconds:

```bash
.venv/bin/python -m unittest tests.test_manual_search_import \
  tests.test_google_search_discovery tests.test_official_site_classifier \
  tests.test_website_verification_coordinator \
  tests.test_search_authoritative_integration tests.test_search_exports \
tests.test_company_registry_schema
```

Coverage includes valid and empty mappings, unknown keys, invalid names,
conflicting identities and JSON entries, post-authorization tampering,
inspect/run digest consistency, V3 acceptance, and manifest-last CSV
publication. `git diff --check` also passed. No genuine operator identity was
invented. No real canary, live
request, browser, schema migration, protected registry or production change,
historical artifact modification, commit, or push occurred. The next isolated
real-HTML canary still requires operator-confirmed identity values and a genuine
exact website-verification authorization; production Search remains **NO-GO**.

MI-03 Provenance-Aware Identity Handoff Remediation completed offline on
2026-12-24 with **FULL OFFLINE PASS**. The confirmed MI-02 defect was present:
the shared Website Verification coordinator reconstructed the raw Google Search
title as `name`, supplied it as the classifier's authoritative expected name,
and passed it to the shared resolver after acceptance.

The exact policy and decision matrix were frozen before implementation in
[`MI-03_IDENTITY_HANDOFF_DESIGN.md`](MI-03_IDENTITY_HANDOFF_DESIGN.md). The
shared boundary now uses a typed candidate identity carrying value, source,
provenance, and authority. Search titles remain `EVIDENCE_ONLY`; optional
operator identities are `AUTHORITATIVE`, are selected by exact durable result
key, and their normalized mapping digest is part of the authorized verification
configuration. Unknown keys fail closed.

`website-evidence-v3`, `website-verification-v3`,
`provenance-aware-identity-v1`, and provider policy v2 require deterministic
corroboration across first-party identity, a bounded branded Search-title or
explicit operator identity, and the candidate domain brand. Domain match alone
cannot accept, and first-party identity cannot validate itself. Multiple
incompatible structured organizations, missing evidence, and inconsistent but
non-conclusive signals route to `REVIEW`. An explicit operator conflict or an
established Search-title/domain brand conflicting with structured first-party
identity remains `REJECT`. Geography rules are unchanged. Accepted observations
send the matched first-party identity—not the Search title—to the unchanged
shared resolver.

Typed candidate identities, their durable classification provenance, applied
rule/reason codes, and decisions are covered by the existing immutable evidence
hash and append-only observation mechanism. No schema migration was necessary.
Historical V2 observations, completed runs, and manifests remain unchanged and
readable; new exact authorizations reject V2 evidence, classifier, or policy
versions.

The final full offline command passed **1,088 tests in 365.924 seconds**,
including identity, coordinator, manual import, automated Search, resolver,
deduplication, budget, publication, schema, and Maps regressions:

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

No live request, browser launch, protected registry access, production
migration/mutation, historical observation change, canary artifact change,
dependency change, commit, or push occurred. MI-03 is ready for a separately
approved, new isolated real-HTML canary to measure this conservative policy,
but that canary was not started. Production Search acceptance remains
**NO-GO**.

MI-01 Manual Search Import completed offline on 2026-12-24 with **FOCUSED
OFFLINE PASS**. No equivalent supported saved-HTML path existed: the organic
extractor was reusable, but the only authoritative company-Search entry points
required a live browser and automated provider authorization. The new
`manual_search_import.py` entry point accepts one locally saved Google Search
HTML file plus its original query, records the exact input digest and bounded
extraction diagnostics, and identifies the run provider as
`LOCAL_SAVED_GOOGLE_SEARCH_HTML`. It creates no Google Search provider
authorization event.

`inspect` emits the deterministic Website Verification V2 cohort and exact
authorization digests. `run` reuses official-site classification, schema-v11
Website Verification V2, the shared resolver and transactional budgets,
registry deduplication, and Search's manifest-last publication. Local website
HTML can satisfy verification fully offline. Missing local evidence remains
`REVIEW`; external website retrieval is disabled unless explicitly requested,
and the existing exact website-verification authorization is validated before
any fetch. Only verification `ACCEPT` outcomes reach identity resolution.
Repeated imports therefore create no duplicate company.

The single consolidated focused command passed 94 tests in 9.494 seconds:

```bash
.venv/bin/python -m unittest tests.test_manual_search_import \
  tests.test_google_search_discovery tests.test_official_site_classifier \
  tests.test_website_verification_coordinator \
  tests.test_search_authoritative_integration tests.test_search_exports \
  tests.test_company_registry_schema
```

The CLI is intentionally inspect-first because Website Verification V2 binds
authorization to the exact candidate cohort. First run `inspect`, prepare a
genuine authorization document from its exact digests, then run the import:

```bash
.venv/bin/python manual_search_import.py inspect \
  --html /ABS/google-results.html --query 'software companies in Tunis' \
  --run-id MANUAL_RUN_ID --verification-run-id WV_RUN_ID \
  --maximum-results 20 --maximum-candidates 20 \
  > /ABS/manual-import-scope.json

.venv/bin/python manual_search_import.py run \
  --html /ABS/google-results.html --query 'software companies in Tunis' \
  --run-id MANUAL_RUN_ID --verification-run-id WV_RUN_ID \
  --registry-path /ABS/disposable-schema-v11.db \
  --export-directory /ABS/manual-search-exports \
  --website-verification-authorization /ABS/website-verification.json \
  --website-html 'https://company.example=/ABS/company-homepage.html' \
  --maximum-results 20 --maximum-candidates 20 --maximum-new-companies 20
```

No live request, browser launch, production registry operation or migration,
dependency change, Maps behavior change, commit, or push occurred. Remaining
limitations are deliberate: one saved result page and one original query are
accepted per run; JavaScript is not executed; opaque Google redirects are not
resolved over the network during extraction; local website HTML is selected by
normalized domain; and a fresh run ID is required for every repeated import.
External website retrieval is opt-in via
`--allow-external-website-requests` and still requires the exact existing
Website Verification V2 authorization. Production Search acceptance remains
NO-GO pending the separately approved live canary. Stop after MI-01.

WV-FIX-07 Real-World Geographic Evidence Extraction completed offline on
2026-12-24 with **FOCUSED OFFLINE PASS**. The exact defects were that website
verification extracted geography only from JSON-LD organization addresses and
literal `<address>` elements, did not represent headquarters separately, and
treated any retained foreign address as complete mismatch evidence. This hid
ordinary footer/contact addresses, including Whitecape's Akouda/Sousse address,
and could retain Edeal's French headquarters while dropping its Tunisian office.

Bounded `website-evidence-v2` now inspects leaf-like footer/contact text blocks,
retains deterministic source paths, reuses shared country/city normalization
including `Tunisie` to `Tunisia`, and labels explicit headquarters separately
from explicit branches. `website-verification-v2` accepts Edeal only with the
extracted Tunisian branch, accepts Whitecape's local footer address, keeps Ideal
Conception HTTP 406 and TNI Informatique DNS failure at `REVIEW`, and keeps a
true unlabeled foreign-only address at `REJECT`. An explicitly foreign
headquarters alone is incomplete branch coverage and routes to `REVIEW` rather
than false mismatch. Country-only evidence still cannot prove a requested city.
Version increments preserve fail-closed exact authorization; schema and stored
provenance shapes remain compatible.

The final consolidated focused command passed 20 tests in 1.899 seconds:

```bash
.venv/bin/python -m unittest tests.test_website_verification \
  tests.test_website_verification_persistence \
  tests.test_website_verification_coordinator
```

No live request, browser launch, production registry operation, migration,
dependency change, Maps change, commit, or push occurred. Remaining limitations
are deliberate: extraction is limited to supported JSON-LD plus bounded visible
address-like blocks and does not geocode, execute JavaScript, or infer a city
from country-only evidence. Production acceptance remains pending the separately
approved live canary; no follow-on task is active.

WV-FIX-06 Operational Authorization Lifecycle completed offline on 2026-12-24.
The confirmed blocker was real: fresh schema-v11 release preflight required the
website-verification authorization document before discovery, but the exact
candidate cohort digest did not exist until discovery finished. No supported
staged operator interface existed.

Fresh schema-v11 Search releases now support an explicit guarded sequence that
reuses the existing `INTERRUPTED`/exact-RESUME lifecycle. `discover` executes
authorized discovery, leaves every completed query durable, freezes a non-empty
eligible cohort by transitioning the run to `INTERRUPTED`, releases the writer
lease, and performs no website fetch or publication. `inspect` opens the
registry read-only and emits the candidate identities plus exact cohort and
verification-configuration digests. `continue` requires the same Search
configuration, a genuine exact RESUME provider authorization, and an unexpired
exact website-verification authorization before it can fetch any candidate;
completed discovery queries are skipped. An empty eligible cohort completes
and publishes immediately because there is nothing to fetch or promote.

The single consolidated focused command passed 78 tests in 11.217 seconds:

```bash
.venv/bin/python -m unittest tests.test_website_verification \
  tests.test_website_verification_persistence \
  tests.test_website_verification_coordinator tests.test_search_release \
  tests.test_search_resume_recovery tests.test_search_run_lifecycle \
  tests.test_search_exports tests.test_gs02_imp00_compatibility \
  tests.test_company_registry_schema
```

The exact WSL operator sequence is below. Values and both Search authorization
documents must retain identical discovery configuration; authorization files
must be genuinely approved and unexpired. The inspection output supplies the
exact fields for the separate website-verification authorization document.

```bash
cd /home/wsl/GitHub/GMapsScraper

.venv/bin/python search_release.py discover \
  --query-file /ABS/search_company_queries.txt --max-new 20 \
  --max-pages-per-query 10 --max-runtime-seconds 300 \
  --query-delay-seconds 3 --result-timeout-seconds 15 \
  --run-id SEARCH_RUN_ID --provider-authorization /ABS/search-start.json \
  --registry-path /ABS/company_registry-v11.db \
  --backup-directory /ABS/backups --export-directory /ABS/search-exports \
  --chrome-binary /usr/bin/google-chrome \
  --chromedriver /home/wsl/.cache/selenium/chromedriver/linux64/151.0.7922.138/chromedriver

.venv/bin/python search_release.py inspect \
  --registry-path /ABS/company_registry-v11.db --run-id SEARCH_RUN_ID \
  --website-verification-run-id WV_RUN_ID \
  --website-verification-max-candidates 20 \
  --website-verification-target-country Tunisia \
  > /ABS/website-verification-scope.json

.venv/bin/python search_release.py continue \
  --query-file /ABS/search_company_queries.txt --max-new 20 \
  --max-pages-per-query 10 --max-runtime-seconds 300 \
  --query-delay-seconds 3 --result-timeout-seconds 15 \
  --run-id SEARCH_RUN_ID --provider-authorization /ABS/search-resume.json \
  --registry-path /ABS/company_registry-v11.db \
  --backup-directory /ABS/backups --export-directory /ABS/search-exports \
  --chrome-binary /usr/bin/google-chrome \
  --chromedriver /home/wsl/.cache/selenium/chromedriver/linux64/151.0.7922.138/chromedriver \
  --website-verification-run-id WV_RUN_ID \
  --website-verification-authorization /ABS/website-verification.json \
  --website-verification-max-candidates 20 \
  --website-verification-target-country Tunisia
```

No live request, browser launch, production registry operation, migration,
dependency change, commit, or push occurred. Production acceptance remains
pending a separately approved live canary with genuine authorizations.

WV-03 Final Offline Acceptance completed on 2026-12-24 with **OFFLINE GO**.
Independent review confirmed that WV-FIX binds mandatory exact website
verification to the immutable `website-verification-required-v1` execution
policy for fresh schema-v11 authoritative runs, while migrated historical
schema-v9/v10 runs retain their original policy and recovery behavior.

The single full offline regression passed 1,070 tests with zero failures and
zero errors. Unittest reported 380.935 seconds; the external elapsed-time
measurement was 376.63 seconds. Acceptance coverage passed for unchanged Maps
behavior; schema-v8 through schema-v10 compatibility; historical Search
recovery after migration; mandatory verified schema-v11 execution; fail-closed
authorization and bounded verification; company/branch identity;
cross-source deduplication; transactional budgets; manifest-last publication;
and truthful interruption/recovery. `git diff --check` also passed.

No live request, browser launch, production migration or data mutation,
dependency change, commit, or push occurred. **PRODUCTION GO is not granted**:
Google Search remains **NO-GO** for independent production acceptance until a
separately approved live canary succeeds. The exact next operational step is
to obtain explicit canary approval and then execute the guarded Search release
with the approved disposable or verified production-compatible registry,
exact authorization, bounded configuration, verified backups, and isolated
publication destination.

There is **no active implementation, audit, migration, or live operation**.
GS-02 Google Search Remediation Architecture Design and GS02-IMP-00 completed
on 2026-12-21; GS02-IMP-01 through GS02-IMP-08 completed on 2026-12-22;
GS02-IMP-09 through GS02-IMP-13 completed on 2026-12-23. Google
Search remains **NO-GO** for independent production acceptance.

GS03-FIX-01 and GS03-FIX-02 completed offline on 2026-12-23. Company Search
now persists and exactly authorizes an explicit maximum page count per query
and total invocation runtime, and enforces both across page continuation and
browser creation/replacement. The guarded and module CLIs expose
`--max-pages-per-query` and `--max-runtime-seconds`. Focused Search lifecycle,
resume, release, publication, and Maps compatibility validation passed 82
tests. No live request, browser launch, production mutation, migration,
dependency change, commit, or push occurred.

GS04-FIX-01 through GS04-FIX-03 completed offline on 2026-12-23. Company
Search now validates displayed hostnames with IDNA-aware syntax checks, skips
non-result containers without exception-driven probing, deduplicates repeated
raw results, and uses a validated displayed domain as an explicitly unverified
fallback when an opaque Google redirect cannot be resolved. Original URLs,
resolution failures, and fallback provenance remain available to durable
classification; fallback-only evidence cannot reach `ACCEPT`, while existing
`REVIEW` and `REJECT` rules remain in force. The saved external HTML fixture
produced 9 organic results and 8 validated fallback domains; Arabic follower
text was rejected. Focused Search/shared-client/authoritative tests and Maps
compatibility locks passed 111 tests. The raw fixture was not added to the
repository. No live request, browser launch, production mutation, migration,
dependency change, commit, or push occurred.

WV-01 Website Verification focused audit and design completed on 2026-12-23.
Current result classification is intentionally Search-result-only; direct-site
email enrichment, Maps geography evidence, and shared identity resolution each
contain reusable mechanics, but none establishes official-site ownership plus
target-market branch evidence or persists a verification decision linked to the
candidate. The proposed boundary is a separately authorized, versioned,
append-only verification lifecycle between initial classification and registry
resolution. HTTP success alone never promotes a candidate; access, TLS, and
policy failures remain explicit inconclusive evidence without disabling TLS or
bypassing restrictions. Foreign headquarters remain compatible with acceptance
only when official evidence establishes the relevant local branch.

WV-02.1A completed offline on 2026-12-23. `utils/website_verification.py` now
provides pure `website-evidence-v1` extraction and `website-verification-v1`
classification over caller-supplied HTML and retrieval outcomes. Evidence is
bounded and provenance-bearing; `ACCEPT` requires matching identity and target
geography, and a foreign headquarters requires an explicit target-country
branch. HTTP/TLS/transport failures and insufficient evidence route to
`REVIEW`; identity conflict and geographic mismatch route to `REJECT` with
versioned reason codes. The seven approved fixture scenarios plus branch,
TLS, bounds, determinism, and provenance contracts passed 4 focused tests.
No schema, coordinator, release, live request, browser, dependency, database,
Maps, commit, or push operation was involved.

WV-02.1B completed offline on 2026-12-23. Explicit schema v11 adds immutable,
exactly authorized website-verification run/cohort metadata and append-only
observations linked to the original discovery run, query, and result. Evidence
hashes, policy versions, bounded payloads, reason codes, idempotent replay,
conflict rejection, and caller-transaction rollback are enforced. Writable v8,
v9, and v10 compatibility remains available. The focused WV/schema/contact/Maps
set passed 50 tests. No production migration or mutation, browser launch, live
request, dependency change, commit, or push occurred.

That WV-02.1B checkpoint was superseded by WV-02.2, WV-FIX, and the completed
WV-03 acceptance above. No further WV implementation or live acceptance task
is currently approved. Do not launch a browser, make live requests, or mutate
production without a new explicit task.

## Current evidence

The [`GS-01 audit`](../audits/GS-01_GOOGLE_SEARCH_AUDIT.md) is the canonical
defect evidence. The
[`GS-02 design`](GS-02_REMEDIATION_DESIGN.md) is the canonical remediation
architecture, stable task sequence, browser assessment, acceptance criteria,
and rollback plan. Core lifecycle remediation reuses schema v8; proposed
provider/classification evidence uses explicit schema v9; contact evidence
requires a later explicit v10 migration.

GS02-IMP-00 added the isolated offline baseline in
`tests/test_gs02_imp00_compatibility.py`. Its three Maps browser/release/export
compatibility locks pass. Its blocked-page, missing-heartbeat, and non-durable-
budget Search contracts are deliberate `expectedFailure` reproductions; an
unexpected success fails the suite so each owning remediation task must update
the contract explicitly. Focused Search/Maps/release/export validation ran 106
tests successfully with those three expected failures. No application or schema
code changed.

GS02-IMP-01 added `utils/search_run_config.py` and focused tests in
`tests/test_search_run_config.py`. Company Search now has a strict independent
`search_company_queries.txt` default, normalized ordered query plan, exact raw-
file/query-list digests, and versioned configuration hash covering current run
inputs. The model is validated before session/browser construction and exposed
in the run result. It is intentionally not persisted and does not wire the v8
query ledger; those are dependent coordinator/ledger tasks. Focused validation
ran 186 tests successfully with the same three IMP-00 expected failures. No
schema, dependency, browser, production, or Maps application change occurred.

GS02-IMP-02 replaced Search's inheritance from `AuthoritativeMapsSession` with
an independent coordinator over schema-v8 storage, resolution, lifecycle, and
writer-lease primitives. The runtime now supplies and persists the exact IMP-01
configuration hash, starts the Search heartbeat before discovery, checks health
around queries and resolution, fences transitions, and releases its lease on
success and failure paths. The missing-heartbeat IMP-00 reproduction is now a
passing contract; the false-success and non-durable-budget reproductions remain
expected failures owned by later tasks. Focused Search and Maps compatibility
validation ran 125 tests successfully with those two expected failures. No
schema, dependency, browser, production, or Maps application change occurred.

GS02-IMP-03 creates the exact ordered Search query ledger atomically with a
fresh run and reuses schema-v8 attempt, unique-result, result-outcome, and
query-decision-link primitives. Authoritative discovery now returns typed query
results for successful, empty, blocked, consent-aborted, timed-out, network-
interrupted, failed, and interrupted attempts. Known incomplete discovery is
durable and raises before publication, so the blocked false-success IMP-00
contract now passes. Focused Search, registry-observability, and Maps
compatibility validation ran 141 tests successfully with only the non-durable-
budget contract remaining an expected failure. No schema, dependency, browser,
production, or Maps application change occurred.

GS02-IMP-04 derives terminal Search status from the schema-v8 ordered query
ledger plus persisted result and decision evidence. Complete plans become
`SUCCESS`; recoverable incomplete plans with verified partial artifacts become
terminal `PARTIAL`; recoverable stops without partial evidence become
`INTERRUPTED`; fatal failures become `FAILED`. Incomplete and failed live paths
now return non-zero, while legitimate empty results remain successful. A
process-local target is explicitly insufficient for `SUCCESS` until IMP-05.
Focused Search, lifecycle, registry-observability, and Maps compatibility
validation ran 149 tests successfully with only the non-durable-budget contract
remaining an expected failure. No schema, dependency, browser, production, or
Maps application change occurred.

GS02-IMP-05 persists the exact global and optional per-query NEW limits on each
fresh Search run and delegates acceptance to the existing schema-v8 immediate
registry transaction. Entity/decision creation and per-query accounting now
commit or roll back together; only a newly committed non-review
`NEW/CREATE_COMPANY` consumes capacity. Process-local budget objects and legacy
CSV/domain deduplication are not acceptance authorities. Durable target
exhaustion can truthfully complete a run without executing remaining queries.
Focused Search, registry-budget/observability, and Maps compatibility validation
ran 163 tests successfully with no expected failures. No schema, dependency,
browser, production, or Maps application change occurred.

GS02-IMP-06 adds explicit Search resume only for an exact `INTERRUPTED` run.
The schema-v8 resume transaction now validates the configuration hash, ordered
query ledger, global/per-query limits, eligible query states, inactive lease,
and durable checkpoint before reacquiring ownership. Successful query states
are skipped, interrupted work is retried, and durable budgets and registry
identity remain authoritative across restart. Search-only orphan reconciliation
atomically fences an expired `RUNNING` row, marks stale `RUNNING` queries
`INTERRUPTED`, transitions the run, and releases its recovery token; repeated
exact reconciliation is idempotent. Focused Search/Registry/Maps validation ran
82 tests successfully. The full offline suite passed 988 tests. No schema,
dependency, browser, production, or Maps application change occurred.

GS02-IMP-07 adds the explicit schema-v9 migration for immutable Search run
metadata, append-only START/RESUME/RECOVER authorization events, and bounded
result-classification evidence. Authoritative company Search now requires an
exact, unexpired operator authorization JSON before registry/session or browser
construction; provider, operation, run, query/configuration digests, mode,
budgets, page scope, classifier, URL family, and manual-verification scope are
matched fail closed. Fresh and resumed audit evidence is recorded in the same
transaction as run creation or lease acquisition; recovery can append its own
event. Runtime opening remains compatible with schema v8 so Maps does not
require a production migration, while authorized Search requires v9 evidence.
Focused Search/Registry validation passed 92 tests; focused Maps/release
compatibility validation passed 92 tests; the full offline suite passed 993
tests. No production migration, browser, network, dependency, publication,
commit, or push occurred.

GS02-IMP-08 adds `utils/search_browser.py` and replaces implicit Selenium
Manager resolution with explicit preflighted Chrome and ChromeDriver paths,
executable/version checks, and matching-major enforcement. Each Search run owns
an isolated temporary profile by default; an optional persistent windowed
profile must be permission-protected and is locked to one process. The
Search-owned lifecycle guarantees cleanup, permits at most one explicit
replacement, and converts readiness/creation/cleanup failures into typed
non-success; authoritative readiness failure persists `INTERRUPTED` without
claiming query execution. Focused Search/Maps/release validation passed 172
tests; the full offline suite passed 1,000 tests. No browser, network,
production registry, dependency, Maps source, commit, or push was involved.

GS02-IMP-09 adds the pure `official-site-v1` classifier and a frozen corpus for
official, shared-domain, branch, directory/social/job-board/article, opaque
redirect, IDN, malformed, and duplicate-shaped evidence. Fresh authorized runs
persist bounded immutable schema-v9 evidence before resolution: only `ACCEPT`
reaches the registry resolver, while `REVIEW` and `REJECT` remain durable query
telemetry. Exact resume retains the classifier version persisted by the run;
legacy interrupted runs therefore do not silently switch policy. Focused
Search/Maps validation passed 85 tests, and the full offline suite passed 1,005
tests. No browser, network, production registry, migration, dependency, Maps
source, commit, or push was involved.

GS02-IMP-10 replaces Search's temporary Maps-shaped artifacts with the
immutable `search-discovery-v1/<run-id>/` projection: accepted companies,
review candidates, run summary, and a manifest committed last. Publication is
derived from committed Search decisions, classification/routing evidence,
query states, budgets, authorization/provenance identifiers, and exact run
metadata; it emits no Maps qualification artifacts. `SUCCESS`/`PARTIAL` now
requires verified publication. Fenced `FINALIZING` recovery safely rebuilds
and derives the terminal outcome, while read-only terminal recovery publishes
only to an explicit non-conflicting destination and preserves run status. No
schema change was required; all tests used isolated registries. Focused
Search/Maps validation passed 82 tests and the Search-wide suite passed 87
tests; the full offline suite passed 1,015 tests. No production migration,
browser, network, dependency, commit, or push was involved.

GS02-IMP-11 adds `search_release.py` and the shared registry-derived
`production_lock.py`. Guarded Search now fails closed on unsafe/protected paths,
non-v9 registries, configuration or authorization mismatch, browser readiness,
lock contention, backup failure, nonzero execution, non-`SUCCESS` terminal
state, or publication mismatch. The same non-blocking kernel lock now wraps the
existing Maps run/resume parent from run selection and verified pre-backup
through execution, artifact verification, and successful post-backup; Maps
command construction is unchanged. Crash release and stale lock-file semantics,
two-process/cross-source contention, exact backup order, isolated end-to-end
Search publication, and failure paths pass offline fixtures. Focused validation
passed 146 tests and the complete Maps-focused regression set passed 207 tests.
The full offline suite passed 1,031 tests. No schema change, production resource,
browser launch, network request, or dependency change was involved. This
execution ran no commit or push command.

GS02-IMP-12 adds the explicit schema-v10 migration for independently authorized
contact-enrichment runs and append-only registry-linked contact observations.
Each observation binds company, source discovery run, enrichment run, method,
bounded source URL/domain, normalized contact value, ACCEPT/REVIEW/REJECT
decision, reasons, evidence hash, and observation time. Exact authorization
binds operation, provider, configuration, immutable input cohort, run IDs, and
company limit. Optional fail-closed adapters now connect direct-site extraction
and Google email fallback without changing their legacy default behavior or the
source discovery lifecycle. Schema v8 and v9 remain runtime-compatible for Maps
and discovery; only contact evidence requires v10. Focused validation passed 76
tests and the full offline suite passed 1,039 tests. No production migration,
browser, network, dependency, export, commit, or push operation occurred.

GS02-IMP-13 adds manifest-last contact evidence export selected only by explicit
successful enrichment-run IDs. Discovery-only unified export remains v1;
explicit contact combination publishes v2 with selected observation and run
provenance, rejects unselected/non-success/source-mismatched runs, and never
uses an unscoped latest contact. The end-to-end independent offline scenario
passes from exact Search configuration/authorization through classification,
durable limits, Search publication, contact evidence, and combined export. The
Search-wide suite passed 101 tests and the full offline suite passed 1,044
tests. Current operator interfaces and schema wording were updated. No live
request, browser launch, protected-resource access, migration, dependency
change, commit, or push occurred.

## Pending live acceptance plan

No canary is authorized. A separately approved canary must use an operator-
selected disposable or verified production-compatible registry, verified
pre-run backup, approved query/configuration/budgets, exact unexpired provider
authorization, explicit compatible Chrome/ChromeDriver paths, isolated export
destination, explicit page/runtime limits, and the guarded `search_release.py`
wrapper. Acceptance requires a
`SUCCESS` registry state, verified `search-discovery-v1` publication, verified
post-run backup, no lock/lease/integrity failure, and operator review of
accepted/review/rejected classifier evidence. Any non-success, mismatch,
verification page, browser failure, or publication/backup failure is a failed
canary and must not be relabeled success. Contact enrichment, contact export,
and combined export require separate explicit authorization/selection if they
are included in that later acceptance scope.

ADR-01 Phase II remains gated until Search passes independent production
acceptance. Google Maps remains protected and unchanged.
