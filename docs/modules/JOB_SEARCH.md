# Job Search module

## Purpose and status

`job_search/` discovers individual job pages, stores job/provenance/workflow
state in its own SQLite database, completes and filters evidence, prioritizes
review, and produces daily workflow reports/CSVs. It is distinct from Google
Search company discovery and from the company registry.

## Relevant source and interfaces

- `job_search/discovery.py` — query planning, Google result discovery, provider
  classification, persistence, and CLI.
- `job_search/schema.py`, `storage.py` — job database.
- `job_search/daily_workflow.py` — orchestration, run membership, reports, and
  CLI (`run_workflow()`, `build_report()`).
- `job_search/providers.py`, `completion.py`, `filtering.py`,
  `review_priority.py` — provider and decision pipeline.
- Application/contact/employer/relationship modules are downstream workflow
  components, not automatic application or outreach senders.

The default job query file is `google_queries.txt`; Maps/company discovery uses
separate query inputs.

## Dependencies and outputs

Google result pages, job provider pages, Selenium/HTTP helpers, and a separate
SQLite database (default `data/job_search.db`). Reports are written under
`data/reports/`; run CSVs are written under `CSV_FILES/exports/` by configured
workflows. These generated paths are protected from incidental tests/edits.

## Tests and commands

Use `tests/test_job_search.py` and focused job feature tests. The README contains
user-facing dry-run and workflow examples. Network/browser execution requires
explicit approval; prefer dry-run/read-only reporting for diagnostics.

## Known limitations

Search recency is best-effort, provider coverage is finite, and Google
verification/network behavior can interrupt discovery. Review priority is
triage metadata, not a hiring or suitability guarantee. GS-01 concerns company
Search unless an approved scope explicitly includes this separate subsystem.

