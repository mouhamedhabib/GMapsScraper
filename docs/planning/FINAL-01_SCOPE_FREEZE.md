# FINAL-01 scope freeze

## Decision

FINAL-01 is complete on 2026-12-24. The existing implementation is frozen for
release validation. MI-01 through MI-06 infrastructure and the OP-01
operational pilot are complete; OP-02 produced investigation findings only.
This decision does not declare production readiness or authorize FINAL-02 or
FINAL-03 operations.

Further implementation is permitted before release only for a confirmed
release-blocking defect involving data integrity, incorrect acceptance,
duplicate persistence, or core operational failure. All other changes require
post-release prioritization and separate approval.

## Completed foundation

MI-01 through MI-06 delivered the inspect-first saved-HTML import, exact
configuration and authorization binding, schema-v11 registry integration,
provenance-aware Website Verification V3, transactional budgets, manifest-last
publication, operator-identity support, and repeat-run deduplication. The
canonical implementation and validation record is
[`MI-06_FINAL_CLOSURE.md`](MI-06_FINAL_CLOSURE.md).

The previously completed full regression remains **1,093 passing tests**. It
was not rerun during FINAL-01 and must not be reported as new FINAL-01 evidence.

## OP-01 operational pilot record

The approved query was `entreprise informatique Monastir Tunisie`. The pilot
produced these verified results:

- 9 extracted results: 1 automatic acceptance (Iminfo), 8 review candidates,
  and 0 rejects.
- No operator identity was supplied.
- The schema-v11 registry passed SQLite integrity checking and had 0 foreign-key
  violations.
- All 3 published artifact SHA-256 checks passed.
- Exactly one company and one valid Monastir branch were persisted.
- Questionable Tunis branch evidence was not persisted as a branch.

These results close the bounded OP-01 pilot. They do not by themselves prove
general acceptance quality or production-registry readiness.

## OP-02 findings and deferred work

OP-02 identified improvement opportunities rather than a confirmed release
blocker. The following are frozen into the post-release backlog:

- multi-page website verification and contact-page discovery;
- geographic evidence extraction and branch evidence classification;
- opaque Google redirect recovery and directory filtering; and
- acceptance-rate optimization.

The conservative review routing and refusal to persist questionable branch
evidence are retained for release. No OP-02 implementation is approved.

## Release blockers

No release-blocking defect is confirmed by FINAL-01 evidence. FINAL-02 remains
a required validation gate, not a claim that a blocker exists. Any new finding
must meet one of the four frozen blocker categories before implementation can
be considered.

## Known limitations

- Manual import accepts one saved result page and one exact query per run.
- Website verification is bounded to supplied evidence; it does not discover
  or traverse additional pages.
- Geography and branch evidence can remain inconclusive and route to review.
- Opaque redirects and directory-like results are not comprehensively recovered
  or filtered.
- The measured 1-of-9 acceptance rate is pilot-specific and is not a release
  target.
- The system prepares reviewable lead artifacts and does not send outreach.

## FINAL-02 bounded validation checklist

FINAL-02 requires separate explicit approval and must remain read-only unless a
new release-blocking defect is confirmed.

1. Confirm the release candidate contains only the intended frozen code and
   documentation, and record the exact revision and worktree state.
2. Inspect the intended production registry read-only: confirm schema v11,
   SQLite integrity, zero foreign-key violations, and no conflicting active
   writer, lease, or finalization state.
3. Re-verify the OP-01 manifest and all 3 artifact hashes against registry
   evidence; confirm counts of 1 accepted, 8 review, and 0 rejected.
4. Confirm exactly one company and its valid Monastir branch are present, the
   questionable Tunis evidence is not a persisted branch, and no duplicate
   company or branch was created.
5. Run only bounded, release-critical offline checks justified by the release
   candidate. Do not relabel the historical 1,093-test regression as current.
6. Record any release blocker against the four frozen blocker categories. If
   none exists, request separate approval for FINAL-03; do not scrape, migrate,
   mutate production, publish replacements, or release during FINAL-02.

## Release sequence

- **FINAL-01:** complete — documentation and strict scope freeze.
- **FINAL-02:** pending explicit approval — bounded release validation and
  production-registry readiness inspection.
- **FINAL-03:** pending explicit approval and successful FINAL-02 — operational
  release.
