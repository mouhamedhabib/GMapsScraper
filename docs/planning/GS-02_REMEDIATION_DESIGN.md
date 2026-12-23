# GS-02 — Google Search Remediation Architecture Design

- **Date:** 2026-12-21
- **Scope:** Design and documentation only
- **Implementation status:** GS02-IMP-00 through -13 complete offline;
  independent live canary remains separately gated and unapproved
- **Target:** Independent company Google Search production readiness under
  ADR-01 Phase I

## Executive decision

The recommended design is a Search-owned orchestration path over proven
schema-v8 primitives. Search must stop inheriting Maps finalization semantics,
but it should reuse the registry resolver, transactional budget enforcement,
query ledger, run leases, lifecycle transitions, manifest-last publication
patterns, backup verification, and unified exporter.

Google Maps collection and browser behavior remain unchanged. The only proposed
Maps-path change is an additive production-release lock shared by the guarded
Maps and future Search release wrappers. This lock is required because separate
per-run leases do not prove that concurrent registry writers are safe.

The design introduces no hybrid campaign orchestration. Search must pass its
own production acceptance matrix before ADR-01 Phase II can be considered.

## Non-negotiable boundaries

- Search and Maps use separate query files, run IDs, browser sessions, provider
  authorization, failure handling, and source-specific publications.
- SQLite remains authoritative for identity decisions and NEW budgets.
- Only a newly committed, non-review `NEW/CREATE_COMPANY` decision consumes
  capacity, in the same transaction as the decision and entity changes.
- Only an eligible `INTERRUPTED` Search run may resume, with exact stored
  configuration. `SUCCESS`, `PARTIAL`, and `FAILED` never resume.
- Browser availability is not provider authorization.
- Live discovery, direct website enrichment, and Google email fallback are
  distinct authorized operations.
- Production writers are serialized. Future hybrid orchestration must sequence
  source write phases unless a separately approved concurrency design proves a
  stronger contract.
- No runtime path initializes or migrates a registry.
- Maps output, qualification, CLI compatibility, browser factory, and terminal
  semantics must remain unchanged.

## Target architecture

```text
Search authorization document
        |
        v
Search release preflight -- acquire shared production-release lock
        |
        v
Search run coordinator -- schema-v8 run lease + heartbeat
        |
        +--> Search query file/config hash
        +--> schema-v8 durable query ledger and result telemetry
        +--> Search-only Selenium browser session
        +--> deterministic official-site classifier
        +--> shared RegistryService transaction + durable budgets
        |
        v
Search-specific manifest-last publication
        |
        +--> optional separately authorized contact-enrichment run
        |
        +--> explicit combined unified export from successful source runs
```

The coordinator should be introduced in
`company_registry/search_authoritative.py` and Search-specific helper modules.
It should compose existing low-level components rather than subclass
`AuthoritativeMapsSession`. This avoids both Maps-only finalization and a risky
refactor of the stabilized Maps session.

## Truthful lifecycle contract

### Run outcome derivation

| State | Search meaning |
| --- | --- |
| `RUNNING` | One fenced Search writer owns an unexpired lease and may mutate the run. |
| `FINALIZING` | Discovery is closed; required Search artifacts are being published and verified. |
| `SUCCESS` | The target or complete-query condition was met without query failures, and all required Search artifacts verify. |
| `PARTIAL` | Verified partial artifacts exist, but one or more terminal query failures remain. It is terminal, non-resumable, and not production-accepted. |
| `INTERRUPTED` | Work stopped before a valid completion condition for a recoverable external/process reason. It may resume only after exact validation and explicit authorization. |
| `FAILED` | A non-recoverable invariant, registry, authorization, configuration, or publication precondition failed. It is terminal and non-resumable. |

`SUCCESS` is permitted when either every scheduled query ends in `COMPLETED` or
`NO_RESULTS`, or the durable global NEW target is reached without an earlier
query failure. A blocked page, consent page, manual abort, browser loss,
heartbeat failure, runtime limit, or operator interruption cannot become
`SUCCESS` merely because some rows were collected.

### Query states

Reuse schema-v8 `discovery_run_queries` and its existing states. Search maps
events as follows:

- ordinary exhaustion: `COMPLETED` or `NO_RESULTS`;
- block/verification: `VERIFICATION_ABORTED`;
- consent refusal: `CONSENT_ABORTED`;
- transient network loss: `NETWORK_INTERRUPTED`;
- bounded result timeout: `SEARCH_TIMEOUT`;
- operator/process stop: `INTERRUPTED`;
- deterministic internal failure: `FAILED`.

Every attempt calls the existing query start/finish functions. Completed/no-
result queries are skipped on resume. Retryable states may be retried only
within a configured attempt cap and with a fresh resume authorization event.

### Orphan handling

A heartbeat failure immediately stops new result acceptance. The coordinator
attempts a fenced transition to `INTERRUPTED`. If the process dies or the lease
expires first, an explicit orphan-recovery command must acquire the expired
lease, prove the stored configuration and query ledger, mark any stale
`RUNNING` query `INTERRUPTED`, transition the run to `INTERRUPTED`, and release
the lease. Direct resume of an expired `RUNNING` Search row is forbidden.

## Provider authorization gate

Any future live company Search entry point must validate an operator-approved
authorization document before constructing a provider client, resolving a
driver, creating a run, or opening a browser. There is no `--force`, implicit
default, environment bypass, or inference from installed software.

### Authorization document contract

The canonical document format should be versioned and contain:

- `authorization_id`, `format_version`, `approval_reference` and
  `policy_reference`;
- provider `GOOGLE_SEARCH` and one exact operation:
  `COMPANY_DISCOVERY`, `WEBSITE_CONTACT_ENRICHMENT`, or
  `GOOGLE_EMAIL_FALLBACK`;
- fresh `run_id` or explicit `resume_run_id`/recovery purpose;
- query-file SHA-256, canonical query-list SHA-256, run-configuration SHA-256,
  and classifier version for discovery;
- allowed mode, headless/windowed choice, maximum queries/pages/runtime, global
  and optional per-query NEW budgets;
- issued and expiry timestamps;
- allowed provider URL family and whether manual verification is permitted;
- for website enrichment, an immutable cohort digest rather than unrestricted
  arbitrary browsing.

Validation is fail closed: exact provider/operation/configuration match,
unexpired time window, supported format/policy, nonempty approval reference,
and limits no broader than the requested run. Resume and finalization recovery
require their own authorization event; they do not rewrite the original run
configuration.

The repository can prove that a supplied approval artifact matched the run; it
cannot authenticate the human approver or decide external provider policy.
Those remain operator/governance responsibilities.

### Durable authorization evidence

A proposed schema-v9 migration adds:

- `discovery_run_metadata`: one row per discovery run with source system,
  provider, operation, canonical non-secret configuration JSON, and hash;
- `discovery_run_authorizations`: append-only START/RESUME/RECOVER events with
  authorization ID, document hash, scope hash, approval/policy references,
  issued/expiry timestamps, and recorded time;
- `discovery_result_classifications`: immutable classifier version, decision,
  reason codes, and bounded evidence linked to run/query/result key.

The authorization document itself remains a protected operational artifact;
the registry stores its identifiers, canonical scope, and digest without
credentials or signatures.

## Browser infrastructure assessment

No browser was launched during GS-02.

### Verified local environment

| Component | Verified value | Evidence/method |
| --- | --- | --- |
| Installed Google Chrome | `151.0.7922.169-1` (`151.0.7922.169`) | `dpkg-query`; `/usr/bin/google-chrome` resolves to `/opt/google/chrome/google-chrome` |
| Local Chrome DEB | `google-chrome-stable` `151.0.7922.169-1`, amd64 | `dpkg-deb -f google-chrome-stable_current_amd64.deb` |
| Selenium ChromeDriver | `151.0.7922.138` | Existing Selenium cache binary under `/home/wsl/.cache/selenium/chromedriver/linux64/151.0.7922.138/` |
| undetected-chromedriver binary | `151.0.7922.138` | Existing binary under `/home/wsl/.local/share/undetected_chromedriver/` |
| Selenium Python package | `4.22.0` | Existing project virtual environment metadata |
| undetected-chromedriver package | `3.5.5` | Existing project virtual environment metadata |

Chrome and both driver binaries share major version 151. This satisfies the
normal major-version compatibility prerequisite. A live handshake was not
performed, so runtime compatibility remains unproven until a separately
approved readiness check. Selenium cache metadata contains a
`4.22-nightly` telemetry label, but the installed package is verified as
`4.22.0`; this is not evidence of a runtime defect.

### Current initialization paths

- Maps: `utils/google_maps_scraper.py::GoogleMaps.create_chrome_driver` uses
  `undetected_chromedriver`, detects the installed Chrome major, adds the
  existing fingerprint-defense extension, and creates one long-lived driver
  per worker. `get_or_create_driver`, `close_extra_tabs`, and `quit_driver`
  manage reuse and cleanup. Current authoritative runtime controls require one
  worker.
- Company Search: `utils/google_search_discovery.py::create_chrome_driver` uses
  standard Selenium `webdriver.Chrome(options=...)`. It sets headless/windowed,
  popup, and window-size options but supplies neither an explicit Chrome binary
  nor a `Service` path; Selenium Manager therefore controls resolution. One
  driver is created per invocation and `discover_companies` calls `quit()` in a
  `finally` block.
- Contact enrichment: `utils/enrich_leads.py::create_chrome_driver` uses
  `undetected_chromedriver`; `BrowserSession` reuses one driver and permits one
  replacement. Search email enrichment and fallback reuse that wrapper.

### Browser design decision

- Preserve the Maps factory and extension configuration byte-for-byte unless a
  separately approved Maps task proves a need to change them.
- Add a Search-specific `SearchBrowserConfig` and factory. Production preflight
  resolves explicit existing Chrome and ChromeDriver paths, verifies executable
  files and matching majors, and passes `binary_location` plus Selenium
  `Service(executable_path=...)`. It must not download or update a driver.
- Keep browser cleanup in a Search-owned context manager with one bounded
  replacement at most. Driver creation failure is a typed interruption, not an
  empty successful result.
- Use a separate browser process and profile for each source run. No Maps,
  Search, or enrichment run shares a driver, cookies, profile directory, or
  window handles. Default runs use isolated temporary profiles; any persistent
  manual-verification profile is Search-only, operator-selected, protected,
  and locked to one process.
- Do not add Playwright or another browser dependency. Existing Selenium is
  adequate for the proposed architecture; selector quality is a separate
  acceptance question.

### Browser-specific defects and non-defects

Confirmed Search browser gaps are implicit driver resolution, no preflighted
binary/driver contract, and no typed browser lifecycle outcome. They are
separate from the false-success, lease, query-ledger, and registry-budget
defects. No Chrome/ChromeDriver major mismatch is present. Maps browser setup is
not a GS-02 defect.

### Resource and future-hybrid implications

A Maps worker owns one Chrome process tree; company Search owns one; enrichment
owns one with at most one replacement. Phase I runs sources independently.
Future hybrid design should schedule source phases sequentially by default,
release each browser before the next phase, and never equate parallel browsers
with safe parallel registry writers. Any later concurrency requires measured
memory/process limits and a separately approved registry-writer design.

## Search-specific publication, resume, and recovery

### Production writer serialization

The guarded Maps and future Search release parent processes should acquire the
same non-blocking OS advisory lock derived from the resolved registry path. The
parent holds it from pre-backup validation through subprocess completion,
artifact verification, and post-success backup. Process death releases the
kernel lock; a leftover lock file is not treated as ownership. Direct production
activation outside these wrappers remains unsupported.

This release lock complements rather than replaces per-run SQLite leases. The
release lock serializes production runs; the run lease fences resume,
heartbeats, decisions, and finalization inside one run. The existing concurrent
Maps/Search integration test demonstrates one resolver interleaving only and
must not be cited as proof that concurrent production writers are safe.

### Required publication

Create an immutable `search-discovery-v1/<run-id>/` dataset containing:

- accepted companies, limited to committed non-review Search
  `NEW/CREATE_COMPANY` decisions;
- review candidates and official-site classification reason codes;
- a run summary with query terminal states, durable budget counts, provider,
  classifier version, authorization event IDs, and source provenance;
- one manifest published last, covering every required file, schema/format
  versions, hashes, row counts, company/decision IDs, query ledger digest, run
  status, and registry schema version.

Search completion must not call Maps qualification or publish empty employment
and mission artifacts. `SUCCESS`/`PARTIAL` is written only after the complete
Search dataset verifies against SQLite. Combined unified export remains an
explicit downstream operation and consumes only independently successful source
runs.

### Resume

Resume accepts only a Search `INTERRUPTED` run, an expired/no active writer
lease, exact configuration and query ledger, the same global/per-query budgets,
the same provider/classifier contract, and a valid RESUME authorization event.
It skips successful queries and idempotently re-observes durable result keys.
Terminal runs require a new run ID for continuation.

### Recovery

- `FINALIZING`: a fenced Search finalizer derives the intended terminal outcome
  from the durable ledger, rebuilds/verifies the required Search dataset, and
  completes the transition.
- terminal `SUCCESS` or `PARTIAL`: read-only recovery publishes to a new explicit
  destination, never overwrites a differing artifact, and proves registry status
  unchanged.
- expired `RUNNING`: orphan recovery may only reconcile the run to
  `INTERRUPTED`; it does not continue discovery in the same operation.
- backups: the Search release wrapper reuses verified SQLite backup primitives
  before a fresh/resumed production run and after a verified successful run.

## Registry-linked contact provenance

Contact enrichment remains a separate, independently authorized operation. It
must not mutate the original Search discovery observation or silently promote a
review result.

A proposed schema-v10 migration adds:

- `contact_enrichment_runs`: lifecycle/configuration/authorization metadata and
  an immutable input cohort digest;
- `contact_observations`: append-only company-linked evidence with enrichment
  run, source discovery run, method, source URL/domain, normalized contact
  value, classification (`ACCEPT`, `REVIEW`, `REJECT`), reason, evidence hash,
  and observation time.

Direct website extraction and Google email fallback use different operations
and authorization events. A contact export explicitly selects enrichment run
IDs and is manifest-last. The unified exporter may consume accepted/review
contact evidence only when those enrichment runs are explicitly supplied; it
must never select an unscoped “latest” value.

Schema v10 is intentionally separate from v9 so discovery can reach independent
production readiness without coupling its migration rollback to contact work.

## Official website classification

The classification pipeline is deterministic and versioned:

1. extract raw organic result metadata;
2. unwrap Google result URLs without navigating to the candidate website;
3. normalize the registrable domain and result identity;
4. classify as `ACCEPT`, `REVIEW`, or `REJECT` with ordered reason codes;
5. persist the classification before registry resolution;
6. send only `ACCEPT` to the identity resolver, while `REVIEW` remains
   non-authoritative and `REJECT` remains query telemetry.

The classifier may reuse current denylist/title/path rules, but those rules must
move behind a versioned pure interface. Positive acceptance must use an explicit
evidence policy; it must not describe a site as proven official when only
search-result evidence exists. Any future candidate-site navigation is a
separate authorized operation, not an implicit classifier feature.

A frozen labeled corpus should cover official sites, corporate shared domains,
branches, directories, social sites, job boards, articles, opaque `/goto`
links, internationalized domains, malformed URLs, and duplicate results.
Acceptance thresholds are set before an approved live canary. Precision is the
primary safety metric; recall shortfalls route to review rather than weakening
identity rules.

## Findings-to-design specification

The GS-01 audit remains the canonical detailed evidence record. Each section
below states the implementation contract for its confirmed finding.

### GS01-01 — False-success completion

- **Root cause/evidence:** `discover_companies` returns the same list shape for
  normal completion, blocking, manual abort, and swallowed query failures;
  `run_search_discovery` completes every normal return.
- **Reuse:** schema-v8 lifecycle transitions, query statuses, result telemetry,
  and Maps outcome-derivation concepts.
- **Change:** return typed query/run outcomes; derive terminal status solely
  from the durable ledger and budget; fail closed on unclassified exceptions.
- **Affected interfaces:** `utils/google_search_discovery.py::discover_companies`,
  `run_search_discovery`; proposed `utils/search_run_coordinator.py`.
- **Migration:** none; v8 states are sufficient.
- **Dependencies:** GS02-IMP-02, -03 and -04.
- **Regression risks:** changing legacy exit behavior; misclassifying target-
  reached runs; losing a final checkpoint.
- **Acceptance:** blocked, aborted, timed-out, or failed queries cannot produce
  `SUCCESS`; every started query has a durable terminal state.
- **Offline tests:** table-driven fake-provider events, signal injection, block
  pages, browser construction failure, and status/export assertions.
- **Rollback:** revert the coordinator before production activation; no schema
  rollback. Never roll back by relabeling existing terminal rows.

### GS01-02 — Missing heartbeat

- **Root cause/evidence:** Search inherits a 120-second run lease but never calls
  `start_heartbeat`; failure cleanup may also lose the lease.
- **Reuse:** `run_lease.py`, lifecycle fencing, heartbeat diagnostics, and the
  proven Maps start/assert/release sequence.
- **Change:** Search coordinator owns heartbeat start after exact configuration,
  health checks before/after queries, and release in every terminal path.
- **Affected interfaces:** `company_registry/search_authoritative.py`; proposed
  `company_registry/search_run_recovery.py`.
- **Migration:** none.
- **Dependencies:** GS02-IMP-02; orphan recovery in -06.
- **Regression risks:** heartbeat thread leaks, releasing another owner's lease,
  and masking the primary exception.
- **Acceptance:** fake-clock runs survive multiple lease intervals; renewal
  failure stops acceptance; no successful exit retains a lease.
- **Offline tests:** injected clocks/connections, renewal failure, ownership
  loss, cleanup exception ordering, and orphan reconciliation.
- **Rollback:** stop new Search runs, allow leases to expire, and revert Search
  coordinator code; do not clear lease fields manually.

### GS01-03 — Non-durable budgets

- **Root cause/evidence:** Search uses `RunAcceptanceBudget` only in process
  memory and omits `new_company_limit`, `max_new_per_query`, and `query_index`
  from authoritative commits.
- **Reuse:** schema-v8 run/query budget columns,
  `RegistryService.resolve_with_metadata`, and budget snapshot helpers.
- **Change:** persist exact limits at run creation; pass query index for every
  decision; use in-memory reservations only as an optimization synchronized
  from SQLite, never as authority.
- **Affected interfaces:** `AuthoritativeSearchSession.resolve`, Search CLI/run
  configuration, query coordinator.
- **Migration:** none.
- **Dependencies:** GS02-IMP-01 through -05.
- **Regression risks:** off-by-one capacity, query/global limit precedence, and
  same-result retries consuming capacity.
- **Acceptance:** concurrent/retried decision attempts cannot exceed either
  limit; only newly committed qualifying decisions increment counts.
- **Offline tests:** transaction failure injection, duplicate retries,
  global/query boundary matrices, resume snapshots, and SQLite assertions.
- **Rollback:** revert before production use; existing v8 limit/count state is
  preserved and remains inspectable.

### GS01-04 — Maps-specific finalization

- **Root cause/evidence:** Search inherits Maps `complete`, including Maps-only
  qualification and employment/mission artifacts.
- **Reuse:** generic NEW-company projection, manifest verification patterns,
  immutable unified export, lifecycle transitions, and recovery staging.
- **Change:** Search-owned publication and verification contract described
  above; no Maps qualification calls.
- **Affected interfaces:** proposed `company_registry/search_exports.py` and
  `search_export_recovery.py`; `AuthoritativeSearchSession.complete`.
- **Migration:** v9 classification/metadata must exist before final format v1.
- **Dependencies:** GS02-IMP-07 through -10.
- **Regression risks:** incomplete manifest coverage, divergent projections,
  combined-export provenance changes.
- **Acceptance:** Search success verifies only required Search artifacts against
  SQLite; Maps output remains byte/contract compatible in regression tests.
- **Offline tests:** failure at every stage/rename, hash/count corruption,
  idempotent recovery, differing-destination conflict, and unified export from
  one Maps plus one Search success.
- **Rollback:** versioned directories coexist; stop publishing v1 and revert
  code. Never overwrite or delete committed manifests.

### GS01-05 — Missing durable query/configuration contract

- **Root cause/evidence:** Search does not configure/start/finish schema-v8
  queries, supplies no query index, and shares Maps' default query file.
- **Reuse:** `discovery_run_queries`, `query_observability.py`, canonical JSON,
  and exact configuration hashes.
- **Change:** introduce `search_company_queries.txt` as the Search default;
  persist ordered normalized queries and a Search configuration hash; use query
  start/finish/result interfaces.
- **Affected interfaces:** Search CLI defaults, proposed Search query parser,
  Search session configuration and coordinator.
- **Migration:** none for ledger; v9 stores auditable canonical config JSON.
- **Dependencies:** GS02-IMP-01, -03 and -07.
- **Regression risks:** accidental Maps query-file change, normalization drift,
  and resume hash incompatibility.
- **Acceptance:** Maps still defaults to `queries.txt`; Search requires its own
  file; reordered/changed queries fail resume before browser creation.
- **Offline tests:** encoding/comments/duplicates, stable hash fixtures, ledger
  equality, changed order, and separate-default CLI tests.
- **Rollback:** retain the old Search CLI only as explicitly legacy; remove the
  new default before any authorized run if acceptance fails.

### GS01-06 — Missing Search release/recovery path

- **Root cause/evidence:** current Search rejects protected production paths and
  has no backup/preflight/release wrapper.
- **Reuse:** `local_release.py` backup verification and command-runner patterns,
  path validation, terminal inspection, and export recovery concepts.
- **Change:** add a Search-only guarded release wrapper; share only backup and
  production-lock primitives. Keep Maps command construction unchanged.
- **Affected interfaces:** proposed `search_release.py` and
  `company_registry/production_lock.py`; additive lock use in
  `local_release.py::execute_release`.
- **Migration:** no database migration for the lock; v9 is a release
  prerequisite for Search.
- **Dependencies:** all core discovery/publication tasks; GS02-IMP-11.
- **Regression risks:** lock contention blocking legitimate Maps work, stale
  lock-file handling, and backup ordering.
- **Acceptance:** one production release lock spans backup through terminal
  verification; a second Maps/Search release fails before browser/database
  mutation; Maps command/output remains unchanged.
- **Offline tests:** two-process lock contention, crash release, pre/post backup
  order, runner failure, path protection, and existing Maps release suite.
- **Rollback:** with no active release, revert wrapper lock integration; flock
  state releases with the process. Preserve lock file and backups as evidence.

### GS01-07 — Implicit provider authorization

- **Root cause/evidence:** Google is hard-coded but no run record proves provider,
  operation, approval, scope, or authorized network stage.
- **Reuse:** fail-closed preflight style, canonical configuration hashing, and
  protected operational artifacts.
- **Change:** implement the authorization document/gate and v9 append-only audit
  records. Provider construction requires a validated authorization context.
- **Affected interfaces:** proposed `utils/provider_authorization.py`, v9 schema,
  Search CLI/release/coordinator, enrichment entry points later.
- **Migration:** required, schema v9.
- **Dependencies:** GS02-IMP-07 before -08, -11, or any canary.
- **Regression risks:** false authorization rejection, time-zone/expiry bugs,
  sensitive data copied into metadata, and a test-only bypass leaking to CLI.
- **Acceptance:** missing/mismatched/expired/overbroad documents fail before run
  or browser creation; exact authorization digest/events appear in the registry
  and manifest; no CLI bypass exists.
- **Offline tests:** canonicalization, digest, expiry boundaries, scope mismatch,
  separate operation types, resume/recovery events, and fake provider proving
  no driver factory call on rejection.
- **Rollback:** restore the verified pre-v9 database backup and prior code; keep
  the v9 database read-only for evidence. Never downgrade in place.

### GS01-08 — Heuristic candidate-site verification

- **Root cause/evidence:** selectors and denylist/path/title rules are not a
  versioned positive classification contract; `/goto` failures can drop valid
  results.
- **Reuse:** URL unwrapping, existing filters as initial reason rules, stable
  result keys, review semantics, and registry quarantine behavior.
- **Change:** pure versioned classifier, v9 classification evidence, review
  routing, and frozen labeled corpus. No implicit candidate-site navigation.
- **Affected interfaces:** proposed `utils/official_site_classifier.py`,
  `google_search_client.py`, discovery coordinator, v9 schema/export.
- **Migration:** required, schema v9 classification table.
- **Dependencies:** GS02-IMP-07 and -09.
- **Regression risks:** precision/recall shifts, rule-order instability,
  internationalized-domain errors, and persisting unbounded snippets.
- **Acceptance:** deterministic decisions/reasons; only `ACCEPT` reaches the
  resolver; corpus thresholds pass; `/goto` unresolved is REVIEW/REJECT with an
  explicit reason, never silently lost.
- **Offline tests:** labeled corpus, property tests for normalization, selector
  fixture variants, opaque redirects with fake openers, and bounded evidence.
- **Rollback:** select the prior classifier version only for a new run; never
  rewrite historical classifications. Abort rollout if corpus thresholds fall.

### GS01-09 — Legacy failure suppression

- **Root cause/evidence:** browser/query exceptions are printed and returned as
  normal legacy results; process exit remains successful.
- **Reuse:** typed coordinator outcomes and atomic legacy checkpoints.
- **Change:** separate checkpoint persistence from run success; fatal browser
  and provider failures return non-zero typed outcomes in every live mode.
- **Affected interfaces:** Search CLI `main`, discovery coordinator, legacy
  compatibility adapter.
- **Migration:** none.
- **Dependencies:** GS02-IMP-03 and -04.
- **Regression risks:** scripts relying on exit zero despite failure.
- **Acceptance:** fatal failures are non-zero and preserve the last atomic
  checkpoint; empty legitimate results remain distinguishable.
- **Offline tests:** CLI exit matrix, browser failure, per-query exception,
  checkpoint corruption/failure, and zero-result success.
- **Rollback:** retain a versioned legacy adapter only for offline file
  processing; do not restore false-success live semantics.

### GS01-10 — Domain-only legacy deduplication

- **Root cause/evidence:** legacy merge/known-company paths normally select the
  domain as strongest Search identity and can remove distinct entities before
  registry review.
- **Reuse:** shared registry resolver, company/branch model, ambiguous/review
  outcomes, and authoritative `company_id` unified export.
- **Change:** authoritative production Search never uses CSV/domain dedup as an
  acceptance authority. Domain merge remains explicitly legacy display logic.
- **Affected interfaces:** coordinator ordering, `KnownCompanies` use in Search,
  module/CLI compatibility text.
- **Migration:** none.
- **Dependencies:** GS02-IMP-04 and -05.
- **Regression risks:** more review volume and apparent duplicate rows.
- **Acceptance:** all accepted candidates reach registry resolution; shared
  domain alone cannot merge; output deduplicates by committed company ID.
- **Offline tests:** shared corporate domain, branch, same-run retry, cross-run
  known company, and ambiguous identity cases.
- **Rollback:** disable authoritative Search rather than falling back to
  domain-only production acceptance.

### GS01-11 — Contact evidence outside registry provenance

- **Root cause/evidence:** direct/fallback enrichment checkpoints CSV identities
  and cannot link evidence to authoritative company/source/enrichment runs.
- **Reuse:** existing extraction/validation/ranking functions, atomic checkpoint
  behavior, company IDs, manifest-last export, and provider gate.
- **Change:** schema-v10 enrichment/contact evidence contract and explicit
  enrichment-run selection in exports.
- **Affected interfaces:** proposed `company_registry/contact_evidence.py` and
  `contact_exports.py`; adapters around `enrich_search_emails.py` and
  `search_email_fallback.py`; unified export selection.
- **Migration:** required, schema v10, separately approved after v9.
- **Dependencies:** GS02-IMP-07, -12 and -13; discovery can be accepted before
  optional contact integration if its acceptance criteria exclude contacts.
- **Regression risks:** sensitive evidence exposure, selecting stale/unscoped
  contacts, identity drift, and coupling enrichment failure to discovery.
- **Acceptance:** every contact has company, discovery-run, enrichment-run,
  method, source, decision, and timestamp provenance; discovery status is
  unchanged by enrichment failure; exports require explicit run IDs.
- **Offline tests:** temp-registry evidence insertion, idempotency, source
  mismatch, operation authorization, redaction/bounded manifests, and explicit
  selection in unified export.
- **Rollback:** restore the pre-v10 backup and prior code; preserve v10 DB and
  exports read-only. Discovery v9 artifacts remain valid independently.

### GS01-12 — Schema-v4 operator drift

- **Root cause/evidence:** Search CLI/README still describe schema v4 while
  runtime requires schema v8.
- **Reuse:** canonical docs and explicit storage initialization/migration CLIs.
- **Change:** update public Search instructions only in the implementation task,
  naming the actual supported schema and release gate; historical reports stay
  unchanged.
- **Affected interfaces:** Search CLI help, README, module/release docs.
- **Migration:** documentation alone does not migrate; v9/v10 remain explicit
  separately approved migrations.
- **Dependencies:** update with each implemented contract, finalized in
  GS02-IMP-13.
- **Regression risks:** docs claiming readiness before acceptance.
- **Acceptance:** no active instructions claim schema v4 or authorize live use;
  commands match tested interfaces and approval gates.
- **Offline tests:** help-text tests, stale-wording scan, link/path validation.
- **Rollback:** revert only inaccurate current docs; never alter historical
  evidence to hide the old contract.

## Stable implementation task sequence

Every task below requires separate implementation approval. A task may merge
only after its focused offline acceptance tests pass.

| ID | Task | Dependencies | Schema |
| --- | --- | --- | --- |
| GS02-IMP-00 | Freeze Maps release/browser/export compatibility tests and Search GS-01 defect reproductions. | None | None |
| GS02-IMP-01 | Add Search-only query parser/default and exact run-configuration model. | 00 | None |
| GS02-IMP-02 | Replace Maps-session inheritance with a Search-owned coordinator over v8 lease/lifecycle primitives. | 00–01 | None |
| GS02-IMP-03 | Wire v8 query ledger/result telemetry and typed query outcomes. | 02 | None |
| GS02-IMP-04 | Implement truthful run outcome derivation and live-mode exit semantics. | 03 | None |
| GS02-IMP-05 | Wire transactional global/per-query budgets and registry-only production deduplication. | 03–04 | None |
| GS02-IMP-06 | Implement eligible resume, heartbeat/orphan reconciliation, and exact-config recovery. | 02–05 | None |
| GS02-IMP-07 | Add schema v9 metadata/authorization/classification tables and provider authorization gate. | 00–01 | v9 |
| GS02-IMP-08 | Add Search browser config, explicit local driver resolution, lifecycle wrapper, and readiness preflight. | 04, 07 | None |
| GS02-IMP-09 | Add versioned official-site classifier, review routing, and frozen corpus. | 03, 07 | v9 |
| GS02-IMP-10 | Add Search-specific publication, FINALIZING recovery, and terminal export recovery. | 04–07, 09 | v9 |
| GS02-IMP-11 | Add guarded Search release/backup flow and shared production-release lock; run full Maps regressions. | 06, 08, 10 | None |
| GS02-IMP-12 | Add schema v10 enrichment runs and contact observations plus adapters. | 07, 11 | v10 |
| GS02-IMP-13 | Add explicit contact/combined export selection, full independent acceptance suite, and current operator docs. | 10–12 | v10 if contacts included |

The first independently useful milestone is GS02-IMP-06 on a disposable
schema-v8 registry. No live canary is eligible until GS02-IMP-11 passes. Contact
tasks do not block discovery-only readiness unless the operator's acceptance
criteria explicitly require contact coverage.

## Offline test strategy

Implementation testing should remain layered:

1. pure query/configuration, authorization, classifier, and outcome-state unit
   tests with frozen clocks and fixtures;
2. temporary schema-v8/v9/v10 registry integration tests for leases, budgets,
   query ledgers, resume, migrations, and provenance;
3. fake-driver/fake-provider coordinator tests with no network or browser;
4. publication failure injection at every stage plus hash/projection recovery;
5. two-process production-lock tests;
6. the existing focused Search suite, then all Company Registry tests;
7. the complete Maps authoritative, runtime-control, local-release, export,
   browser-factory mock, and offline regression suites;
8. only after those pass, the full offline suite.

No unit/integration test may infer offline mode from a missing authorization.
Tests inject an explicit fake provider implementation that cannot perform
network I/O.

## Migration and rollback policy

- Core lifecycle remediation deliberately runs on schema v8.
- Schema v9 and v10 are explicit migrations, never runtime side effects.
- Before either migration: stop all writers, verify integrity/foreign keys,
  create and verify a SQLite backup, and record the exact code/schema pair.
- Migration tests cover v8→v9 and v9→v10 plus fresh initialization. Maps must
  pass against every schema version it is declared to support.
- v9/v10 are additive but still change the repository's exact schema contract.
  Their rollout is atomic with compatible code and a verified backup; old code
  is not expected to open a newer registry. Maps regression acceptance is a
  prerequisite to either rollout.
- There is no in-place downgrade. Rollback restores the verified pre-migration
  backup with the matching prior code while preserving the newer database as
  read-only evidence.
- Versioned exports are immutable. Rollback selects a prior compatible exporter
  for a new destination; it never replaces an existing committed manifest.

## Independent production acceptance gate

Search remains NO-GO until all required discovery tasks pass and an operator
approves a separate canary. Minimum evidence:

- truthful status matrix and eligible resume/orphan recovery;
- lease survival and injected renewal-failure behavior;
- durable global/per-query budget boundary tests;
- exact query/configuration and authorization audit records;
- no concurrent production writer in lock tests;
- Search-specific publication/recovery verification;
- classifier corpus thresholds and review routing;
- explicit existing Chrome/driver readiness without downloads;
- full offline Search/Registry/Maps regression pass;
- verified pre-canary backup and a canary-specific, unexpired provider
  authorization document.

Browser presence, passing offline tests, or completion of this design does not
authorize the canary.

## Remaining design unknowns

- Operator/governance ownership and storage location for authorization
  documents and external provider-policy decisions.
- Numeric classifier precision/recall thresholds and the approved labeled
  corpus composition.
- Whether discovery-only production acceptance may precede contact provenance
  v10.
- Approved Search runtime/page/query/attempt limits.
- Whether manual verification will ever be permitted in production and, if so,
  the protected Search-only profile policy.
- Measured Chrome resource ceilings for any future hybrid design.

## Approval boundary

GS02-IMP-00 through -13 are complete offline. This design does not authorize a
schema migration, browser launch, live canary, production operation, or hybrid
work. The next operator decision is whether to approve the separately scoped
independent Search canary described in `CURRENT_TASK.md`.
