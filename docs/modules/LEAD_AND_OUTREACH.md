# Lead and outreach preparation

## Purpose and status

This downstream area groups discovery rows into leads, enriches available
company/contact context, gates review, and prepares outreach queues/files. It
does not automatically send messages.

## Relevant source

- `utils/build_leads.py` — lead grouping and source provenance.
- `utils/company_enrichment.py`, `enrich_leads.py`,
  `enrich_missing_emails.py`, `enrich_search_emails.py` — enrichment paths.
- `utils/finalize_enrichment.py` — final preparation boundary.
- `utils/build_outreach.py`, `utils/build_outreach_queue.py` — review-aware
  outreach artifacts.
- `job_search/contact_*`, `application_*`, and related modules — job workflow
  decisions, not automatic external actions.

## Contracts and limitations

- Registry `company_id` is the authoritative deduplication key where available;
  legacy CSV grouping uses conservative exact evidence.
- Distinct Maps places must not merge merely through a shared domain.
- Search-only company discoveries do not inherently contain validated emails.
- Qualification/email states do not establish deliverability, consent, hiring,
  or demand.
- Generated CSVs and history are protected operational data. Tests use
  temporary inputs/outputs.

## Tests and documentation

Use the focused lead/enrichment/outreach tests under `tests/`, including
identity, persistence, enrichment quality/failure, review gating, and queue
tests. User-facing commands remain in [`../../README.md`](../../README.md).

