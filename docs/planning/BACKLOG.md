# Backlog

Items here are candidates, not approved work.

## Google Search candidates

- Audit company Search legacy, shadow, canary, and authoritative mode behavior.
- Verify current schema-v8 compatibility and identify stale schema-v4 docs.
- Compare Search lifecycle, durable budget, lease, partial, backup, export, and
  recovery behavior with Maps without assuming parity.
- Assess result filtering, pagination, verification, timeout, checkpoint, and
  atomic-output failure paths.
- Map direct and indirect Search tests and identify missing coverage.

These form GS-01 audit questions; remediation remains a later approval.

## Documentation gaps

- Recover an authoritative operator mapping for FIX-01 through FIX-06 if one
  exists outside the repository. Current docs preserve verified aggregate
  outcomes only.
- Reconcile user-facing README Search examples after GS-01 determines the
  supported current contract.
- Decide whether ignored `codex.md`/`context/` history should eventually be
  removed or externally archived; they are currently retained and noncanonical.
- Add a current, approved Batch 03 record only after operator inputs exist.

## Operational candidates

- Batch 03 Maps query/run/budget approval and fresh preflight.
- Any live browser/network validation.
- Any registry migration, production activation, or external-consumer change.

Each operational item requires a separate explicit approval and must not be
combined with GS-01 implicitly.

