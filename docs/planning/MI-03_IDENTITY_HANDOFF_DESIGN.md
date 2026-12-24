# MI-03 provenance-aware identity handoff

## Status and scope

This document freezes the MI-03 identity policy before implementation. The
task is bounded to the shared Website Verification boundary used by automated
Search and manual saved-HTML import. It does not change the shared resolver,
Google Maps, qualification, contacts, geography inference, or live behavior.

The confirmed defect is that the coordinator treats the raw Google Search
result title as an authoritative expected company name and later passes that
same title to the resolver. Search titles are provider-supplied discovery
evidence, not asserted company identity.

## Typed candidate identity contract

Every candidate identity has four required bounded fields:

- `value`: the observed or asserted identity text;
- `source`: `SEARCH_RESULT_TITLE` or `OPERATOR_PROVIDED`;
- `provenance`: the exact producing boundary or operator reference;
- `authority`: `EVIDENCE_ONLY` or `AUTHORITATIVE`.

The allowed source/authority pairs are exact. Search titles are always
`EVIDENCE_ONLY`; they are never silently upgraded. Operator-provided identity
is `AUTHORITATIVE`. The contract is included in the immutable website evidence
payload and therefore in its evidence hash.

## Deterministic normalization and corroboration

Identity comparison uses Unicode/case normalization, removes punctuation and
only a bounded trailing legal suffix set, and retains the existing bounded
Tunisia/Tunis suffix compatibility. It does not use fuzzy matching.

Branded-title normalization considers only the complete title and at most four
segments separated by an explicit spaced brand separator (`|`, dash, colon, or
middle dot). A first-party identity must exactly match one of those normalized
segments. Arbitrary descriptive words are never stripped or reinterpreted as
a company name.

Domain-brand consistency compares the normalized registrable host's leading
label with a normalized identity. It is corroborating evidence only. Domain
matching alone can never accept a candidate.

First-party identity comes from bounded page evidence. Structured
`Organization`/`LocalBusiness` names are preferred. Site name, page title, and
heading remain first-party identity evidence when structured organization data
is absent. First-party identity never validates itself: acceptance also needs
candidate identity and domain corroboration.

## Exact identity decision matrix

Transport and HTTP failures remain `REVIEW` before identity evaluation.

| Condition | Identity result | Rationale |
|---|---|---|
| More than one incompatible structured organization identity | `REVIEW` | First-party identity is ambiguous. |
| More than one incompatible explicit operator identity | `REVIEW` | Authoritative input is ambiguous and cannot be selected automatically. |
| Explicit operator identity conflicts with meaningful first-party identity | `REJECT` | Strong authoritative identity conflict. |
| Explicit operator identity matches first-party identity, and both match the domain brand | identity corroborated | Three independent signal classes agree. |
| Search-title brand segment matches first-party identity, and both match the domain brand | identity corroborated | Non-authoritative title is corroborated; it is not promoted by itself. |
| Search title and domain establish one brand, but meaningful unambiguous first-party identity establishes another | `REJECT` | Strong candidate/first-party identity conflict. |
| Meaningful first-party identity exists but candidate/title or domain corroboration is missing or inconsistent | `REVIEW` | Evidence is insufficient or ambiguous; neither domain nor page identity is self-validating. |
| No meaningful first-party identity | `REVIEW` | First-party identity evidence is insufficient. |

After identity corroboration, the existing geographic policy applies without
weakening. Identity plus target geography produces `ACCEPT`; incomplete
geography produces `REVIEW`; established foreign mismatch produces `REJECT`.
An accepted resolver observation uses the matched first-party identity, never
the raw Search title.

## Persistence, versions, and authorization

MI-03 uses new `website-evidence-v3` and `website-verification-v3` versions and
a new provider-policy reference. Exact authorization already binds evidence
version, classifier version, policy reference, configuration hash, and cohort
digest, so an authorization for V2 cannot start a V3 run. No schema migration
is required: typed candidate identities fit the existing bounded immutable
`evidence_json`; applied identity/geography rules and decision reasons fit the
existing immutable ordered reason-code payload.

Historical V2 observations, completed runs, and manifests remain readable and
unchanged. New observations are V3; existing append-only rows are never
rewritten or reclassified.

## Acceptance boundary

MI-03 is offline-only. Synthetic fixtures and existing local snapshots may be
used. No browser, network request, protected registry, historical observation,
canary artifact, or publication destination is authorized. Completion can
recommend a new isolated real-HTML canary, but cannot start it. Production
readiness remains `NO-GO`.
