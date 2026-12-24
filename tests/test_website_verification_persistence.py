"""Focused offline WV-02.1B persistence and authorization contracts."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.normalization import canonical_json, payload_hash
from company_registry.storage import initialize_registry, migrate_registry, open_registry
from company_registry.website_verification_evidence import (
    complete_website_verification_run,
    record_website_verification_observation,
    start_website_verification_run,
    website_verification_input_cohort_digest,
)
from utils.website_verification import (
    CandidateIdentity,
    CandidateIdentityAuthority,
    CandidateIdentitySource,
    IDENTITY_HANDOFF_POLICY_VERSION,
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    classify_website_verification,
    extract_website_evidence,
)
from utils.website_verification_authorization import (
    AUTHORIZATION_FORMAT_VERSION,
    OFFICIAL_WEBSITE_PROVIDER,
    SUPPORTED_POLICY_REFERENCE,
    WEBSITE_VERIFICATION_OPERATION,
    ValidatedWebsiteVerificationAuthorization,
    WebsiteVerificationAuthorizationError,
    validate_website_verification_authorization_document,
)


STAMP = "2026-12-23T12:00:00+00:00"
RESULT_KEY = "a" * 64


class WebsiteVerificationPersistenceTests(TestCase):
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
               (run_id, run_type, status, started_at, finished_at, created_at,
                updated_at) VALUES ('source-1', 'SCRAPE', 'SUCCESS', ?, ?, ?, ?)""",
            (STAMP, STAMP, STAMP, STAMP),
        )
        self.connection.execute(
            """INSERT INTO discovery_run_queries
               (run_id, query_index, query_text, created_at, updated_at,
                query_status) VALUES ('source-1', 0, 'acme tunisia', ?, ?,
                'COMPLETED')""",
            (STAMP, STAMP),
        )
        self.connection.execute(
            """INSERT INTO discovery_run_query_results
               (run_id, query_index, result_key, first_discovered_at,
                last_observed_at) VALUES ('source-1', 0, ?, ?, ?)""",
            (RESULT_KEY, STAMP, STAMP),
        )
        self.connection.commit()
        self.candidates = ((0, RESULT_KEY),)
        self.configuration = {
            "target_country": "Tunisia", "target_city": "",
            "identity_policy": IDENTITY_HANDOFF_POLICY_VERSION,
        }
        self.configuration_hash = payload_hash(self.configuration)
        self.cohort_digest = website_verification_input_cohort_digest(
            "source-1", self.candidates,
        )

    def authorization(self):
        return ValidatedWebsiteVerificationAuthorization(
            authorization_id="authorization-1",
            verification_run_id="verify-1",
            source_discovery_run_id="source-1",
            document_hash="b" * 64,
            scope_hash="c" * 64,
            approval_reference="offline-approval",
            policy_reference=SUPPORTED_POLICY_REFERENCE,
            issued_at=STAMP,
            expires_at="2026-12-24T12:00:00+00:00",
            provider=OFFICIAL_WEBSITE_PROVIDER,
            operation=WEBSITE_VERIFICATION_OPERATION,
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            maximum_candidates=1,
            evidence_version=WEBSITE_EVIDENCE_VERSION,
            classifier_version=WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
        )

    def start(self):
        start_website_verification_run(
            self.connection,
            verification_run_id="verify-1",
            source_discovery_run_id="source-1",
            candidates=self.candidates,
            configuration=self.configuration,
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            authorization=self.authorization(),
            started_at=STAMP,
        )

    @staticmethod
    def evidence_and_classification(html="<title>Acme</title><address>Tunis, Tunisia</address>"):
        evidence = extract_website_evidence(
            html, source_url="https://acme.test/",
            candidate_identities=(CandidateIdentity(
                value="Acme",
                source=CandidateIdentitySource.OPERATOR_PROVIDED,
                provenance="offline-persistence-test",
                authority=CandidateIdentityAuthority.AUTHORITATIVE,
            ),),
        )
        return evidence, classify_website_verification(
            evidence, target_country="Tunisia",
        )

    def record(self, evidence=None, classification=None, observed_at=STAMP):
        if evidence is None or classification is None:
            evidence, classification = self.evidence_and_classification()
        return record_website_verification_observation(
            self.connection,
            verification_run_id="verify-1",
            source_discovery_run_id="source-1",
            query_index=0,
            result_key=RESULT_KEY,
            evidence=evidence,
            classification=classification,
            observed_at=observed_at,
        )

    def test_persists_linked_immutable_evidence_and_exact_replay(self):
        self.start()
        first = self.record()
        second = self.record(observed_at="2026-12-23T12:01:00+00:00")
        self.assertEqual(first, second)
        row = self.connection.execute(
            "SELECT * FROM website_verification_observations"
        ).fetchone()
        self.assertEqual(row["source_discovery_run_id"], "source-1")
        self.assertEqual(row["query_index"], 0)
        self.assertEqual(row["result_key"], RESULT_KEY)
        self.assertEqual(row["observed_at"], STAMP)
        self.assertEqual(len(row["evidence_hash"]), 64)
        self.assertLessEqual(len(row["evidence_json"]), 262144)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "UPDATE website_verification_observations SET decision='REVIEW'"
            )

    def test_duplicate_conflict_and_integrity_tampering_fail_closed(self):
        self.start()
        self.record()
        evidence, classification = self.evidence_and_classification(
            "<title>Different Company</title><address>Tunis, Tunisia</address>"
        )
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.record(evidence, classification)
        valid_evidence, valid_classification = self.evidence_and_classification()
        tampered = replace(valid_evidence, evidence_hash="f" * 64)
        with self.assertRaisesRegex(ValueError, "evidence hash mismatch"):
            self.record(tampered, valid_classification)

    def test_transaction_rolls_back_run_and_observation_on_failure(self):
        with self.assertRaises(ValueError):
            with self.connection:
                self.start()
                evidence, classification = self.evidence_and_classification()
                self.record(replace(evidence, evidence_hash="0" * 64), classification)
        self.assertEqual(self.connection.execute(
            "SELECT count(*) FROM website_verification_runs"
        ).fetchone()[0], 0)
        self.assertEqual(self.connection.execute(
            "SELECT count(*) FROM website_verification_observations"
        ).fetchone()[0], 0)

    def test_terminal_run_keeps_discovery_unchanged_and_rejects_more_evidence(self):
        self.start()
        before = dict(self.connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='source-1'"
        ).fetchone())
        complete_website_verification_run(
            self.connection, "verify-1", status="SUCCESS", finished_at=STAMP,
        )
        self.assertEqual(before, dict(self.connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='source-1'"
        ).fetchone()))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "active run"):
            self.record()

    def test_authorization_is_exact_and_expiry_is_fail_closed(self):
        now = datetime.now(timezone.utc)
        document = {
            "authorization_id": "offline-verification",
            "format_version": AUTHORIZATION_FORMAT_VERSION,
            "approval_reference": "offline-approval",
            "policy_reference": SUPPORTED_POLICY_REFERENCE,
            "provider": OFFICIAL_WEBSITE_PROVIDER,
            "operation": WEBSITE_VERIFICATION_OPERATION,
            "event_type": "START",
            "verification_run_id": "verify-1",
            "source_discovery_run_id": "source-1",
            "configuration_sha256": self.configuration_hash,
            "input_cohort_sha256": self.cohort_digest,
            "maximum_candidates": 1,
            "evidence_version": WEBSITE_EVIDENCE_VERSION,
            "classifier_version": WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }
        path = self.root / "authorization.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        validated = validate_website_verification_authorization_document(
            path,
            verification_run_id="verify-1",
            source_discovery_run_id="source-1",
            configuration_hash=self.configuration_hash,
            input_cohort_digest=self.cohort_digest,
            maximum_candidates=1,
        )
        self.assertEqual(validated.scope_hash, payload_hash({
            field: document[field]
            for field in sorted(set(document) - {
                "authorization_id", "approval_reference", "issued_at", "expires_at",
            })
        }))
        for field, old_value in (
            ("evidence_version", "website-evidence-v2"),
            ("classifier_version", "website-verification-v2"),
            ("policy_reference", "website-verification-provider-policy-v1"),
        ):
            with self.subTest(field=field):
                original = document[field]
                document[field] = old_value
                path.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaisesRegex(
                    WebsiteVerificationAuthorizationError, field,
                ):
                    validate_website_verification_authorization_document(
                        path, verification_run_id="verify-1",
                        source_discovery_run_id="source-1",
                        configuration_hash=self.configuration_hash,
                        input_cohort_digest=self.cohort_digest,
                        maximum_candidates=1,
                    )
                document[field] = original
        document["maximum_candidates"] = 2
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(WebsiteVerificationAuthorizationError, "maximum_candidates"):
            validate_website_verification_authorization_document(
                path, verification_run_id="verify-1",
                source_discovery_run_id="source-1",
                configuration_hash=self.configuration_hash,
                input_cohort_digest=self.cohort_digest,
                maximum_candidates=1,
            )
        document["maximum_candidates"] = 1
        document["expires_at"] = (now - timedelta(seconds=1)).isoformat()
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(WebsiteVerificationAuthorizationError, "expired"):
            validate_website_verification_authorization_document(
                path, verification_run_id="verify-1",
                source_discovery_run_id="source-1",
                configuration_hash=self.configuration_hash,
                input_cohort_digest=self.cohort_digest,
                maximum_candidates=1,
            )

    def test_v10_migrates_and_v8_v9_v10_remain_runtime_compatible(self):
        self.connection.close()
        raw = sqlite3.connect(self.database)
        raw.executescript(
            """DROP TABLE website_verification_observations;
               DROP TABLE website_verification_candidates;
               DROP TABLE website_verification_runs;
               PRAGMA user_version=10;"""
        )
        raw.close()
        migrate_registry(self.database)
        migrated = open_registry(self.database)
        self.assertEqual(migrated.execute("PRAGMA user_version").fetchone()[0], 11)
        migrated.close()

        for version in (8, 9, 10):
            with self.subTest(version=version):
                path = self.root / f"compat-{version}.db"
                initialize_registry(path)
                raw = sqlite3.connect(path)
                raw.executescript(
                    """DROP TABLE website_verification_observations;
                       DROP TABLE website_verification_candidates;
                       DROP TABLE website_verification_runs;"""
                )
                if version < 10:
                    raw.executescript(
                        """DROP TABLE contact_observations;
                           DROP TABLE contact_enrichment_runs;"""
                    )
                if version < 9:
                    raw.executescript(
                        """DROP TABLE discovery_result_classifications;
                           DROP TABLE discovery_run_authorizations;
                           DROP TABLE discovery_run_metadata;"""
                    )
                raw.execute(f"PRAGMA user_version={version}")
                raw.close()
                compatible = open_registry(path)
                self.assertEqual(
                    compatible.execute("PRAGMA user_version").fetchone()[0], version,
                )
                compatible.close()

    def test_historical_v2_observation_remains_readable_and_immutable(self):
        historical_evidence = {
            "evidence_version": "website-evidence-v2",
            "source_url": "https://acme.test/",
            "normalized_domain": "acme.test",
            "http_status": 200,
            "transport_error": "",
            "identity": [], "organizations": [], "addresses": [], "branches": [],
        }
        evidence_hash = payload_hash(historical_evidence)
        with self.connection:
            self.connection.execute(
                """INSERT INTO website_verification_runs
                   (verification_run_id, source_discovery_run_id, provider,
                    operation, status, configuration_json, configuration_hash,
                    input_cohort_digest, maximum_candidates, evidence_version,
                    classifier_version, authorization_id,
                    authorization_document_hash, authorization_scope_hash,
                    approval_reference, policy_reference,
                    authorization_issued_at, authorization_expires_at,
                    started_at, created_at, updated_at)
                   VALUES ('historical-v2', 'source-1', 'OFFICIAL_WEBSITE',
                    'WEBSITE_VERIFICATION', 'RUNNING', '{}', ?, ?, 1,
                    'website-evidence-v2', 'website-verification-v2',
                    'historical-auth', ?, ?, 'historical-offline',
                    'website-verification-provider-policy-v1', ?, ?, ?, ?, ?)""",
                (
                    payload_hash({}), self.cohort_digest, "1" * 64, "2" * 64,
                    STAMP, "2026-12-24T12:00:00+00:00", STAMP, STAMP, STAMP,
                ),
            )
            self.connection.execute(
                """INSERT INTO website_verification_candidates
                   (verification_run_id, source_discovery_run_id, query_index,
                    result_key, created_at)
                   VALUES ('historical-v2', 'source-1', 0, ?, ?)""",
                (RESULT_KEY, STAMP),
            )
            self.connection.execute(
                """INSERT INTO website_verification_observations
                   (observation_id, verification_run_id, source_discovery_run_id,
                    query_index, result_key, source_url, normalized_domain,
                    evidence_version, classifier_version, decision,
                    reason_codes_json, evidence_json, evidence_hash,
                    observation_hash, observed_at, created_at)
                   VALUES ('historical-observation-v2', 'historical-v2',
                    'source-1', 0, ?, 'https://acme.test/', 'acme.test',
                    'website-evidence-v2', 'website-verification-v2', 'REVIEW',
                    '["INSUFFICIENT_IDENTITY_EVIDENCE"]', ?, ?, ?, ?, ?)""",
                (
                    RESULT_KEY, canonical_json(historical_evidence), evidence_hash,
                    "3" * 64, STAMP, STAMP,
                ),
            )
            complete_website_verification_run(
                self.connection, "historical-v2", status="SUCCESS", finished_at=STAMP,
            )
        row = self.connection.execute(
            "SELECT evidence_version, classifier_version, evidence_json "
            "FROM website_verification_observations "
            "WHERE observation_id='historical-observation-v2'"
        ).fetchone()
        self.assertEqual(
            (row["evidence_version"], row["classifier_version"]),
            ("website-evidence-v2", "website-verification-v2"),
        )
        self.assertNotIn("candidate_identities", json.loads(row["evidence_json"]))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.connection.execute(
                "UPDATE website_verification_observations SET decision='ACCEPT' "
                "WHERE observation_id='historical-observation-v2'"
            )
    CandidateIdentity,
    CandidateIdentityAuthority,
    CandidateIdentitySource,
