# Backlog

Items here are candidates, not approved work.

## Google Search candidates

- Design truthful run/query outcomes, heartbeat ownership, durable registry
  budgets, and separate Search query configuration.
- Define Search-specific verified publication, backup/recovery, and provider
  authorization contracts without changing the Maps release path.
- Define registry-linked, source-neutral contact-enrichment evidence.
- Build a frozen extraction-quality corpus and independent acceptance matrix.

These are now decomposed into stable, unapproved tasks in the
[GS-02 design](GS-02_REMEDIATION_DESIGN.md). That design is the sole source for
task dependencies, acceptance criteria, and rollback contracts; GS-01 remains
the defect-evidence source.

## Documentation gaps

- Recover an authoritative operator mapping for FIX-01 through FIX-06 if one
  exists outside the repository. Current docs preserve verified aggregate
  outcomes only.
- Reconcile user-facing README Search examples only with an approved
  remediation/documentation task.
- Decide whether ignored `codex.md`/`context/` history should eventually be
  removed or externally archived; they are currently retained and noncanonical.
- Add a current, approved Batch 03 record only after operator inputs exist.

## Operational candidates

- Batch 03 Maps query/run/budget approval and fresh preflight.
- Any live browser/network validation.
- Any registry migration, production activation, or external-consumer change.

Each operational item requires a separate explicit approval and must not be
combined with remediation design implicitly.
