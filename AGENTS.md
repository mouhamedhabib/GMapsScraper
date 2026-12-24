# GMapsScraper agent entry point

## Purpose

This Python project discovers companies and jobs through Google Maps and Google
Search, resolves company/branch identity, and produces reviewable lead artifacts.
Google Maps is the stabilized production pipeline. Google Search has an audited
NO-GO status, a remediation design, an offline defect/compatibility baseline,
an exact query/configuration model, and a Search-owned coordinator.
Its durable Search query ledger, typed outcomes, transactional budgets,
eligible resume, orphan reconciliation, schema-v9 audit evidence, and
fail-closed provider authorization gate are also wired. Search now owns an
explicit local Chrome/ChromeDriver preflight and isolated browser lifecycle.
Fresh authorized runs use the versioned official-site classifier with immutable
evidence and explicit ACCEPT/REVIEW/REJECT routing.
Search completion now publishes a Search-owned, manifest-last verified dataset;
fenced `FINALIZING` recovery and read-only terminal export recovery rebuild it
from durable registry evidence.
Guarded Maps and Search release parents share one registry-derived production
lock; Search release additionally requires schema v9, exact authorization,
browser readiness, verified backups, and verified publication.
Schema-v10 contacts and combined exports require explicit successful enrichment
run selection; the full independent offline acceptance suite passes.
The project does not send outreach automatically.

## Mandatory reading order

1. Read this file.
2. Read [`docs/INDEX.md`](docs/INDEX.md).
3. Read [`docs/planning/CURRENT_TASK.md`](docs/planning/CURRENT_TASK.md).
4. Open only the relevant module page from `docs/modules/`.
5. Inspect only the source files and focused tests named there.
6. Use [`docs/archive/INDEX.md`](docs/archive/INDEX.md) only when historical
   evidence is needed.

Do not read every phase report, source file, or ignored local context file at
startup. `codex.md` and `context/` are legacy, gitignored context; the tracked
documents linked above are canonical when they disagree.

## Current task and navigation

FINAL-02 is complete with **NO-GO**. The OP-01 pilot evidence passed, but the
designated operational registry is schema v8 and has one stale `RUNNING` run.
The FINAL-01 scope freeze remains active. Corrective maintenance and renewed
bounded validation require explicit approval; FINAL-03 is not approved. See
[`docs/planning/FINAL-02_RELEASE_VALIDATION.md`](docs/planning/FINAL-02_RELEASE_VALIDATION.md).

- Project facts and boundaries: [`docs/core/PROJECT_CONTEXT.md`](docs/core/PROJECT_CONTEXT.md)
- Architecture and data flow: [`docs/core/ARCHITECTURE.md`](docs/core/ARCHITECTURE.md)
- Source navigation: [`docs/core/CODE_MAP.md`](docs/core/CODE_MAP.md)
- Data contracts: [`docs/core/DATA_CONTRACTS.md`](docs/core/DATA_CONTRACTS.md)
- Non-negotiable rules: [`docs/core/INVARIANTS.md`](docs/core/INVARIANTS.md)
- Work protocol: [`docs/workflows/AGENT_WORKFLOW.md`](docs/workflows/AGENT_WORKFLOW.md)

## Operational safety

- Treat `data/company_registry.db`, protected shadows, `data/local_registry/`,
  historical datasets, backups, exports, and manifests as protected resources.
- Never scrape, open a live browser, send network requests, migrate a registry,
  publish/replace exports, change credentials, or send outreach without explicit
  task-specific approval.
- Tests that write must use temporary, isolated databases and directories.
- Runtime registry opening must not create or silently migrate a database.
- Preserve company/branch separation, provenance, idempotency, durable budgets,
  writer fencing, fail-closed authoritative behavior, and manifest-last exports.
- Do not resume `SUCCESS`, `PARTIAL`, or `FAILED`. Only an explicitly eligible
  `INTERRUPTED` run may resume with its exact configuration. A `PARTIAL`
  continuation is a separately approved run with a new ID and explicit inputs.
- Preserve unrelated worktree changes. Do not commit or push unless requested.

## Testing and approval boundaries

Follow **READ → PLAN → APPROVAL → IMPLEMENT → TEST → DOCUMENT → REPORT**.
Audits and planning tasks require approval before implementation. Start with
focused offline tests; use the full offline suite only when risk justifies it.
Live checks, production mutations, migrations, and releases always require
separate explicit approval. See [`docs/workflows/TESTING.md`](docs/workflows/TESTING.md)
and [`docs/workflows/RELEASE.md`](docs/workflows/RELEASE.md).

## Documentation maintenance

- Keep one canonical location per fact; link instead of copying narratives.
- Update only the current task, relevant module status, roadmap, decisions (when
  a durable choice changes), test evidence, and remaining risks.
- Mark facts, decisions, hypotheses, and unknowns distinctly. Never invent
  implementation status.
- Keep historical phase reports unchanged and reachable through the archive.
- Avoid stale line-number links, full logs, copied source blocks, secrets, and
  sensitive company data.
