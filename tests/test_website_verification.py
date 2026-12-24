"""Focused offline contracts for WV-02.1A website verification."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import TestCase

from utils.website_verification import (
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    WebsiteVerificationDecision,
    classify_website_verification,
    extract_website_evidence,
)


FIXTURES = Path(__file__).parent / "fixtures" / "website_verification_v1.json"


class WebsiteVerificationFixtureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(FIXTURES.read_text(encoding="utf-8"))

    def test_approved_fixture_decisions(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                evidence = extract_website_evidence(
                    case["html"], source_url=f"https://{case['id']}.test/",
                    http_status=case["status"],
                    transport_error=case.get("transport_error", ""),
                )
                result = classify_website_verification(
                    evidence, expected_name=case["name"], target_country="Tunisia",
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
        )
        result = classify_website_verification(evidence, expected_name="Edeal")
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
        )
        result = classify_website_verification(evidence, expected_name="Edeal")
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
        )
        result = classify_website_verification(
            evidence, expected_name="Acme", target_country="Tunisia",
            target_city="Sousse",
        )
        self.assertNotEqual(result.decision, WebsiteVerificationDecision.ACCEPT)
        self.assertIn("INSUFFICIENT_GEOGRAPHIC_EVIDENCE", result.reason_codes)

    def test_tls_failure_is_review_even_when_html_would_accept(self):
        evidence = extract_website_evidence(
            "<title>Acme</title><address>Tunis, Tunisia</address>",
            source_url="https://acme.test/", http_status=None,
            transport_error="TLS certificate verify failed",
        )
        result = classify_website_verification(evidence, expected_name="Acme")
        self.assertEqual(result.decision, WebsiteVerificationDecision.REVIEW)
        self.assertEqual(result.reason_codes, ("TLS_FAILURE",))

    def test_evidence_is_bounded_deterministic_and_provenance_bearing(self):
        html = (
            "<title>Acme</title>" +
            "".join(f"<address>{index} Main Street, Tunis, Tunisia</address>" for index in range(40))
        )
        first = extract_website_evidence(html, source_url="https://acme.test/")
        second = extract_website_evidence(html, source_url="https://acme.test/")
        self.assertEqual(first.evidence_hash, second.evidence_hash)
        self.assertLessEqual(len(first.addresses), 24)
        self.assertTrue(all(item.source_path and item.source_url for item in first.addresses))
