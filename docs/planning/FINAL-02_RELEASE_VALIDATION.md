# FINAL-02 release validation

## Decision

**NO-GO — confirmed release blockers.**

FINAL-02 completed read-only validation on 2026-12-24. The OP-01 pilot is
internally valid, but the designated operational registry is schema v8 rather
than the schema v11 required by the frozen manual Search and Website
Verification path. It also contains one stale `RUNNING` Maps run with an
expired lease. FINAL-03 is not approved.

## Repository state

- Git revision: `c293c98fbfc2d3f1553f9cbfba70e3fe0cc6eae5`.
- The worktree contained the ten pending FINAL-01 documentation paths only;
  there were no application, test, configuration, or data changes.
- `git diff --check` passed.
- The historical full regression remains 1,093 passing tests. It was not rerun
  or represented as FINAL-02 evidence.

## Production registry readiness

Tracked guarded-release defaults in `local_release.py` and `search_release.py`,
plus `LOCAL_USAGE.md`, designate:

`/home/wsl/GitHub/GMapsScraper/data/local_registry/company_registry.db`

The guarded local workflow explicitly refuses the separate protected
`data/company_registry.db` path, so it was not substituted or guessed as the
operational target.

All database checks used read-only SQLite access. The registry SHA-256 remained
`1c989786705ef00e1520ff0d757f9a998db0ccda47aa28d90ee0c02cb47bf977`
before and after inspection.

| Check | Result |
| --- | --- |
| Schema | v8 |
| Current source schema | v11 |
| Runtime compatibility | PASS for existing Maps-compatible v8 access; FAIL for schema-v11 manual Search/Website Verification |
| SQLite integrity | `ok` |
| Foreign-key violations | 0 |
| Companies | 7,122 |
| Branches | 8,591 |
| Active unexpired writer leases | 0 |
| `FINALIZING` runs | 0 |
| Production release lock/process | No lock file and no process holding the registry was found |
| Authoritative Place IDs claimed by multiple branches | 0 |
| Duplicate identity rows within one company or branch | 0 |

Schema v8 is accepted by the current read-only and Maps compatibility layer,
but it lacks all eight schema-v9 through schema-v11 metadata, contact, and
Website Verification tables. `manual_search_import.py` and the Website
Verification coordinator explicitly require schema v11.

One unresolved run remains:

- `batch04_deep_20261103_001` is `RUNNING` with an expired lease from
  2026-11-03; no lease is currently active.
- Its query ledger contains 27 `PENDING`, 1 `RUNNING`, and 2 `SEARCH_TIMEOUT`
  entries, with 0 committed decisions.

Shared names, website domains, and email domains can occur across companies and
are deliberately non-authoritative alone. No duplicate authoritative branch
Place ID or duplicate stored identity row was found.

## OP-01 pilot verification

Registry:
`/tmp/search-pilot-001/registry-v11.db`

Dataset:
`/tmp/search-pilot-001/exports/search-discovery-v1/manual-monastir-pilot-001/`

The repository `verify_search_dataset()` verifier passed byte-for-byte against
the schema-v11 registry with terminal status `SUCCESS`, 1 accepted row, and 8
review rows. Durable query outcomes contained 1 `NEW`, 8 `REVIEW`, and 0
`REJECTED` results.

| Artifact | Verified SHA-256 |
| --- | --- |
| `accepted_companies.csv` | `3773b1de0edfccb6b596688f5a6c8666b49cb897a9d024a95d153f2232a44fde` |
| `review_candidates.csv` | `e53260351a82c3f56967499b7f6f601b283570f14478b692d9aac0f2258c09c2` |
| `run_summary.json` | `73bbade93db070298da959804b407d9a5df215c742b6177bfdca294eb4c7515c` |

The pilot registry returned `ok` integrity, 0 foreign-key violations, 1 company,
and 1 branch. The company is Iminfo and its sole branch has the verified
Monastir address. Tunis-related text remains evidence only; there is no second
or non-Monastir persisted branch. Duplicate company identity rows, branch
identity rows, cross-company identities, cross-branch identities, and
multi-branch Place ID claims were all 0.

The pilot registry SHA-256 remained
`94bc7d97bc7757a8c8c3ececc6135e7f91c8f9c4b12e0e2566bf93d7473a0cd1`
before and after inspection.

## Release-critical checks

The targeted checks were the current application read-only schema validator,
SQLite integrity and foreign-key checks, lifecycle/identity queries, the
registry-derived Search dataset verifier, and independent artifact hashing.
No unit or full-regression suite was justified by the documentation-only
worktree changes or needed to establish the two operational blockers.

## Minimum corrective action

No action below is authorized by FINAL-02.

1. Under separate maintenance approval, keep all writers stopped and create a
   verified SQLite online backup of the schema-v8 operational registry. Retain
   its verification record and SHA-256.
2. Resolve `batch04_deep_20261103_001` through an approved, run-specific
   lifecycle procedure. Do not edit status or lease fields manually. Release
   validation must then show no `RUNNING`/`FINALIZING` orphan and no active
   lease.
3. Test the explicit v8-to-v11 migration on an isolated copy of the verified
   backup. Require schema v11, `integrity_check = ok`, zero foreign-key
   violations, unchanged company/branch counts and identities, and successful
   read-only application validation.
4. Only after that evidence and separate approval, take a fresh verified
   pre-migration backup, run the explicit migration against the operational
   registry, repeat every validation check, and create a verified post-migration
   backup. Do not run discovery or publish replacement exports during migration.

After both blockers are cleared, repeat only the bounded FINAL-02 readiness
checks. FINAL-03 still requires separate explicit approval.
