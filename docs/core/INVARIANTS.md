# Invariants

Every implementation, audit recommendation, test, and operational action must
preserve these rules.

1. One company may have many branches; a branch is not automatically a new
   company or outreach target.
2. Shared domain evidence alone never proves company identity.
3. Preserve historical provenance, `LEGACY_UNKNOWN` origins, and genuinely
   unknown first-seen values.
4. Runtime registry open never creates or silently migrates a database.
5. Same-run retries are idempotent; later runs re-evaluate current evidence.
6. Authoritative decisions, applicable budget increments, and entity changes
   commit atomically and fail closed.
7. Preview, review-required, ambiguous, and quarantined results never authorize
   automatic new-company exports or outreach.
8. SQLite is authoritative for registry decisions and budgets; published files
   must be verifiable projections.
9. An authoritative source writer lease is exclusive and fenced.
   Resume/recovery must validate owner, configuration, and lifecycle state.
   Guarded Maps and Search release parents targeting the same resolved registry
   must also hold the shared release lock across backup, execution, verification,
   and successful post-run backup.
10. Global and per-query NEW budgets count only qualifying newly committed
    decisions and cannot be reconstructed from process memory.
11. Qualification never rewrites identity. Employment and mission decisions
    remain separate and policy-versioned.
12. A required source export is complete only after manifest-last publication
    and SQLite projection verification. Search publishes its own dataset and
    never fabricates Maps qualification artifacts.
13. Status is truthful. `PARTIAL` may be a verified completion with warnings,
    but it does not become `SUCCESS` and cannot be resumed. Only an eligible
    `INTERRUPTED` run can resume with exact configuration. Search must reconcile
    an expired `RUNNING` orphan to `INTERRUPTED` before resume.
14. Backup claims require SQLite-level verification; file existence alone is
    insufficient.
15. Production/shadow/local registries, historical datasets, backups, exports,
    manifests, credentials, and live services remain protected unless a task
    explicitly authorizes a precise operation.
16. Passive shadow failure must not affect legacy acceptance. Authoritative
    failure must stop acceptance.
17. Reports distinguish durable measurements, historical unavailable values,
    and hypotheses; missing evidence is never fabricated as zero.
18. The project prepares outreach artifacts but never sends outreach
    automatically.
