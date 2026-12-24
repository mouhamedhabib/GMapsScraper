# Data contracts

## Identity and provenance

- A company may own many branches. Company and branch identities are stored and
  evaluated separately.
- Source-system/source-key/payload evidence identifies an observation; a later
  run may make a new decision about the same durable observation.
- Exact normalized evidence drives deterministic resolution. Shared domain
  evidence alone is insufficient to merge companies.
- Historical `LEGACY_UNKNOWN` origin and unknown first-seen values remain
  historical facts, not values to backfill speculatively.

## Registry lifecycle

- `company_registry/schema.py::SCHEMA_VERSION` is currently `11`. Writable
  schema-v8 compatibility remains for Maps; authorized Search discovery
  requires v9, registry-linked contact evidence requires v10, and the frozen
  manual Search/Website Verification path requires v11.
- Creation and migration are explicit operations. Runtime open validates an
  existing database and never silently upgrades it.
- Foreign keys and bounded SQLite waiting are required. Decision/entity/budget
  changes that belong together share an immediate transaction.
- An authoritative source run has one fenced writer lease. Only the owner may
  write decisions, query telemetry, or lifecycle changes.
- Search v9 stores one immutable non-secret configuration/metadata row,
  append-only START/RESUME/RECOVER authorization events, and immutable bounded
  classification evidence linked to a durable query result. Authorization
  documents remain protected external artifacts; only IDs, scope digests, and
  approval/policy references are persisted.
- Contact enrichment is a separate authorized lifecycle. Schema v10 stores an
  immutable input cohort and append-only company/discovery/enrichment-linked
  observations; enrichment outcomes never change discovery run status.

## Decisions and budgets

- Only a newly committed, non-review `NEW/CREATE_COMPANY` decision consumes the
  durable global NEW budget and, when configured, its query budget.
- KNOWN, UPDATED, duplicates, ambiguous/quarantined, and review-only outcomes
  do not consume NEW capacity.
- Ordered query index is durable query identity for authoritative Maps and
  company Search runs.
- Same-run retries are idempotent; later runs re-evaluate current evidence.

## Terminal states

- `SUCCESS` means required artifacts verified against committed SQLite state.
- `PARTIAL`, `FAILED`, and `INTERRUPTED` are not aliases for success.
- A target-achieved `PARTIAL` with verified exports and recoverable query
  failures is reported as completion with warnings; compatibility exit status
  remains non-zero.
- Search derives its terminal state from the durable ordered query ledger and
  persisted results/decisions. A process-local target cannot establish
  `SUCCESS`; non-success live CLI outcomes return non-zero.
- `SUCCESS`, `PARTIAL`, and `FAILED` are not resumed. Only an explicitly
  eligible `INTERRUPTED` run with no active writer may resume after exact
  configuration hash, ordered ledger, global/per-query budget, and query-state
  validation. An expired Search `RUNNING` row cannot resume directly; atomic
  orphan reconciliation must first convert stale work to `INTERRUPTED`. A
  `PARTIAL` continuation uses a new approved run ID, explicit query subset, and
  independently approved budgets.

## Export contracts

- Preview output cannot authorize publication.
- Required Maps discovery/employment/mission outputs are derived from committed
  SQLite decisions/assessments, staged safely, and committed by manifests.
- Required Search publication is the immutable
  `search-discovery-v1/<run-id>/` dataset: accepted companies, review candidates,
  run summary, then manifest. It is derived only from committed Search evidence
  and contains no synthetic Maps qualification artifacts.
- A manifest carries the information needed to validate hashes, row counts,
  provenance/order, policy, and projection consistency.
- Recovery never overwrites a differing historical dataset. Terminal recovery
  uses an explicit separate destination and preserves database terminal state.
- A Search run remains `FINALIZING` until its dataset verifies. Fenced recovery
  may finish that publication and derive its terminal state; terminal recovery
  is read-only with respect to run status.
- Unified exports deduplicate by authoritative `company_id`, not display name.
  Discovery-only selection preserves `unified-leads-v1`. Contact evidence is
  exported or combined only from explicit successful enrichment-run IDs;
  combined selection publishes `unified-leads-v2` and never queries an
  unscoped latest contact.

## Qualification

- Qualification assessments are immutable and policy-versioned.
- Employment and mission relevance/eligibility are independent.
- `ELIGIBLE`, `REVIEW`, and `EXCLUDED` are readiness classifications, not proof
  of hiring, active demand, contact ownership, consent, or deliverability.
- Review queues and email coverage reports do not promote evidence or alter
  identity and qualification outcomes.

## Sensitive data

Documentation may name schemas, fields, paths, and aggregate evidence. It must
not copy credentials, full company datasets, private contact data, registry
contents, or raw production logs.
