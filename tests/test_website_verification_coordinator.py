"""Focused offline WV-02.2 coordinator integration contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.normalization import payload_hash
from company_registry.query_observability import (
    record_discovered_results, record_result_classification, record_result_outcome,
)
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.storage import initialize_registry, open_registry
from company_registry.website_verification_coordinator import verify_search_candidates
from company_registry.website_verification_evidence import website_verification_input_cohort_digest
from utils.official_site_classifier import classify_official_site
from utils.website_verification import WEBSITE_EVIDENCE_VERSION, WEBSITE_VERIFICATION_CLASSIFIER_VERSION
from utils.website_verification_authorization import AUTHORIZATION_FORMAT_VERSION, SUPPORTED_POLICY_REFERENCE


class WebsiteVerificationCoordinatorTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        initialize_registry(self.database)

    def session(self, run_id="search", limit=5):
        return AuthoritativeSearchSession(
            self.database, self.root / "exports", run_id=run_id,
            run_configuration_hash="a" * 64, queries=("software Tunis",),
            new_company_limit=limit,
        )

    def candidates(self, session, *rows):
        identities = [f"result-{index}" for index in range(len(rows))]
        record_discovered_results(
            self.database, session.run_id, 0, identities, session.lease_owner,
        )
        for identity, row in zip(identities, rows):
            classification = classify_official_site(row)
            record_result_classification(
                self.database, session.run_id, 0, identity, session.lease_owner,
                classifier_version=classification.classifier_version,
                decision=classification.decision.value,
                reason_codes=classification.reason_codes,
                evidence=classification.evidence,
                evidence_hash=classification.evidence_hash,
            )
            record_result_outcome(
                self.database, session.run_id, 0, identity, session.lease_owner,
                inspected=True,
                outcome=("REVIEW" if classification.decision.value != "REJECT" else "REJECTED"),
            )
        connection = open_registry(self.database)
        try:
            return tuple((row["query_index"], row["result_key"]) for row in connection.execute(
                "SELECT query_index, result_key FROM discovery_result_classifications "
                "WHERE run_id=? AND decision IN ('ACCEPT','REVIEW') ORDER BY query_index,result_key",
                (session.run_id,),
            ))
        finally:
            connection.close()

    def authorization(self, session, cohort, maximum=5, verification_run_id=None, **changes):
        now = datetime.now(timezone.utc)
        configuration = {
            "target_country": "Tunisia", "target_city": "",
            "maximum_candidates": maximum,
        }
        document = {
            "authorization_id": "wv-auth", "format_version": AUTHORIZATION_FORMAT_VERSION,
            "approval_reference": "offline-test", "policy_reference": SUPPORTED_POLICY_REFERENCE,
            "provider": "OFFICIAL_WEBSITE", "operation": "WEBSITE_VERIFICATION",
            "event_type": "START", "verification_run_id": verification_run_id or f"wv-{session.run_id}",
            "source_discovery_run_id": session.run_id,
            "configuration_sha256": payload_hash(configuration),
            "input_cohort_sha256": website_verification_input_cohort_digest(session.run_id, cohort),
            "maximum_candidates": maximum, "evidence_version": WEBSITE_EVIDENCE_VERSION,
            "classifier_version": WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }
        document.update(changes)
        path = self.root / f"authorization-{len(list(self.root.glob('authorization-*')))}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    @staticmethod
    def accepted(_url):
        return {"html": "<title>Acme</title><address>Tunis, Tunisia</address>", "http_status": 200}

    def verify(self, session, cohort, fetcher=None, maximum=5, authorization=None):
        verification_run_id = f"wv-{session.run_id}"
        return verify_search_candidates(
            session, verification_run_id=verification_run_id,
            authorization_document=authorization or self.authorization(
                session, cohort, maximum, verification_run_id=verification_run_id,
            ),
            maximum_candidates=maximum, fetcher=fetcher or self.accepted,
        )

    def scalar(self, sql):
        connection = open_registry(self.database)
        try:
            return connection.execute(sql).fetchone()[0]
        finally:
            connection.close()

    def test_authorization_failure_occurs_before_fetch_or_resolution(self):
        session = self.session()
        cohort = self.candidates(session, {"company_name": "Acme", "source_url": "https://acme.test"})
        calls = []
        bad = self.authorization(
            session, cohort, verification_run_id=f"wv-{session.run_id}",
            configuration_sha256="f" * 64,
        )
        with self.assertRaisesRegex(RuntimeError, "authorization scope mismatch"):
            self.verify(session, cohort, fetcher=lambda url: calls.append(url), authorization=bad)
        self.assertEqual(calls, [])
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 0)

    def test_successful_verification_promotes_and_reject_stays_ineligible(self):
        session = self.session()
        cohort = self.candidates(
            session,
            {"company_name": "Acme", "source_url": "https://acme.test"},
            {"company_name": "Directory", "source_url": "https://linkedin.com/acme"},
        )
        result = self.verify(session, cohort)
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM website_verification_candidates"), 1)

    def test_unresolved_transport_failure_remains_review(self):
        session = self.session()
        cohort = self.candidates(session, {"company_name": "Acme", "source_url": "https://acme.test"})
        result = self.verify(session, cohort, fetcher=lambda _url: {"transport_error": "TLS failure"})
        self.assertEqual(result["review"], 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM discovery_run_query_results WHERE outcome='REVIEW'"), 1)

    def test_verified_geography_supports_existing_company_resolution(self):
        first = self.session("first")
        cohort = self.candidates(first, {"company_name": "Acme", "source_url": "https://acme.test"})
        self.verify(first, cohort)
        second = self.session("second")
        cohort = self.candidates(second, {"company_name": "Acme", "source_url": "https://acme.test/contact"})
        self.verify(second, cohort, authorization=self.authorization(
            second, cohort, verification_run_id="wv-second",
        ))
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)
        self.assertGreaterEqual(self.scalar("SELECT count(*) FROM branches"), 1)

    def test_budget_limit_never_overcommits_verified_candidates(self):
        session = self.session(limit=1)
        cohort = self.candidates(
            session,
            {"company_name": "Acme", "source_url": "https://acme.test"},
            {"company_name": "Beta", "source_url": "https://beta.test"},
        )
        def fetch(url):
            name = "Beta" if "beta" in url else "Acme"
            return {"html": f"<title>{name}</title><address>Tunis, Tunisia</address>"}
        self.verify(session, cohort, fetcher=fetch)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM website_verification_observations"), 2)
        self.assertEqual(session.budget_snapshot().committed_new, 1)
