# Batch 03 operator preflight

Phase 7 records the offline readiness state for Batch 03. It does not approve
or launch a run. Batch 03 requires a separate operator approval after every
placeholder below has been resolved.

## Current recommendation

**NO-GO.** The schema-v8 registry and offline runtime controls are ready, but
there is no approved Batch 03 query file, run ID, independent global NEW-company
budget, or explicit per-query NEW-company limit. Batch 02 queries and budgets
must not be reused implicitly.

## Extraction modes

The proposed Batch 03 mode is **Fast** (Maps-only). This is the safe default:
omit `--visit-company-websites`. Maps-provided website URLs, phone numbers, and
other available fields are retained, but no company website or contact page is
opened and website enrichment is recorded as `NOT_ATTEMPTED` where applicable.

**Deep** extraction is a separate explicit choice. It requires
`--visit-company-websites` and permits the existing bounded website/contact-page
workflow. Any `--suggested-ext PATH` also requires that flag. Enabling Deep mode
or changing normalized suggested extensions changes the durable configuration
and therefore cannot be silently applied to an incompatible interrupted run.
Deep mode is not approved by this preflight.

## Query-driven geography and policy v4

Use an operator-approved UTF-8 query file. The preferred declared format is one
tab-separated record per line:

```text
exact Google Maps search text<TAB>target city<TAB>target country
```

The search text is sent to Maps exactly as supplied. The city and country are
qualification declarations, not replacements for the search text. Validation
must report malformed or duplicate specifications and must not rewrite them.
Legacy single-field lines can lack a durable geography declaration; an
`UNDECLARED` query has no confirmed target geography and its otherwise eligible
results require `REVIEW` under
`maps-dual-purpose-v4-confirmed-geography`. An approved file must be validated
before launch, with every query's exact text, target city, target country,
declaration status, duplicate/malformed status, and expected v4 implication
reviewed by the operator.

No approved Batch 03 query file was found during this preflight. Existing
`queries_batch02.txt` and `google_queries.txt` were deliberately not treated as
Batch 03 inputs.

## Fixed and proposed runtime configuration

The release wrapper fixes authoritative schema-v8 operation, a single worker,
and qualification policy `maps-dual-purpose-v4-confirmed-geography`. The
proposed settings are:

| Setting | Proposed value | Readiness |
| --- | --- | --- |
| Query selection | `<APPROVED_BATCH03_QUERY_FILE>` | Pending operator input |
| Run ID | `<UNIQUE_BATCH03_RUN_ID>` | Pending operator input |
| Global NEW budget | `<APPROVED_GLOBAL_NEW_BUDGET>` | Pending operator input |
| Per-query NEW limit | `<APPROVED_PER_QUERY_NEW_LIMIT>` | Pending operator input |
| Workers | `1` | Fixed by release wrapper |
| Qualification | `maps-dual-purpose-v4-confirmed-geography` | Fixed by release wrapper |
| Website mode | Fast / OFF | Safe default; omit opt-in flag |
| Query delay | `5` seconds | Explicit |
| Runtime ceiling | `240` minutes | Explicit |
| Consecutive query-failure threshold | `3` | Explicit |
| Scroll limit | `1` minute per query | Existing safe default |
| Browser | Headless | Existing safe default |
| Registry | `data/local_registry/company_registry.db` | Verified schema v8 |
| Backup directory | `data/local_registry/backups` | Verified |
| Export directory | `data/local_registry/exports` | Exists and is writable |

The global NEW budget and per-query limit are independent approvals. Never
derive either value from an earlier PARTIAL run or from the global cap alone.
Schema-v8 resolution reuses matched company identities, and only genuinely new
companies consume a new run's NEW budget.

## Runtime limits and terminal states

The five-second delay is applied between scheduled queries. The 240-minute
ceiling and threshold of three consecutive query failures cause a safe stop and
durable terminal/interruption handling; they do not authorize automatic retry.
The existing one-minute scroll ceiling remains unchanged.

`INTERRUPTED` is the only resumable terminal state, and only with the same
durable configuration (including query specifications, website mode, normalized
extensions, budgets, qualification policy, and runtime controls):

```bash
.venv/bin/python local_release.py resume \
  --query-file <SAME_APPROVED_QUERY_FILE> \
  --max-new <SAME_APPROVED_GLOBAL_NEW_BUDGET> \
  --max-new-per-query <SAME_APPROVED_PER_QUERY_NEW_LIMIT> \
  --run-id <SAME_INTERRUPTED_RUN_ID> \
  --registry-path data/local_registry/company_registry.db \
  --backup-directory data/local_registry/backups \
  --export-directory data/local_registry/exports \
  --query-delay-seconds 5 \
  --max-runtime-minutes 240 \
  --max-consecutive-query-failures 3
```

`SUCCESS` and `PARTIAL` remain terminal. Inspect either without mutation:

```bash
.venv/bin/python local_release.py inspect \
  --run-id <TERMINAL_RUN_ID> \
  --registry-path data/local_registry/company_registry.db \
  --export-directory data/local_registry/exports
```

A PARTIAL continuation is a new, independently approved run with a unique run
ID, explicit query subset, global NEW budget, and per-query limit. Inspection
only proposes candidates; it never retries or creates the new run. Repeating a
query can encounter previously processed results, so campaign-level remaining
capacity cannot be inferred from the previous run's counters.

## Backup and preflight procedure

Before a separately approved launch:

1. Recompute protected registry and export hashes and compare them with the
   approved baseline.
2. Verify `PRAGMA user_version=8`, `PRAGMA integrity_check=ok`, and an empty
   `PRAGMA foreign_key_check` using read-only SQLite access.
3. Validate the approved query file without executing Maps, and resolve every
   malformed, duplicate, or `UNDECLARED` specification explicitly.
4. Confirm the run ID does not exist and no active writer lease is present.
5. Record the independently approved global and per-query NEW limits.
6. Confirm Chrome, a same-major ChromeDriver, disk space, and the selected
   headless/visible environment. A live browser/network check requires separate
   authorization.
7. Confirm the export destination. Do not delete, overwrite, or regenerate
   historical exports.
8. Use `local_release.py run`; its normal launch path creates and verifies a
   unique pre-run backup before starting the scraper. Do not create that launch
   backup during a read-only preflight.

The latest inspected official backup is
`data/local_registry/backups/registry_manual_20261102T074706131272Z.db`. It is a
valid schema-v8 backup with SHA-256
`df889f4a82cffc9a32f2c31069f3fcddc54ff6e644b3d2412697808b2ca45f90`,
`integrity_check=ok`, no foreign-key violations, and a matching verification
manifest. It is not presented as a byte-for-byte snapshot of the current active
registry; the approved launch must still create its own verified pre-run backup.

## Proposed command (do not execute)

The command intentionally omits `--visit-company-websites` and
`--suggested-ext`:

```bash
.venv/bin/python local_release.py run \
  --query-file <APPROVED_BATCH03_QUERY_FILE> \
  --max-new <APPROVED_GLOBAL_NEW_BUDGET> \
  --max-new-per-query <APPROVED_PER_QUERY_NEW_LIMIT> \
  --run-id <UNIQUE_BATCH03_RUN_ID> \
  --registry-path data/local_registry/company_registry.db \
  --backup-directory data/local_registry/backups \
  --export-directory data/local_registry/exports \
  --query-delay-seconds 5 \
  --max-runtime-minutes 240 \
  --max-consecutive-query-failures 3
```

Do not execute this template. Replace placeholders only with explicitly approved
values, rerun the offline preflight, and obtain separate Batch 03 approval.

## Phase 7 readiness checklist

| Check | Status | Evidence / action |
| --- | --- | --- |
| Active registry integrity | PASS | Schema 8; integrity `ok`; zero FK violations |
| Historical ledger preservation | PASS | 4 runs, 405 authoritative NEW, 3,558 assessments |
| Protected hashes | PASS | Matched the approved Phase 6 baseline after offline validation |
| Official backup integrity | PASS | Latest manual v8 backup and manifest verified read-only |
| Query-file validity | PENDING_OPERATOR_INPUT | No approved Batch 03 query file exists |
| Explicit query selection/geography | PENDING_OPERATOR_INPUT | Operator must approve exact records |
| Qualification policy | PASS | Wrapper fixes v4 confirmed-geography policy |
| Runtime configuration | PASS | 5 seconds / 240 minutes / 3 failures; one worker |
| Website enrichment | PASS | Proposed OFF; opt-in omitted |
| Global NEW budget | PENDING_OPERATOR_INPUT | Independent approved value required |
| Per-query NEW limit | PENDING_OPERATOR_INPUT | Explicit approved value required |
| Export destination | PASS | Existing writable local export directory |
| Run-ID uniqueness | PENDING_OPERATOR_INPUT | No proposed ID to check |
| Existing mutation lease | PASS | No RUNNING/FINALIZING run and no persisted lease |
| Chrome/driver/display prerequisites | PASS | Chrome 151, ChromeDriver 151, WSLg sockets valid |
| Browser session and Google connectivity | NOT_VERIFIED | Intentionally not exercised; no live scraping |
| Batch 03 launch approval | PENDING_OPERATOR_INPUT | Separate explicit approval required |

