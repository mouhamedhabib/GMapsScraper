# Backlog

Items here are candidates, not approved work.

## Post-release Search candidates

The FINAL-01 scope freeze defers all of these items:

- Multi-page website verification.
- Contact-page discovery.
- Geographic evidence extraction improvements.
- Branch evidence classification improvements.
- Opaque Google redirect recovery.
- Directory filtering improvements.
- Acceptance-rate optimization.

These are unapproved enhancements, not release blockers. Before FINAL-03, only
a confirmed defect involving data integrity, incorrect acceptance, duplicate
persistence, or core operational failure may reopen implementation.

## Documentation gaps

- Recover an authoritative operator mapping for FIX-01 through FIX-06 if one
  exists outside the repository. Current docs preserve verified aggregate
  outcomes only.
- Decide whether ignored `codex.md`/`context/` history should eventually be
  removed or externally archived; they are currently retained and noncanonical.
- Add a current, approved Batch 03 record only after operator inputs exist.

## Operational candidates

- Batch 03 Maps query/run/budget approval and fresh preflight.
- FINAL-02 bounded, read-only production-registry readiness inspection.
- FINAL-03 operational release, only after successful FINAL-02 evidence and
  separate explicit approval.

Each operational item requires a separate explicit approval and must not be
combined with remediation design implicitly.
