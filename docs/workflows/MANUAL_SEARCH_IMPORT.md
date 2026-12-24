# Manual saved-HTML Search import

This is the canonical operator procedure for the offline manual-import path.
It defines capability and gates; it does not authorize an operation.

## Required inputs and approval

- Explicit approval for the exact pilot, registry, export destination, query,
  NEW budget, result/candidate limits, target geography, and fresh discovery
  and verification run IDs.
- One locally saved `.html` or `.htm` Google Search results page and the exact
  original query. The file must be non-empty and no larger than 10,000,000
  bytes.
- An existing isolated schema-v11 registry. The importer will not create or
  migrate it.
- Operator-confirmed company names only when an eligible result needs an
  authoritative identity. The mapping is a flat JSON object from the exact
  `result_key` emitted by `inspect` to the confirmed name.
- A genuine, unexpired, exact-scope Website Verification authorization and,
  preferably, local saved HTML for each first-party website to verify.

The saved Google result page is local input, so this path does not require or
create a Google Search provider authorization event. Website Verification is
still a separately authorized operation. Supplying local website HTML keeps
the complete run offline.

## Inspect, authorize, run

Run a preliminary inspection to discover the eligible result keys. Do not
treat its output as final authorization scope if an operator mapping will be
added later.

```bash
.venv/bin/python manual_search_import.py inspect \
  --html /ABS/google-results.html \
  --query 'original Google Search query' \
  --run-id MANUAL_RUN_ID \
  --verification-run-id WV_RUN_ID \
  --maximum-results 20 \
  --maximum-candidates 20 \
  --target-country Tunisia \
  --target-city Sousse \
  > /ABS/preliminary-scope.json
```

If needed, create `/ABS/operator-identities.json` from operator-confirmed
identity evidence. Every key must be in the eligible cohort; unknown keys,
duplicate JSON keys, non-string or empty names, and names over 300 normalized
characters fail closed.

```json
{
  "RESULT_KEY_FROM_INSPECT": "Operator-confirmed company name"
}
```

Run the definitive inspection with the exact mapping and all final values.
Omit `--operator-identities-json` when there are no confirmed identities.

```bash
.venv/bin/python manual_search_import.py inspect \
  --html /ABS/google-results.html \
  --query 'original Google Search query' \
  --run-id MANUAL_RUN_ID \
  --verification-run-id WV_RUN_ID \
  --maximum-results 20 \
  --maximum-candidates 20 \
  --target-country Tunisia \
  --target-city Sousse \
  --operator-identities-json /ABS/operator-identities.json \
  > /ABS/website-verification-scope.json
```

Prepare an independently approved authorization JSON object with exactly these
fields and no extras:

```json
{
  "authorization_id": "APPROVED_AUTHORIZATION_ID",
  "format_version": "website-verification-authorization-v1",
  "approval_reference": "APPROVAL_REFERENCE",
  "policy_reference": "website-verification-provider-policy-v2",
  "provider": "OFFICIAL_WEBSITE",
  "operation": "WEBSITE_VERIFICATION",
  "event_type": "START",
  "verification_run_id": "WV_RUN_ID",
  "source_discovery_run_id": "MANUAL_RUN_ID",
  "configuration_sha256": "FROM_DEFINITIVE_INSPECT",
  "input_cohort_sha256": "FROM_DEFINITIVE_INSPECT",
  "maximum_candidates": 20,
  "evidence_version": "website-evidence-v3",
  "classifier_version": "website-verification-v3",
  "issued_at": "TIMEZONE_AWARE_ISO_8601",
  "expires_at": "LATER_TIMEZONE_AWARE_ISO_8601"
}
```

`configuration_sha256`, `input_cohort_sha256`, both run IDs, the candidate
limit, versions, provider, operation, policy, and event type must match exactly.
The current time must be at or after `issued_at` and before `expires_at`.
Changing the HTML, query, geography, limits, run IDs, or operator mapping after
inspection invalidates the scope.

Run with the same values. Repeat `--website-html URL=/ABS/page.html` for each
available first-party page; selection is by normalized domain.

```bash
.venv/bin/python manual_search_import.py run \
  --html /ABS/google-results.html \
  --query 'original Google Search query' \
  --run-id MANUAL_RUN_ID \
  --verification-run-id WV_RUN_ID \
  --registry-path /ABS/isolated-schema-v11.db \
  --export-directory /ABS/manual-search-exports \
  --website-verification-authorization /ABS/website-verification.json \
  --website-html 'https://company.example=/ABS/company-homepage.html' \
  --maximum-results 20 \
  --maximum-candidates 20 \
  --maximum-new-companies 20 \
  --target-country Tunisia \
  --target-city Sousse \
  --operator-identities-json /ABS/operator-identities.json
```

External website retrieval is disabled by default. The explicit
`--allow-external-website-requests` option does not itself grant network or
production approval and still requires the exact Website Verification
authorization.

## Completion checks

For every pilot, verify the published `search-discovery-v1/<run-id>/` dataset
with `company_registry.search_exports.verify_search_dataset()`, compare its
artifact hashes to `manifest.json`, inspect durable run/verification outcomes
and committed NEW counts, and run SQLite integrity and foreign-key checks.
Repeat imports require new discovery and verification IDs and must resolve
previously accepted identity as `KNOWN` without consuming additional NEW
capacity.

## Known limitations

- One saved results page and one original query are accepted per run.
- JavaScript is not executed. Opaque Google redirects are not resolved over
  the network during extraction.
- Local website evidence is selected by normalized domain. Missing evidence
  routes conservatively to review unless an external fetch was separately
  approved and explicitly enabled.
- Search titles remain non-authoritative. An operator mapping is an explicit
  assertion tied to one exact eligible result key; it is not inferred.
- Only Website Verification `ACCEPT` reaches the resolver. Review and reject
  outcomes do not create companies.
- The accepted CSV contains only committed non-review `NEW/CREATE_COMPANY`
  decisions. A successful repeat run can therefore contain a durable `KNOWN`
  match while its accepted CSV has zero data rows.
- Terminal runs are not resumed. Every repeat or continuation uses fresh IDs
  and separately approved exact inputs.
- The importer does not enrich contacts, send outreach, establish current
  Google behavior, or approve automated/production Search.

## Operational pilot prerequisites

Before any further pilot: obtain task-specific approval; use isolated,
non-protected paths; preserve immutable input and authorization digests; use a
fresh schema-v11 registry copy or other explicitly approved isolated registry;
set a bounded NEW budget; verify operator identities independently; prefer
local first-party HTML; ensure authorization remains valid through execution;
and plan manifest, hash, integrity, foreign-key, identity, budget, and review
checks. Production remains **NO-GO** until separate operational validation and
approval succeeds.
