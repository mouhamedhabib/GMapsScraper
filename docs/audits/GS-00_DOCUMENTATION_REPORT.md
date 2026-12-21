# GS-00 documentation restructuring report

## Outcome

GS-00 is complete. Documentation now has a tracked progressive-disclosure entry
point, canonical core/module/task/workflow pages, and an index for all retained
historical reports. No application source, tests, query files, registries,
datasets, exports, dependencies, credentials, commits, or live services were
changed.

## Problems discovered

- No tracked `AGENTS.md` existed. The only agent entry point and six context
  files were gitignored.
- The ignored progress tracker was about 60 KB and mixed session resume,
  accepted history, current state, safety, blockers, and future work.
- Current architecture/status facts were duplicated across README, local usage,
  ignored context, and phase reports. Several active-looking statements still
  described schema v4 or v6 while current Maps code declares schema v8.
- Forty tracked historical reports lived beside active registry code or under
  phase directories, and three ignored generated evidence reports lived under
  protected data paths, without one archive index.
- Maps and both Google Search subsystems were easy to conflate. Older Search
  documentation could be misread as current Maps-parity evidence.
- Operational commands were not consistently separated from approval.
- The repository-wide `core` ignore rule also ignored the required `docs/core/`
  directory until a narrow exception was added.

## Inventory and footprint

The initial inventory used filenames, byte/line/word counts, headings, and
references before selectively opening current-status and architecture content.

| Measure | Before | After |
| --- | ---: | ---: |
| Markdown documents (including ignored local/generated context) | 52 | 73 |
| Total Markdown bytes | 446,690 | 512,331 |
| Total Markdown words | 55,932 | 63,837 |
| Estimated total documentation tokens | about 74,400 | about 84,905 |
| Mandatory startup words | 7,927 minimum | 865 |
| Estimated mandatory startup tokens | about 10,540 minimum | about 1,150 |

Token figures are estimates, not measured model usage. The estimate uses
approximately 1.33 tokens per whitespace-delimited Markdown word. The previous
minimum is `codex.md` plus the mandatory full progress tracker, before relevant
architecture/code-map sections. The new minimum is `AGENTS.md`, `docs/INDEX.md`,
and `docs/planning/CURRENT_TASK.md`. This is an estimated 89% reduction in
mandatory startup context.

The total corpus grows because historical evidence is preserved and new
navigation exists; progressive disclosure removes the need to load that corpus
at startup.

## Previous and new trees

Previous documentation shape:

```text
README.md
LOCAL_USAGE.md
codex.md                         # ignored entry point
context/                         # 6 ignored, overlapping context files
company_registry/PHASE_*.md      # 31 reports beside source
docs/phase6/*.md                 # 8 reports/runbooks
docs/phase7/*.md                 # 1 preflight
```

New canonical shape (historical files remain in place):

```text
AGENTS.md
docs/
  INDEX.md
  core/                          # project, architecture, code, contracts, invariants
  modules/                       # Maps, Search, registry, jobs, lead/outreach
  planning/                      # current task, roadmap, backlog, decisions
  workflows/                     # agent, testing, release
  archive/INDEX.md               # 40 tracked + 3 protected generated records
  audits/GS-00_DOCUMENTATION_REPORT.md
  phase6/                        # retained historical evidence
  phase7/                        # retained preflight evidence
company_registry/PHASE_*.md      # retained historical evidence
```

No historical document was moved or deleted.

## Files created and modified

Created:

- `AGENTS.md`
- `docs/INDEX.md`
- five documents under `docs/core/`
- five documents under `docs/modules/`
- four documents under `docs/planning/`
- three documents under `docs/workflows/`
- `docs/archive/INDEX.md`
- this report

Modified:

- `README.md` — canonical documentation navigation and schema/Search caveat.
- `LOCAL_USAGE.md` — approval warning and current schema-v8 wording.
- `.gitignore` — narrow exceptions so `docs/core/*.md` is trackable.
- ignored local `codex.md` — noncanonical redirect; retained as local history.

Moved or deleted: none.

## Canonical sources of truth

| Subject | Canonical source |
| --- | --- |
| Agent instructions/safety | `AGENTS.md` |
| Navigation | `docs/INDEX.md` |
| Current/next task | `docs/planning/CURRENT_TASK.md` |
| Module status and limitations | Relevant `docs/modules/*.md` page |
| Cross-module architecture | `docs/core/ARCHITECTURE.md` |
| Data behavior | `docs/core/DATA_CONTRACTS.md` |
| Non-negotiable rules | `docs/core/INVARIANTS.md` |
| Durable choices | `docs/planning/DECISIONS.md` |
| Historical evidence/test claims | Original report via `docs/archive/INDEX.md` |
| Executable truth | Current source and focused tests |

## Historical preservation

All 40 tracked phase/audit/runbook documents and three ignored generated
Markdown evidence reports remain at their original paths and are indexed with
original title, phase, summary, relevance, and location. The ignored `context/`
tree and `codex.md` are retained; they are explicitly noncanonical because they
contain stale/duplicated status.

## Mandatory reading sequence

1. `AGENTS.md`
2. `docs/INDEX.md`
3. `docs/planning/CURRENT_TASK.md`
4. one relevant module page
5. only named source files and focused tests
6. historical reports only for a specific evidence need

## Validation

| Check | Result |
| --- | --- |
| Local Markdown links across the documentation corpus | PASS; zero broken targets |
| Named source/test paths and key symbols in the new navigation set | PASS |
| Active schema/status wording | PASS; schema-v4 Search references are explicitly marked pending GS-01, not presented as current registry truth |
| Historical report accessibility | PASS; 40 tracked and 3 protected generated reports indexed in place |
| Duplicate/contradictory active instructions | PASS; tracked canonical ownership is explicit and ignored legacy context is marked noncanonical |
| Secret/sensitive-data review | PASS; no credentials or company-record payloads added |
| Trailing whitespace and `git diff --check` | PASS |
| Complete change-list review | PASS; documentation plus the narrow `docs/core/` ignore exception only |

The Python test suite is not required for this documentation-only task and was
not run. No live request, registry read/write, or production-data inspection was
performed.

## Remaining gaps

- GS-01 must determine current company Search behavior and reconcile schema-v4
  Search-era docs with schema-v8 registry/Maps code.
- The repository does not contain a reliable per-identifier narrative mapping
  FIX-01 through FIX-06; current Maps docs preserve their verified aggregate
  outcomes without inventing a mapping.
- Batch 03 still lacks operator-approved queries, run ID, global budget,
  per-query limit, and launch approval.
- Ignored legacy context remains on disk. It is preserved but should not be
  loaded as current instruction.

## Exact next task and recommendation

Exact next task: **GS-01 — Google Search Technical Audit**, an offline/read-only,
documentation-only audit first, with no fixes or live requests.

Recommendation: **GO for GS-01 after explicit operator approval**. Documentation
and scope boundaries are ready; this is not approval to execute GS-01 now.
