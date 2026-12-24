"""Offline GS02-IMP-07 provider authorization and schema-v9 contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from company_registry.normalization import payload_hash
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.run_lease import RunResumeError
from company_registry.search_run_recovery import reconcile_orphaned_search_run
from company_registry.storage import initialize_registry, open_registry
from tests.search_authorization_support import write_search_authorization
from utils.google_search_discovery import run_search_discovery
from utils.provider_authorization import (
    ProviderAuthorizationError,
    validate_provider_authorization_document,
)
from utils.search_run_config import build_search_run_configuration


class SearchProviderAuthorizationTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.query_file = self.root / "queries.txt"
        self.query_file.write_text("software Tunis\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)
        self.configuration = build_search_run_configuration(
            self.query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=2,
            max_new_per_query=1,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
        )

    def authorization(self, run_id: str, event_type: str = "START"):
        path = write_search_authorization(
            self.root, query_file=self.query_file, run_id=run_id,
            event_type=event_type, limit=2, max_new_per_query=1, delay=0,
        )
        return validate_provider_authorization_document(
            path, configuration=self.configuration, run_id=run_id,
            event_type=event_type,
        )

    def session(self, run_id: str) -> AuthoritativeSearchSession:
        return AuthoritativeSearchSession(
            self.database, self.root / "exports", run_id=run_id,
            run_configuration_hash=self.configuration.configuration_sha256,
            run_configuration=self.configuration.canonical_payload,
            provider_authorization=self.authorization(run_id),
            queries=self.configuration.query_plan.queries,
            new_company_limit=2, max_new_per_query=1,
        )

    def test_document_digest_is_canonical_and_expiry_is_fail_closed(self):
        path = write_search_authorization(
            self.root, query_file=self.query_file, run_id="canonical",
            limit=2, max_new_per_query=1, delay=0,
        )
        document = json.loads(path.read_text(encoding="utf-8"))
        first = validate_provider_authorization_document(
            path, configuration=self.configuration, run_id="canonical",
            event_type="START",
        )
        path.write_text(
            json.dumps(dict(reversed(list(document.items()))), indent=3),
            encoding="utf-8",
        )
        second = validate_provider_authorization_document(
            path, configuration=self.configuration, run_id="canonical",
            event_type="START",
        )
        self.assertEqual(first.document_hash, second.document_hash)
        self.assertEqual(first.document_hash, payload_hash(document))

        document["expires_at"] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ProviderAuthorizationError, "expired"):
            validate_provider_authorization_document(
                path, configuration=self.configuration, run_id="canonical",
                event_type="START",
            )

    def test_missing_mismatch_and_overbroad_scope_reject_before_run_or_driver(self):
        driver = Mock(side_effect=AssertionError("driver must not be constructed"))
        common = {
            "discovery_mode": "authoritative-canary",
            "registry_database": self.database,
            "registry_run_id": "rejected",
            "query_file": self.query_file,
            "limit": 2,
            "max_new_per_query": 1,
            "delay": 0,
            "driver_factory": driver,
        }
        with self.assertRaises(ProviderAuthorizationError):
            run_search_discovery(**common)

        path = write_search_authorization(
            self.root, query_file=self.query_file, run_id="rejected",
            limit=2, max_new_per_query=1, delay=0,
        )
        document = json.loads(path.read_text(encoding="utf-8"))
        document["maximum_queries"] += 1
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ProviderAuthorizationError, "maximum_queries"):
            run_search_discovery(provider_authorization_document=path, **common)
        document["maximum_queries"] -= 1
        document["maximum_pages_per_query"] += 1
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(
            ProviderAuthorizationError, "maximum_pages_per_query",
        ):
            run_search_discovery(provider_authorization_document=path, **common)
        document["maximum_pages_per_query"] -= 1
        document["maximum_runtime_seconds"] += 1
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(
            ProviderAuthorizationError, "maximum_runtime_seconds",
        ):
            run_search_discovery(provider_authorization_document=path, **common)
        document["maximum_runtime_seconds"] -= 1
        document["operation"] = "WEBSITE_CONTACT_ENRICHMENT"
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ProviderAuthorizationError, "operation"):
            run_search_discovery(provider_authorization_document=path, **common)
        driver.assert_not_called()
        connection = open_registry(self.database)
        try:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_runs"
            ).fetchone()[0], 0)
        finally:
            connection.close()
    def test_start_resume_and_recovery_events_are_durable_and_atomic(self):
        session = self.session("audited")
        session.fail("INTERRUPTED")
        with self.assertRaisesRegex(RuntimeError, "RESUME authorization"):
            AuthoritativeSearchSession(
                self.database, self.root / "exports", resume_run_id="audited",
                run_configuration_hash=self.configuration.configuration_sha256,
                queries=self.configuration.query_plan.queries,
                new_company_limit=2, max_new_per_query=1,
            )
        resumed = AuthoritativeSearchSession(
            self.database, self.root / "exports", resume_run_id="audited",
            run_configuration_hash=self.configuration.configuration_sha256,
            run_configuration=self.configuration.canonical_payload,
            provider_authorization=self.authorization("audited", "RESUME"),
            queries=self.configuration.query_plan.queries,
            new_company_limit=2, max_new_per_query=1,
        )
        resumed.fail("INTERRUPTED")

        orphan = self.session("orphan")
        connection = open_registry(self.database)
        try:
            connection.execute(
                "UPDATE discovery_runs SET lease_expires_at=? WHERE run_id='orphan'",
                ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(RunResumeError, "RECOVER authorization"):
            reconcile_orphaned_search_run(
                self.database, "orphan", "unauthorized-recovery",
                expected_config_hash=self.configuration.configuration_sha256,
                expected_new_company_limit=2,
                expected_max_new_per_query=1,
                expected_queries=self.configuration.query_plan.queries,
            )
        reconcile_orphaned_search_run(
            self.database, "orphan", "recovery-owner",
            expected_config_hash=self.configuration.configuration_sha256,
            expected_new_company_limit=2,
            expected_max_new_per_query=1,
            expected_queries=self.configuration.query_plan.queries,
            provider_authorization=self.authorization("orphan", "RECOVER"),
        )

        connection = open_registry(self.database)
        try:
            self.assertEqual([row[0] for row in connection.execute(
                "SELECT event_type FROM discovery_run_authorizations "
                "WHERE run_id='audited' ORDER BY recorded_at, rowid"
            )], ["START", "RESUME"])
            self.assertEqual([row[0] for row in connection.execute(
                "SELECT event_type FROM discovery_run_authorizations "
                "WHERE run_id='orphan' ORDER BY recorded_at, rowid"
            )], ["START", "RECOVER"])
            with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
                connection.execute(
                    "DELETE FROM discovery_run_authorizations WHERE run_id='audited'"
                )
        finally:
            connection.close()

    def test_classification_evidence_is_linked_bounded_and_immutable(self):
        session = self.session("classified")
        session.record_discovered_results(0, ["url:https://official.test/"])
        connection = open_registry(self.database)
        try:
            result_key = connection.execute(
                "SELECT result_key FROM discovery_run_query_results "
                "WHERE run_id='classified' AND query_index=0"
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO discovery_result_classifications
                   (classification_id, run_id, query_index, result_key,
                    classifier_version, decision, reason_codes_json,
                    evidence_json, evidence_hash, classified_at)
                   VALUES ('classification-1', 'classified', 0, ?, ?,
                           'ACCEPT', '[\"official-domain\"]', '{}', ?, ?)""",
                (
                    result_key, session.provider_authorization.classifier_version,
                    "a" * 64, datetime.now(timezone.utc).isoformat(),
                ),
            )
            connection.commit()
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                connection.execute(
                    "UPDATE discovery_result_classifications "
                    "SET decision='REJECT' WHERE classification_id='classification-1'"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """INSERT INTO discovery_result_classifications
                       (classification_id, run_id, query_index, result_key,
                        classifier_version, decision, reason_codes_json,
                        evidence_json, evidence_hash, classified_at)
                       VALUES ('too-large', 'classified', 0, ?, 'next', 'REVIEW',
                               '[]', ?, ?, ?)""",
                    (
                        result_key, "x" * 4097, "b" * 64,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
        finally:
            connection.close()
            session.fail("INTERRUPTED")

    def test_schema_v8_remains_writable_compatible_for_maps(self):
        raw = sqlite3.connect(self.database)
        try:
            raw.executescript(
                """DROP TABLE discovery_result_classifications;
                   DROP TABLE discovery_run_authorizations;
                   DROP TABLE discovery_run_metadata;
                   PRAGMA user_version=8;"""
            )
            raw.commit()
        finally:
            raw.close()
        connection = open_registry(self.database)
        try:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 8)
        finally:
            connection.close()
