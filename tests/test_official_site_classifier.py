"""Frozen-corpus and durable-routing tests for GS02-IMP-09."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.storage import initialize_registry, open_registry
from tests.search_authorization_support import write_search_authorization
from utils.google_search_discovery import run_search_discovery
from utils.official_site_classifier import (
    OFFICIAL_SITE_CLASSIFIER_VERSION,
    OfficialSiteDecision,
    classify_official_site,
)
from utils.provider_authorization import validate_provider_authorization_document
from utils.search_run_config import build_search_run_configuration


CORPUS = Path(__file__).parent / "fixtures" / "official_site_classifier_v1.json"


class OfficialSiteClassifierCorpusTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(CORPUS.read_text(encoding="utf-8"))

    def test_frozen_corpus_decisions_and_ordered_reasons(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                result = classify_official_site({
                    "company_name": case["title"],
                    "source_url": case["url"],
                    "raw_url": case.get("raw_url", ""),
                    "resolution_error": case.get("resolution_error", ""),
                })
                self.assertEqual(result.classifier_version, OFFICIAL_SITE_CLASSIFIER_VERSION)
                self.assertEqual(result.decision.value, case["decision"])
                self.assertEqual(result.reason_codes[0], case["reason"])
                self.assertEqual(len(result.evidence_hash), 64)
                self.assertNotIn("result_snippet", result.evidence)

    def test_normalization_variants_are_deterministic(self):
        variants = (
            "https://acme.test/", "https://www.acme.test/about",
            "HTTPS://ACME.TEST/contact?ref=google",
        )
        results = [
            classify_official_site({"company_name": "Acme", "source_url": url})
            for url in variants
        ]
        self.assertEqual(
            {result.decision for result in results}, {OfficialSiteDecision.ACCEPT},
        )
        self.assertEqual(
            {result.evidence["normalized_domain"] for result in results},
            {"acme.test"},
        )

    def test_evidence_is_bounded_and_snippet_is_hash_only(self):
        result = classify_official_site({
            "company_name": "Acme " * 500,
            "source_url": "https://acme.test/" + "x" * 5000,
            "raw_url": "https://acme.test/" + "y" * 5000,
            "result_snippet": "private-looking text " * 1000,
        })
        encoded = json.dumps(
            result.evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        self.assertLessEqual(len(encoded), 4096)
        self.assertNotIn("private-looking", encoded)


class DurableClassificationEvidenceTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.query_file = self.root / "queries.txt"
        self.query_file.write_text("software Tunis\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)
        self.configuration = build_search_run_configuration(
            query_file=self.query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=2,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            rebuild=False,
            incremental=False,
            max_new_per_query=None,
        )

    def session(self, run_id="classified"):
        authorization = write_search_authorization(
            self.root,
            query_file=self.query_file,
            run_id=run_id,
            limit=2,
            delay=0,
        )
        validated = validate_provider_authorization_document(
            authorization,
            configuration=self.configuration,
            run_id=run_id,
            event_type="START",
        )
        return AuthoritativeSearchSession(
            self.database,
            self.root / "exports",
            run_id=run_id,
            run_configuration_hash=self.configuration.configuration_sha256,
            run_configuration=self.configuration.canonical_payload,
            provider_authorization=validated,
            queries=self.configuration.query_plan.queries,
            new_company_limit=2,
        )

    def test_classification_append_is_idempotent_and_conflict_fails_closed(self):
        session = self.session()
        identity = "url:https://acme.test/"
        session.record_discovered_results(0, [identity])
        accepted = classify_official_site({
            "company_name": "Acme", "source_url": "https://acme.test/",
        })
        session.record_result_classification(0, identity, accepted)
        session.record_result_classification(0, identity, accepted)
        connection = open_registry(self.database)
        try:
            row = connection.execute(
                "SELECT decision, reason_codes_json, evidence_json "
                "FROM discovery_result_classifications WHERE run_id='classified'"
            ).fetchone()
            self.assertEqual(row["decision"], "ACCEPT")
            self.assertIn("TITLE_DOMAIN_BRAND_MATCH", row["reason_codes_json"])
            self.assertNotIn("result_snippet", row["evidence_json"])
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_result_classifications"
            ).fetchone()[0], 1)
        finally:
            connection.close()

        conflicting = classify_official_site({
            "company_name": "Different", "source_url": "https://acme.test/",
        })
        with self.assertRaisesRegex(Exception, "conflicts with persisted evidence"):
            session.record_result_classification(0, identity, conflicting)
        session.fail("INTERRUPTED")

    def test_only_accept_reaches_registry_and_review_reject_are_durable(self):
        rows = [
            {"company_name": "Acme", "source_url": "https://acme.test/"},
            {"company_name": "Beta Tunisia", "source_url": "https://beta.test/"},
            {
                "company_name": "Acme on LinkedIn",
                "source_url": "https://linkedin.com/company/acme",
            },
        ]

        class Driver:
            def quit(self):
                pass

        with patch(
            "utils.google_search_discovery.search_query", return_value=(rows, ""),
        ):
            run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id="routed",
                authoritative_export_directory=self.root / "routed-exports",
                query_file=self.query_file,
                output_path=self.root / "legacy.csv",
                limit=3,
                delay=0,
                provider_authorization_document=write_search_authorization(
                    self.root,
                    query_file=self.query_file,
                    run_id="routed",
                    limit=3,
                    delay=0,
                ),
                driver_factory=lambda windowed=False: Driver(),
            )

        connection = open_registry(self.database)
        try:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM companies").fetchone()[0], 1,
            )
            decisions = connection.execute(
                "SELECT decision FROM discovery_result_classifications "
                "WHERE run_id='routed' ORDER BY decision"
            ).fetchall()
            self.assertEqual([row[0] for row in decisions], ["ACCEPT", "REJECT", "REVIEW"])
            outcomes = connection.execute(
                "SELECT outcome FROM discovery_run_query_results "
                "WHERE run_id='routed' ORDER BY outcome"
            ).fetchall()
            self.assertEqual([row[0] for row in outcomes], ["NEW", "REJECTED", "REVIEW"])
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_run_query_decisions "
                "WHERE run_id='routed'"
            ).fetchone()[0], 1)
        finally:
            connection.close()
