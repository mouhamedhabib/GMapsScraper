"""Offline GS02-IMP-13 explicit contact and combined export contracts."""

from __future__ import annotations

from csv import DictReader
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.contact_exports import (
    CONTACT_EXPORT_FIELDS,
    export_contact_evidence,
    verify_contact_export,
)
from company_registry.discovery_adapter import AuthoritativeDiscoveryAdapter
from company_registry.models import IdentityObservation
from company_registry.storage import initialize_registry, open_registry
from company_registry.unified_export import (
    COMBINED_EXPORT_FIELDS,
    UNIFIED_EXPORT_FIELDS,
    export_unified_leads,
    verify_unified_export,
)


STAMP = "2026-12-23T12:00:00+00:00"


class ContactExportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.output = self.root / "exports"
        initialize_registry(self.database)
        connection = open_registry(self.database)
        connection.execute(
            """INSERT INTO discovery_runs
               (run_id, run_type, status, started_at, created_at)
               VALUES ('discovery-1', 'SCRAPE', 'RUNNING', ?, ?)""",
            (STAMP, STAMP),
        )
        connection.commit()
        connection.close()
        adapter = AuthoritativeDiscoveryAdapter(self.database)
        decision = adapter.commit(
            "discovery-1",
            IdentityObservation(
                source_system="GOOGLE_SEARCH",
                source_record_key="acme.test",
                observed_at=STAMP,
                name="Acme",
                website_url="https://acme.test",
                raw_payload={
                    "company_name": "Acme",
                    "website": "https://acme.test",
                    "source_query": "software Tunis",
                },
            ),
        )
        self.company_id = decision.resolution.company_id
        connection = open_registry(self.database)
        connection.execute(
            "UPDATE discovery_runs SET status='SUCCESS', finished_at=? "
            "WHERE run_id='discovery-1'",
            (STAMP,),
        )
        connection.commit()
        connection.close()
        self._add_enrichment("direct-1", "SUCCESS", "DIRECT_WEBSITE")
        self._add_enrichment("fallback-1", "SUCCESS", "GOOGLE_EMAIL_FALLBACK")

    def _add_enrichment(
        self,
        run_id: str,
        status: str,
        method: str,
        *,
        source_run_id: str = "discovery-1",
    ) -> None:
        operation = (
            "WEBSITE_CONTACT_ENRICHMENT"
            if method == "DIRECT_WEBSITE" else "GOOGLE_EMAIL_FALLBACK"
        )
        provider = "DIRECT_WEBSITE" if method == "DIRECT_WEBSITE" else "GOOGLE_SEARCH"
        contact = "info@acme.test" if method == "DIRECT_WEBSITE" else "acme@gmail.com"
        classification = "ACCEPT" if method == "DIRECT_WEBSITE" else "REVIEW"
        connection = open_registry(self.database)
        connection.execute(
            """INSERT INTO contact_enrichment_runs
               (enrichment_run_id, source_discovery_run_id, provider, operation,
                status, configuration_json, configuration_hash,
                input_cohort_digest, authorization_id,
                authorization_document_hash, authorization_scope_hash,
                approval_reference, policy_reference, authorization_issued_at,
                authorization_expires_at, started_at, finished_at, created_at,
                updated_at)
               VALUES (?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?,
                       'offline-approval', 'offline-policy', ?, ?, ?, ?, ?, ?)""",
            (
                run_id, source_run_id, provider, operation, "RUNNING",
                "a" * 64, "b" * 64,
                f"authorization-{run_id}", "c" * 64, "d" * 64,
                STAMP, "2026-12-24T12:00:00+00:00", STAMP,
                None, STAMP, STAMP,
            ),
        )
        connection.execute(
            """INSERT INTO contact_observations
               (observation_id, enrichment_run_id, source_discovery_run_id,
                company_id, method, source_url, source_domain,
                normalized_contact_value, classification, reason_codes_json,
                evidence_hash, observed_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'acme.test', ?, ?, ?, ?, ?, ?)""",
            (
                f"observation-{run_id}", run_id, source_run_id,
                self.company_id, method,
                f"https://acme.test/{run_id}", contact, classification,
                json.dumps([f"reason-{run_id}"]), "e" * 64, STAMP, STAMP,
            ),
        )
        if status != "RUNNING":
            connection.execute(
                """UPDATE contact_enrichment_runs
                      SET status=?, finished_at=?, updated_at=?
                    WHERE enrichment_run_id=?""",
                (status, STAMP, STAMP, run_id),
            )
        connection.commit()
        connection.close()

    @staticmethod
    def _rows(result: dict) -> tuple[tuple[str, ...], list[dict]]:
        with result["csv"].open("r", newline="", encoding="utf-8-sig") as handle:
            reader = DictReader(handle)
            return tuple(reader.fieldnames or ()), list(reader)

    def test_contact_export_is_explicit_manifest_last_and_redacted_manifest(self):
        result = export_contact_evidence(
            self.database, ["fallback-1", "direct-1"], self.output,
        )
        fields, rows = self._rows(result)
        self.assertEqual(fields, CONTACT_EXPORT_FIELDS)
        self.assertEqual(len(rows), 2)
        self.assertTrue(verify_contact_export(result["manifest"])["valid"])
        manifest_text = result["manifest"].read_text(encoding="utf-8")
        self.assertNotIn("info@acme.test", manifest_text)
        self.assertNotIn("https://acme.test/direct-1", manifest_text)
        repeated = export_contact_evidence(
            self.database, ["direct-1", "fallback-1"], self.output,
        )
        self.assertTrue(repeated["reused"])

    def test_combined_export_requires_explicit_matching_successful_runs(self):
        discovery_only = export_unified_leads(
            self.database, ["discovery-1"], self.output,
        )
        fields, rows = self._rows(discovery_only)
        self.assertEqual(fields, UNIFIED_EXPORT_FIELDS)
        self.assertEqual(rows[0]["email"], "")

        combined = export_unified_leads(
            self.database,
            ["discovery-1"],
            self.output,
            enrichment_run_ids=["fallback-1", "direct-1"],
        )
        fields, rows = self._rows(combined)
        self.assertEqual(fields, COMBINED_EXPORT_FIELDS)
        self.assertEqual(rows[0]["email"], "info@acme.test")
        self.assertEqual(rows[0]["email_classification"], "ACCEPT")
        self.assertEqual(rows[0]["contact_enrichment_run_id"], "direct-1")
        self.assertEqual(combined["enrichment_run_ids"], ["direct-1", "fallback-1"])
        self.assertTrue(verify_unified_export(combined["manifest"])["valid"])

        with self.assertRaisesRegex(LookupError, "Unknown enrichment"):
            export_unified_leads(
                self.database, ["discovery-1"], self.output,
                enrichment_run_ids=["not-a-run"],
            )

    def test_non_success_and_source_mismatch_fail_closed(self):
        self._add_enrichment("running-1", "RUNNING", "DIRECT_WEBSITE")
        with self.assertRaisesRegex(ValueError, "SUCCESS"):
            export_contact_evidence(self.database, ["running-1"], self.output)

        connection = open_registry(self.database)
        connection.execute(
            """INSERT INTO discovery_runs
               (run_id, run_type, status, started_at, finished_at, created_at)
               VALUES ('other-discovery', 'SCRAPE', 'SUCCESS', ?, ?, ?)""",
            (STAMP, STAMP, STAMP),
        )
        connection.execute(
            """INSERT INTO run_companies
               (run_id, company_id, discovery_status, observed_at, created_at)
               VALUES ('other-discovery', ?, 'KNOWN', ?, ?)""",
            (self.company_id, STAMP, STAMP),
        )
        connection.commit()
        connection.close()
        self._add_enrichment(
            "other-direct", "SUCCESS", "DIRECT_WEBSITE",
            source_run_id="other-discovery",
        )
        with self.assertRaisesRegex(ValueError, "explicit unified source runs"):
            export_unified_leads(
                self.database, ["discovery-1"], self.output,
                enrichment_run_ids=["other-direct"],
            )

    def test_contact_publication_recovers_before_manifest_only(self):
        root = self.root / "recovery"

        def fail(point: str) -> None:
            if point == "before_manifest_publish":
                raise OSError("injected contact publication failure")

        with self.assertRaisesRegex(OSError, "injected"):
            export_contact_evidence(
                self.database, ["direct-1"], root, failure_injector=fail,
            )
        destination = next((root / "contact-evidence-v1").iterdir())
        self.assertTrue((destination / "contact_evidence.csv").is_file())
        self.assertFalse((destination / "contact_evidence.manifest.json").exists())
        recovered = export_contact_evidence(self.database, ["direct-1"], root)
        self.assertTrue(verify_contact_export(recovered["manifest"])["valid"])
