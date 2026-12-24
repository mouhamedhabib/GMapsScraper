# Company Registry module

## Purpose and status

`company_registry/` is the shared SQLite identity, lifecycle, qualification,
and registry-derived publication layer. Current source declares schema version
11 while retaining writable schema-v8 compatibility for Maps. It is stabilized
for the guarded Maps path. GS02-IMP-02 composes its v8-compatible
lease, lifecycle, and identity primitives in the independent Search coordinator.
GS02-IMP-03 also reuses its v8 query ledger, result telemetry, and query-decision
links. GS02-IMP-04 derives and applies Search terminal states from that durable
evidence through the existing fenced lifecycle. GS02-IMP-05 makes the existing
v8 global/per-query budget transaction the sole Search acceptance authority.
GS02-IMP-06 composes exact interrupted-run resume with a Search-only atomic
orphan reconciler while preserving Maps resume defaults. GS02-IMP-07 adds v9
immutable Search metadata and result-classification tables, append-only
authorization events, and transactional recording hooks. Search-specific
publication/recovery is implemented, and guarded Maps/Search release parents
now share a registry-derived OS lock. Schema v10 contact evidence and schema
v11 Website Verification are implemented; runtime opening never migrates.

## Core interfaces

- Models: `models.py` (`IdentityObservation`, `Resolution`, classifications).
- Schema/lifecycle: `schema.py`, `storage.py`, `run_lifecycle.py`, `run_lease.py`.
- Resolution: `normalization.py`, `resolver.py`, `repository.py`, `service.py`.
- Source adapters: `maps_authoritative.py`, `search_authoritative.py`,
  `search_run_recovery.py`, `search_run_metadata.py`, `discovery_adapter.py`.
- Release serialization: `production_lock.py`.
- Qualification: `qualification.py` and immutable assessments.
- Publication: `exports.py`, `export_recovery.py`, `unified_export.py`.
- Read-only reporting: `email_reporting.py`, `query_observability.py`,
  `partial_inspection.py`.
- Historical ingestion: `historical_import.py`.

See [`../core/DATA_CONTRACTS.md`](../core/DATA_CONTRACTS.md) for the canonical
contract and [`../core/CODE_MAP.md`](../core/CODE_MAP.md) for symbols.

## Dependencies and consumers

Maps and company Search may write through source-specific authoritative
sessions. Local release, qualification/export tools, unified export, and
reporting consume registry state. Legacy CSV readers remain separate consumers.
External consumers outside this repository are not assumed compatible.

## Operational commands

`python -m company_registry.storage` exposes explicit initialization/migration.
Specialized modules expose reporting/export CLIs. These commands can mutate or
publish state and require task-specific approval and caller-selected isolated
paths. Runtime code must use validating open functions, not implicit migration.

## Tests

Registry tests are primarily `tests/test_company_registry_*.py` plus Maps/Search
authoritative integration, terminal recovery, and partial-inspection tests.
Database tests must use temporary copies or temporary new registries.

## Known limitations

- Historical schemas expose only the read-only compatibility explicitly coded;
  unavailable historical counters must remain unavailable.
- Maps may continue writable operation on validated schema v8. Search
  authorization metadata is v9-only, and runtime never migrates either schema.
- Exact deterministic policy intentionally favors review/false splits over
  unsafe merges in ambiguous cases.
- SQLite writer concurrency is deliberately bounded. Source run leases fence
  individual writers, while guarded Maps/Search release parents serialize by
  resolved registry path; neither contract proves arbitrary direct concurrent
  writers safe.
- Registry evidence and qualification do not prove contact permission,
  deliverability, hiring, or market demand.
