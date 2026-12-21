# Roadmap

| Order | Task | Status | Exit condition |
| --- | --- | --- | --- |
| 1 | GS-00 documentation restructuring | Complete | Canonical tracked docs, archive index, and validation report |
| 2 | ADR-01 Phase I / Option B direction | Accepted; application unchanged | Independent Maps/Search target architecture recorded; Maps remains protected |
| 3 | GS-01 Google Search technical audit | Pending operator approval | Evidence-backed audit and recommendation; no fixes |
| 4 | Google Search remediation and independent acceptance | Unapproved | Search satisfies separately defined production acceptance criteria under Phase I |
| 5 | ADR-01 Phase II / Option C hybrid design | Gated; not started | Search acceptance passed and a separate hybrid design task approved |
| 6 | Hybrid campaign implementation | Unapproved | Shared campaign budget and combined exports implemented without coupling source failures |

Google Maps remains the stabilized production baseline while Search is
investigated. Batch 03 Maps operation is a separate operator workflow with its
own unresolved inputs and launch approval; it is not implied by this roadmap.
See [ADR-01](DECISIONS.md#adr-01--independent-discovery-first-hybrid-later) for
the canonical architecture decision. Roadmap rows summarize gates and do not
duplicate or expand that decision.

Roadmap presence never grants execution authority. Update status only when the
task's evidence and approval gates are satisfied.
