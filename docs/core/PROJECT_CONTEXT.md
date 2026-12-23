# Project context

## Purpose

GMapsScraper discovers companies and jobs, preserves discovery provenance,
resolves company and branch identity, qualifies Maps companies for separate
employment and mission purposes, and produces reviewable files. Collection,
identity resolution, qualification, publication, and outreach preparation are
separate boundaries. The repository does not automatically send outreach.

## Current state

- **Google Maps:** stabilized production pipeline with an independent local
  schema-v8 registry, offline regression coverage, isolated live-canary history,
  durable run/query controls, backup checks, and verified exports. Stabilized
  does not mean defect-free; see the module limitations.
- **Google Search company discovery:** implemented in legacy, shadow, and
  opt-in authoritative forms. GS-01 found it is NO-GO for independent
  production acceptance; GS-02 documents the remediation design and IMP-00
  freezes the offline compatibility/defect baseline. IMP-01 adds the separate
  query parser/default and exact configuration identity; IMP-02 adds the
  Search-owned coordinator and writer-lease heartbeat over schema-v8 primitives;
  IMP-03 adds the durable query/result ledger and typed query outcomes; IMP-04
  derives truthful terminal run states and non-zero incomplete/failure exits;
  IMP-05 makes schema-v8 global/per-query budgets authoritative; IMP-06 adds
  eligible exact-configuration resume and atomic orphan reconciliation;
  IMP-07 adds schema-v9 audit evidence and the provider authorization gate;
  IMP-08 adds explicit local Chrome/ChromeDriver readiness and an isolated,
  bounded Search browser lifecycle; IMP-09 adds versioned official-site
  classification, immutable evidence, and explicit review/reject routing;
  IMP-10 adds Search-owned verified publication plus `FINALIZING` and terminal
  export recovery; IMP-11 adds guarded Search release/verified backups and one
  registry-derived release lock shared with the Maps wrapper.
- **Company Registry:** shared SQLite identity and evidence layer. Current code
  declares schema version 9, keeps schema 8 writable-compatible for Maps, and
  supports historical schema 6/7 read-only where explicitly implemented.
- **Job Search:** separate Google Search path with its own SQLite state and
  workflow. It must not be conflated with company discovery.
- **Next work:** proposed GS02-IMP-12 schema-v10 contact-enrichment provenance,
  pending explicit operator approval. There is no approved implementation task.

## Main boundaries

| Boundary | Authority |
| --- | --- |
| Maps collection | `maps.py`, `utils/google_maps_scraper.py` |
| Maps controlled release | `local_release.py` |
| Company Search discovery | `utils/google_search_discovery.py` |
| Company Search controlled release | `search_release.py` |
| Job Search discovery | `job_search/discovery.py` |
| Company identity and runs | `company_registry/` SQLite services |
| Maps qualification | `company_registry/qualification.py` |
| Registry-derived publication | `company_registry/exports.py`, `search_exports.py`, and specialized exporters |
| Lead/outreach preparation | `utils/build_leads.py`, `utils/build_outreach*.py` |

## Terms

- **Company:** the root identity. It may own multiple branches.
- **Branch:** a place/location belonging to a company; a new branch is not
  automatically a new-company lead.
- **Observation:** immutable source evidence with a stable source key/payload.
- **Decision:** the run-specific resolution of an observation.
- **Authoritative mode:** SQLite decisions control acceptance and exports;
  failures must fail closed.
- **Legacy mode:** earlier CSV-oriented behavior retained for compatibility.
- **Protected resources:** production/shadow/local registries, historical
  datasets, backups, exports, manifests, credentials, and live services.

## Sources of truth

| Fact | Canonical location |
| --- | --- |
| Agent rules and reading order | `AGENTS.md` |
| Current/next task | `docs/planning/CURRENT_TASK.md` |
| Current module status | Relevant file in `docs/modules/` |
| Architecture and cross-module flow | `docs/core/ARCHITECTURE.md` |
| Non-negotiable behavior | `docs/core/INVARIANTS.md` |
| Durable project decisions | `docs/planning/DECISIONS.md` |
| Historical claims/test evidence | Original report indexed by `docs/archive/INDEX.md` |
| Runtime behavior | Source and focused tests; docs summarize but do not override code |

The gitignored `codex.md` and `context/` tree are retained local history, not
canonical active instructions.
