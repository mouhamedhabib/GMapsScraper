"""Offline GS02-IMP-12 schema-v10 contact provenance contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.contact_evidence import (
    ContactObservation,
    RegistryContactEvidenceAdapter,
    complete_contact_enrichment_run,
    contact_input_cohort_digest,
    record_contact_observation,
    start_contact_enrichment_run,
)
from company_registry.normalization import payload_hash
from company_registry.storage import initialize_registry, open_registry
from utils.contact_authorization import (
    AUTHORIZATION_FORMAT_VERSION,
    DIRECT_WEBSITE_PROVIDER,
    GOOGLE_EMAIL_FALLBACK,
    GOOGLE_SEARCH_PROVIDER,
    SUPPORTED_POLICY_REFERENCE,
    WEBSITE_CONTACT_ENRICHMENT,
    ContactAuthorizationError,
    ValidatedContactAuthorization,
    validate_contact_authorization_document,
)


STAMP = "2026-12-23T10:00:00+00:00"


class ContactEvidenceTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        initialize_registry(self.database)
        self.connection = open_registry(self.database)
        self.addCleanup(self.connection.close)
        self.connection.execute(
            """INSERT INTO discovery_runs
               (run_id, run_type, status, started_at, finished_at, created_at)
               VALUES ('discovery-1', 'SCRAPE', 'SUCCESS', ?, ?, ?)""",
            (STAMP, STAMP, STAMP),
        )
        self.connection.execute(
            """INSERT INTO companies
               (company_id, canonical_name, discovery_status, first_seen_at,
                last_seen_at, created_at, updated_at)
               VALUES ('company-1', 'Acme', 'OBSERVED', ?, ?, ?, ?)""",
            (STAMP, STAMP, STAMP, STAMP),
        )
        self.connection.execute(
            """INSERT INTO run_companies
               (run_id, company_id, discovery_status, observed_at, created_at)
               VALUES ('discovery-1', 'company-1', 'NEW', ?, ?)""",
            (STAMP, STAMP),
        )
        self.connection.commit()
        self.configuration = {"timeout_seconds": 15, "maximum_companies": 1}
        self.configuration_hash = payload_hash(self.configuration)
        self.cohort_digest = contact_input_cohort_digest(
            "discovery-1", ["company-1"],
        )

    def authorization(self, *, operation=WEBSITE_CONTACT_ENRICHMENT, run_id="enrich-1"):
        provider = (
            DIRECT_WEBSITE_PROVIDER
            if operation == WEBSITE_CONTACT_ENRICHMENT else GOOGLE_SEARCH_PROVIDER
        )
        return ValidatedContactAuthorization(
            authorization_id="authorization-1",
            enrichment_run_id=run_id,
            source_discovery_run_id="discovery-1",
            document_hash="a" * 64,
            scope_hash="b" * 64,
            approval_reference="offline-approval",
            policy_reference=SUPPORTED_POLICY_REFERENCE,
            issued_at=STAMP,
            expires_at="2026-12-24T10:00:00+00:00",
            provider=provider,
            operation=operation,
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            maximum_companies=1,
        )

    def start(self, *, operation=WEBSITE_CONTACT_ENRICHMENT, run_id="enrich-1"):
        start_contact_enrichment_run(
            self.connection,
            enrichment_run_id=run_id,
            source_discovery_run_id="discovery-1",
            configuration=self.configuration,
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            authorization=self.authorization(operation=operation, run_id=run_id),
            started_at=STAMP,
        )

    def observation(self, **changes):
        values = {
            "company_id": "company-1",
            "source_discovery_run_id": "discovery-1",
            "method": "DIRECT_WEBSITE",
            "source_url": "https://acme.test/contact",
            "contact_value": "Info@Acme.Test",
            "classification": "ACCEPT",
            "reason_codes": ("email-domain-matches-website",),
            "observed_at": STAMP,
        }
        values.update(changes)
        return ContactObservation(**values)

    def test_observation_is_fully_linked_immutable_and_idempotent(self):
        self.start()
        first = record_contact_observation(
            self.connection, enrichment_run_id="enrich-1",
            observation=self.observation(),
        )
        second = record_contact_observation(
            self.connection, enrichment_run_id="enrich-1",
            observation=self.observation(observed_at="2026-12-23T10:01:00+00:00"),
        )
        self.assertEqual(first, second)
        row = self.connection.execute("SELECT * FROM contact_observations").fetchone()
        self.assertEqual(row["company_id"], "company-1")
        self.assertEqual(row["source_discovery_run_id"], "discovery-1")
        self.assertEqual(row["enrichment_run_id"], "enrich-1")
        self.assertEqual(row["normalized_contact_value"], "info@acme.test")
        self.assertEqual(row["source_domain"], "acme.test")
        self.assertEqual(len(row["evidence_hash"]), 64)
        self.assertEqual(row["observed_at"], STAMP)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "UPDATE contact_observations SET classification='REVIEW'"
            )

    def test_source_company_and_operation_mismatches_fail_closed(self):
        self.start()
        with self.assertRaises(sqlite3.IntegrityError):
            record_contact_observation(
                self.connection, enrichment_run_id="enrich-1",
                observation=self.observation(company_id="unknown"),
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "does not match"):
            record_contact_observation(
                self.connection, enrichment_run_id="enrich-1",
                observation=self.observation(method="GOOGLE_EMAIL_FALLBACK"),
            )

    def test_terminal_enrichment_failure_does_not_change_discovery_status(self):
        self.start()
        before = dict(self.connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='discovery-1'"
        ).fetchone())
        complete_contact_enrichment_run(
            self.connection, "enrich-1", status="FAILED",
            finished_at="2026-12-23T10:05:00+00:00",
        )
        after = dict(self.connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='discovery-1'"
        ).fetchone())
        self.assertEqual(after, before)
        self.assertEqual(self.connection.execute(
            "SELECT status FROM contact_enrichment_runs"
        ).fetchone()[0], "FAILED")

    def test_adapters_record_direct_and_fallback_with_explicit_company_identity(self):
        self.start()
        adapter = RegistryContactEvidenceAdapter(
            self.connection,
            enrichment_run_id="enrich-1",
            source_discovery_run_id="discovery-1",
            company_id_for_record=lambda row: row["company_id"],
            observed_at=lambda: STAMP,
        )
        adapter.record_direct_result(
            {"company_id": "company-1", "website": "https://acme.test"},
            source_url="https://acme.test/contact",
            contacts=["info@acme.test"],
        )
        complete_contact_enrichment_run(
            self.connection, "enrich-1", status="SUCCESS", finished_at=STAMP,
        )

        self.start(operation=GOOGLE_EMAIL_FALLBACK, run_id="fallback-1")
        fallback = RegistryContactEvidenceAdapter(
            self.connection,
            enrichment_run_id="fallback-1",
            source_discovery_run_id="discovery-1",
            company_id_for_record=lambda row: row["company_id"],
            observed_at=lambda: STAMP,
        )
        fallback.record_google_fallback_result(
            {
                "company_id": "company-1", "website": "https://acme.test",
                "normalized_domain": "acme.test",
            },
            source_url="https://acme.test/about",
            contact="team@gmail.com",
        )
        rows = self.connection.execute(
            "SELECT method, classification FROM contact_observations ORDER BY method"
        ).fetchall()
        self.assertEqual(
            [(row["method"], row["classification"]) for row in rows],
            [("DIRECT_WEBSITE", "ACCEPT"), ("GOOGLE_EMAIL_FALLBACK", "REVIEW")],
        )

    def test_authorization_document_is_exact_and_operation_scoped(self):
        now = datetime.now(timezone.utc)
        document = {
            "authorization_id": "offline-contact",
            "format_version": AUTHORIZATION_FORMAT_VERSION,
            "approval_reference": "offline-approval",
            "policy_reference": SUPPORTED_POLICY_REFERENCE,
            "provider": DIRECT_WEBSITE_PROVIDER,
            "operation": WEBSITE_CONTACT_ENRICHMENT,
            "event_type": "START",
            "enrichment_run_id": "enrich-1",
            "source_discovery_run_id": "discovery-1",
            "configuration_sha256": self.configuration_hash,
            "input_cohort_sha256": self.cohort_digest,
            "maximum_companies": 1,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }
        path = self.root / "authorization.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        authorization = validate_contact_authorization_document(
            path,
            enrichment_run_id="enrich-1",
            source_discovery_run_id="discovery-1",
            operation=WEBSITE_CONTACT_ENRICHMENT,
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            maximum_companies=1,
        )
        self.assertEqual(authorization.provider, DIRECT_WEBSITE_PROVIDER)
        document["operation"] = GOOGLE_EMAIL_FALLBACK
        document["provider"] = GOOGLE_SEARCH_PROVIDER
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ContactAuthorizationError, "operation"):
            validate_contact_authorization_document(
                path,
                enrichment_run_id="enrich-1",
                source_discovery_run_id="discovery-1",
                operation=WEBSITE_CONTACT_ENRICHMENT,
                configuration_hash=self.configuration_hash,
                input_cohort_digest=self.cohort_digest,
                maximum_companies=1,
            )

    def test_v9_registry_remains_runtime_compatible_without_contact_tables(self):
        self.connection.close()
        raw = sqlite3.connect(self.database)
        raw.executescript(
            """DROP TABLE contact_observations;
               DROP TABLE contact_enrichment_runs;
               PRAGMA user_version=9;"""
        )
        raw.close()
        self.connection = open_registry(self.database)
        self.assertEqual(
            self.connection.execute("PRAGMA user_version").fetchone()[0], 9,
        )
