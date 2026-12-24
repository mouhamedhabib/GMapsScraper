"""Focused offline WV-02.2 coordinator integration contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.normalization import payload_hash
from company_registry.query_observability import (
    record_discovered_results, record_result_classification, record_result_outcome,
)
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.storage import initialize_registry, open_registry
from company_registry.website_verification_coordinator import (
    website_verification_operator_identities_digest,
    inspect_website_verification_cohort,
    verify_search_candidates,
)
from company_registry.website_verification_evidence import website_verification_input_cohort_digest
from tests.search_authorization_support import write_search_authorization
from utils.official_site_classifier import classify_official_site
from utils.provider_authorization import validate_provider_authorization_document
from utils.google_search_discovery import run_search_discovery
from utils.search_run_config import (
    WEBSITE_VERIFICATION_POLICY_REQUIRED,
    build_search_run_configuration,
)
from utils.website_verification import (
    CandidateIdentity,
    IDENTITY_HANDOFF_POLICY_VERSION,
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    classify_website_verification,
    extract_website_evidence,
)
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

    def authorized_session(self, run_id="verified-search", limit=5):
        query_file = self.root / f"{run_id}-queries.txt"
        query_file.write_text("software Tunis\n", encoding="utf-8")
        configuration = build_search_run_configuration(
            query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=limit,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
            website_verification_policy=WEBSITE_VERIFICATION_POLICY_REQUIRED,
        )
        authorization_path = write_search_authorization(
            self.root,
            query_file=query_file,
            run_id=run_id,
            limit=limit,
            delay=0,
            website_verification_policy=WEBSITE_VERIFICATION_POLICY_REQUIRED,
        )
        authorization = validate_provider_authorization_document(
            authorization_path,
            configuration=configuration,
            run_id=run_id,
            event_type="START",
        )
        return AuthoritativeSearchSession(
            self.database,
            self.root / "exports",
            run_id=run_id,
            run_configuration_hash=configuration.configuration_sha256,
            run_configuration=configuration.canonical_payload,
            provider_authorization=authorization,
            queries=configuration.query_plan.queries,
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

    def authorization(
        self, session, cohort, maximum=5, verification_run_id=None,
        operator_identities=None, **changes,
    ):
        now = datetime.now(timezone.utc)
        configuration = {
            "target_country": "Tunisia", "target_city": "",
            "maximum_candidates": maximum,
            "identity_policy": IDENTITY_HANDOFF_POLICY_VERSION,
            "operator_identities_sha256": website_verification_operator_identities_digest(
                operator_identities
            ),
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

    def verify(
        self, session, cohort, fetcher=None, maximum=5, authorization=None,
        operator_identities=None,
    ):
        verification_run_id = f"wv-{session.run_id}"
        return verify_search_candidates(
            session, verification_run_id=verification_run_id,
            authorization_document=authorization or self.authorization(
                session, cohort, maximum, verification_run_id=verification_run_id,
                operator_identities=operator_identities,
            ),
            maximum_candidates=maximum, fetcher=fetcher or self.accepted,
            operator_identities=operator_identities,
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

    def test_descriptive_title_provenance_persists_and_direct_decision_matches(self):
        session = self.session("descriptive-title")
        title = "Acme | Custom software development in Tunisia"
        cohort = self.candidates(
            session, {"company_name": title, "source_url": "https://acme.test"},
        )
        html = """<script type='application/ld+json'>
        {"@type":"Organization","name":"Acme"}</script>
        <address>Tunis, Tunisia</address>"""
        result = self.verify(
            session, cohort,
            fetcher=lambda _url: {"html": html, "http_status": 200},
        )
        self.assertEqual(result["accepted"], 1)
        connection = open_registry(self.database)
        try:
            row = connection.execute(
                "SELECT decision, evidence_json FROM website_verification_observations"
            ).fetchone()
            persisted = json.loads(row["evidence_json"])
            company = connection.execute(
                "SELECT canonical_name FROM companies"
            ).fetchone()[0]
        finally:
            connection.close()
        reconstructed = CandidateIdentity.from_dict(
            persisted["candidate_identities"][0]
        )
        direct_evidence = extract_website_evidence(
            html, source_url="https://acme.test",
            candidate_identities=(reconstructed,),
        )
        direct = classify_website_verification(direct_evidence)
        self.assertEqual(row["decision"], direct.decision.value)
        self.assertEqual(company, "Acme")
        self.assertRegex(
            persisted["candidate_identities"][0]["provenance"],
            r"^discovery_result_classifications/official-site-v1/[0-9a-f]{64}/title$",
        )
        self.assertEqual(
            persisted["candidate_identities"],
            [{
                "authority": "EVIDENCE_ONLY",
                "provenance": persisted["candidate_identities"][0]["provenance"],
                "source": "SEARCH_RESULT_TITLE",
                "value": title,
            }],
        )

    def test_explicit_operator_identity_is_bound_and_conflict_rejects(self):
        session = self.session("operator-conflict")
        cohort = self.candidates(
            session, {"company_name": "Acme", "source_url": "https://acme.test"},
        )
        operator_identities = {cohort[0][1]: "Acme"}
        result = self.verify(
            session, cohort, operator_identities=operator_identities,
            fetcher=lambda _url: {
                "html": """<script type='application/ld+json'>
                {"@type":"Organization","name":"Different Holdings"}</script>
                <address>Tunis, Tunisia</address>""",
                "http_status": 200,
            },
        )
        self.assertEqual(result["rejected"], 1)
        connection = open_registry(self.database)
        try:
            run = connection.execute(
                "SELECT configuration_json FROM website_verification_runs"
            ).fetchone()
            observation = connection.execute(
                "SELECT reason_codes_json, evidence_json "
                "FROM website_verification_observations"
            ).fetchone()
        finally:
            connection.close()
        configuration = json.loads(run["configuration_json"])
        self.assertEqual(
            configuration["operator_identities_sha256"],
            website_verification_operator_identities_digest(operator_identities),
        )
        self.assertIn(
            "EXPLICIT_OPERATOR_IDENTITY_CONFLICT",
            json.loads(observation["reason_codes_json"]),
        )
        identities = json.loads(observation["evidence_json"])["candidate_identities"]
        self.assertEqual(identities[1]["authority"], "AUTHORITATIVE")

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

    def test_new_required_policy_run_publishes_after_successful_verification(self):
        session = self.authorized_session()
        session.start_query(0)
        cohort = self.candidates(
            session,
            {"company_name": "Acme", "source_url": "https://acme.test"},
        )
        self.verify(session, cohort)
        session.finish_query(0, "COMPLETED")

        publication = session.complete()

        self.assertTrue(publication["manifest"].is_file())
        self.assertEqual(publication["rows"], 1)

    def test_staged_discovery_inspection_and_authorized_continuation(self):
        run_id = "staged-search"
        query_file = self.root / "staged-queries.txt"
        query_file.write_text("software Tunis\n", encoding="utf-8")
        common = {
            "discovery_mode": "authoritative-canary",
            "registry_database": self.database,
            "authoritative_export_directory": self.root / "staged-exports",
            "query_file": query_file,
            "output_path": self.root / "unused.csv",
            "limit": 5,
            "delay": 0,
        }
        start_authorization = write_search_authorization(
            self.root, query_file=query_file, run_id=run_id, limit=5, delay=0,
            website_verification_policy=WEBSITE_VERIFICATION_POLICY_REQUIRED,
        )

        class Driver:
            def quit(self):
                pass

        with patch(
            "utils.google_search_discovery.search_query",
            return_value=([{
                "company_name": "Acme",
                "source_url": "https://acme.test/about",
                "source_query": "software Tunis",
            }], ""),
        ) as search:
            staged = run_search_discovery(
                **common,
                registry_run_id=run_id,
                provider_authorization_document=start_authorization,
                pause_before_website_verification=True,
                driver_factory=lambda windowed=False: Driver(),
            )
        self.assertTrue(staged["awaiting_website_verification"])
        self.assertEqual(search.call_count, 1)
        connection = open_registry(self.database)
        try:
            run = connection.execute(
                "SELECT status, lease_owner FROM discovery_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            self.assertEqual((run["status"], run["lease_owner"]), ("INTERRUPTED", None))
        finally:
            connection.close()

        scope = inspect_website_verification_cohort(
            self.database, run_id, verification_run_id="wv-staged",
            maximum_candidates=5,
        )
        self.assertEqual(scope["candidate_count"], 1)
        cohort = tuple(
            (item["query_index"], item["result_key"])
            for item in scope["candidates"]
        )
        website_authorization = self.authorization(
            SimpleNamespace(run_id=run_id), cohort, maximum=5,
            verification_run_id="wv-staged",
        )
        resume_authorization = write_search_authorization(
            self.root, query_file=query_file, run_id=run_id, event_type="RESUME",
            limit=5, delay=0,
            website_verification_policy=WEBSITE_VERIFICATION_POLICY_REQUIRED,
        )
        no_browser = Mock(side_effect=AssertionError("completed discovery must not repeat"))
        with patch(
            "utils.google_search_discovery.search_query",
            side_effect=AssertionError("completed query must not repeat"),
        ):
            completed = run_search_discovery(
                **common,
                registry_resume_run_id=run_id,
                provider_authorization_document=resume_authorization,
                website_verification_run_id="wv-staged",
                website_verification_authorization_document=website_authorization,
                website_verification_max_candidates=5,
                website_verification_fetcher=self.accepted,
                driver_factory=no_browser,
            )
        no_browser.assert_not_called()
        self.assertEqual(completed["run_outcome"].status.value, "SUCCESS")
        self.assertTrue(completed["authoritative_export"]["manifest"].is_file())
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)

    def test_staged_empty_cohort_finishes_without_verification_authorization(self):
        run_id = "staged-empty"
        query_file = self.root / "empty-queries.txt"
        query_file.write_text("software Tunis\n", encoding="utf-8")
        authorization = write_search_authorization(
            self.root, query_file=query_file, run_id=run_id, limit=5, delay=0,
            website_verification_policy=WEBSITE_VERIFICATION_POLICY_REQUIRED,
        )

        class Driver:
            def quit(self):
                pass

        with patch("utils.google_search_discovery.search_query", return_value=([], "")):
            result = run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id=run_id,
                provider_authorization_document=authorization,
                authoritative_export_directory=self.root / "empty-exports",
                query_file=query_file,
                output_path=self.root / "unused-empty.csv",
                limit=5,
                delay=0,
                pause_before_website_verification=True,
                driver_factory=lambda windowed=False: Driver(),
            )
        self.assertEqual(result["run_outcome"].status.value, "SUCCESS")
        self.assertEqual(result["website_verification"]["accepted"], 0)
        self.assertTrue(result["authoritative_export"]["manifest"].is_file())
