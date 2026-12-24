"""Focused offline contracts for WV-02.1A website verification."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import TestCase

from utils.website_verification import (
    CandidateIdentity,
    CandidateIdentityAuthority,
    CandidateIdentitySource,
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    WebsiteVerificationDecision,
    classify_website_verification,
    extract_website_evidence,
)


FIXTURES = Path(__file__).parent / "fixtures" / "website_verification_v1.json"


def operator_identity(value: str) -> tuple[CandidateIdentity, ...]:
    return (CandidateIdentity(
        value=value,
        source=CandidateIdentitySource.OPERATOR_PROVIDED,
        provenance="offline-test-fixture",
        authority=CandidateIdentityAuthority.AUTHORITATIVE,
    ),)


def search_identity(value: str) -> tuple[CandidateIdentity, ...]:
    return (CandidateIdentity(
        value=value,
        source=CandidateIdentitySource.SEARCH_RESULT_TITLE,
        provenance="official-site-v1/search-result-evidence-only-v1/title",
        authority=CandidateIdentityAuthority.EVIDENCE_ONLY,
    ),)


def identity_domain(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


class WebsiteVerificationFixtureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def test_approved_fixture_decisions(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                evidence = extract_website_evidence(
                    case["html"], source_url=f"https://{identity_domain(case['name'])}.test/",
                    http_status=case["status"],
                    transport_error=case.get("transport_error", ""),
                    candidate_identities=operator_identity(case["name"]),
                )
                result = classify_website_verification(
                    evidence, target_country="Tunisia",
                )
                self.assertEqual(evidence.evidence_version, WEBSITE_EVIDENCE_VERSION)
                self.assertEqual(
                    result.classifier_version, WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
                )
                self.assertEqual(result.decision.value, case["decision"])
                self.assertIn(case["reason"], result.reason_codes)
                self.assertEqual(result.evidence_hash, evidence.evidence_hash)

    def test_foreign_headquarters_requires_explicit_local_branch(self):
        evidence = extract_website_evidence(
            """<title>Edeal</title><script type="application/ld+json">{
              "@type":"Organization", "name":"Edeal",
              "address":{"@type":"PostalAddress", "addressLocality":"Paris",
                         "addressCountry":"France"}}
              </script><address>Tunis, Tunisia</address>""",
            source_url="https://edeal.test/",
            candidate_identities=operator_identity("Edeal"),
        )
        result = classify_website_verification(evidence)
        self.assertEqual(result.decision, WebsiteVerificationDecision.REVIEW)
        self.assertIn(
            "FOREIGN_HEADQUARTERS_WITHOUT_VERIFIED_TARGET_BRANCH",
            result.reason_codes,
        )

    def test_labeled_foreign_headquarters_alone_is_incomplete_not_mismatch(self):
        evidence = extract_website_evidence(
            """<title>Edeal</title><footer><h2>Siège social</h2>
            <p>12 rue de Paris, Paris, France</p></footer>""",
            source_url="https://edeal.test/",
            candidate_identities=operator_identity("Edeal"),
        )
        result = classify_website_verification(evidence)
        self.assertEqual(result.decision, WebsiteVerificationDecision.REVIEW)
        self.assertNotIn("TARGET_GEOGRAPHY_MISMATCH", result.reason_codes)
        self.assertIn(
            "FOREIGN_HEADQUARTERS_WITHOUT_VERIFIED_TARGET_BRANCH",
            result.reason_codes,
        )

    def test_country_only_evidence_does_not_prove_city_presence(self):
        evidence = extract_website_evidence(
            "<title>Acme</title><footer><p>Tunisie</p></footer>",
            source_url="https://acme.test/",
            candidate_identities=operator_identity("Acme"),
        )
        result = classify_website_verification(
            evidence, target_country="Tunisia",
            target_city="Sousse",
        )
        self.assertNotEqual(result.decision, WebsiteVerificationDecision.ACCEPT)
        self.assertIn("INSUFFICIENT_GEOGRAPHIC_EVIDENCE", result.reason_codes)

    def test_tls_failure_is_review_even_when_html_would_accept(self):
        evidence = extract_website_evidence(
            "<title>Acme</title><address>Tunis, Tunisia</address>",
            source_url="https://acme.test/", http_status=None,
            transport_error="TLS certificate verify failed",
            candidate_identities=operator_identity("Acme"),
        )
        result = classify_website_verification(evidence)
        self.assertEqual(result.decision, WebsiteVerificationDecision.REVIEW)
        self.assertEqual(result.reason_codes, ("TLS_FAILURE",))

    def test_evidence_is_bounded_deterministic_and_provenance_bearing(self):
        html = (
            "<title>Acme</title>" +
            "".join(f"<address>{index} Main Street, Tunis, Tunisia</address>" for index in range(40))
        )
        first = extract_website_evidence(
            html, source_url="https://acme.test/",
            candidate_identities=operator_identity("Acme"),
        )
        second = extract_website_evidence(
            html, source_url="https://acme.test/",
            candidate_identities=operator_identity("Acme"),
        )
        self.assertEqual(first.evidence_hash, second.evidence_hash)
        self.assertLessEqual(len(first.addresses), 24)
        self.assertTrue(all(item.source_path and item.source_url for item in first.addresses))

    def classify_identity_case(self, html, *, domain="acme.test", candidates=()):
        evidence = extract_website_evidence(
            html + "<address>Tunis, Tunisia</address>",
            source_url=f"https://{domain}/", candidate_identities=candidates,
        )
        return evidence, classify_website_verification(evidence)

    def test_descriptive_search_title_with_structured_first_party_identity_accepts(self):
        evidence, result = self.classify_identity_case(
            """<title>Acme</title><script type='application/ld+json'>
            {"@type":"Organization","name":"Acme"}</script>""",
            candidates=search_identity("Acme | Custom software development in Tunisia"),
        )
        self.assertEqual(result.decision, WebsiteVerificationDecision.ACCEPT)
        self.assertIn("STRUCTURED_ORGANIZATION_IDENTITY", result.reason_codes)
        self.assertEqual(
            evidence.candidate_identities[0].authority,
            CandidateIdentityAuthority.EVIDENCE_ONLY,
        )

    def test_branded_search_title_with_descriptive_suffix_accepts(self):
        _evidence, result = self.classify_identity_case(
            "<meta property='og:site_name' content='Acme'>",
            candidates=search_identity("Acme - Digital services for growing teams"),
        )
        self.assertEqual(result.decision, WebsiteVerificationDecision.ACCEPT)
        self.assertIn("BRANDED_TITLE_MATCH", result.reason_codes)

    def test_unrelated_first_party_organization_is_rejected(self):
        _evidence, result = self.classify_identity_case(
            """<script type='application/ld+json'>
            {"@type":"Organization","name":"Different Holdings"}</script>""",
            candidates=search_identity("Acme | Software"),
        )
        self.assertEqual(result.decision, WebsiteVerificationDecision.REJECT)
        self.assertIn("IDENTITY_CONFLICT", result.reason_codes)

    def test_missing_and_ambiguous_identity_evidence_are_review(self):
        _missing, missing = self.classify_identity_case(
            "<title>Welcome</title>", candidates=search_identity("Acme | Software"),
        )
        self.assertEqual(missing.decision, WebsiteVerificationDecision.REVIEW)
        ambiguous_html = """<script type='application/ld+json'>[
          {"@type":"Organization","name":"Acme"},
          {"@type":"Organization","name":"Different Holdings"}]</script>"""
        _ambiguous, ambiguous = self.classify_identity_case(
            ambiguous_html, candidates=search_identity("Acme | Software"),
        )
        self.assertEqual(ambiguous.decision, WebsiteVerificationDecision.REVIEW)
        self.assertIn("AMBIGUOUS_FIRST_PARTY_IDENTITY", ambiguous.reason_codes)

    def test_lookalike_domain_and_single_signal_never_accept(self):
        _lookalike, lookalike = self.classify_identity_case(
            "<meta property='og:site_name' content='Acme'>",
            domain="acme-support.test", candidates=search_identity("Acme | Software"),
        )
        self.assertEqual(lookalike.decision, WebsiteVerificationDecision.REVIEW)
        _domain_only, domain_only = self.classify_identity_case(
            "<title>Welcome</title>", candidates=search_identity("Acme"),
        )
        self.assertEqual(domain_only.decision, WebsiteVerificationDecision.REVIEW)
        _first_party_only, first_party_only = self.classify_identity_case(
            "<meta property='og:site_name' content='Acme'>",
        )
        self.assertEqual(first_party_only.decision, WebsiteVerificationDecision.REVIEW)

    def test_explicit_operator_identity_conflict_rejects(self):
        _evidence, result = self.classify_identity_case(
            """<script type='application/ld+json'>
            {"@type":"Organization","name":"Different Holdings"}</script>""",
            candidates=operator_identity("Acme"),
        )
        self.assertEqual(result.decision, WebsiteVerificationDecision.REJECT)
        self.assertIn("EXPLICIT_OPERATOR_IDENTITY_CONFLICT", result.reason_codes)
    CandidateIdentity,
    CandidateIdentityAuthority,
    CandidateIdentitySource,
