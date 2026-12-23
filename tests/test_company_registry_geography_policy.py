"""Offline Phase 3 qualification-policy and durable-binding coverage."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.discovery_adapter import AuthoritativeDiscoveryAdapter
from company_registry.maps_authoritative import AuthoritativeMapsSession
from company_registry.models import IdentityObservation
from company_registry.qualification import (
    BATCH03_QUALIFICATION_POLICY,
    DEFAULT_QUALIFICATION_POLICY,
    assess_maps_company,
    assess_run,
)
from company_registry.run_lease import RunResumeError
from company_registry.schema import SCHEMA_VERSION
from company_registry.storage import initialize_registry, open_registry
from utils.run_acceptance_budget import RunAcceptanceBudget


STAMP = "2026-11-02T10:00:00+00:00"
QUERIES = ["software company\tTunis\tTunisia"]


def qualifying_row(status_marker=True):
    row = {
        "title": "Phase Three Software",
        "category": "Software company",
        "about_desc": "Software development and IT services",
        "webpage": "https://phase-three.test",
        "phone_number": "+216 71 000 000",
        "address": "1 Avenue Habib Bourguiba, Tunis, Tunisia",
        "country": "Tunisia",
        "city": "Tunis",
    }
    if status_marker is not True:
        row["geography_validation"] = status_marker
    return row


class GeographyPolicyUnitTests(TestCase):
    def test_all_five_statuses_gate_both_purposes(self):
        for status in ("MATCH", "MISMATCH", "UNKNOWN", "AMBIGUOUS", "UNDECLARED"):
            with self.subTest(status=status):
                result = assess_maps_company(
                    qualifying_row(status),
                    policy=BATCH03_QUALIFICATION_POLICY,
                    geography_validation=status,
                    geography_validations=(status,),
                )
                expected = "ELIGIBLE" if status == "MATCH" else "REVIEW"
                self.assertEqual(result.employment_eligibility, expected)
                self.assertEqual(result.mission_eligibility, expected)

    def test_missing_and_malformed_values_fail_to_review(self):
        for aggregate in ("MISSING", "MALFORMED", "CONFLICTING"):
            with self.subTest(aggregate=aggregate):
                result = assess_maps_company(
                    qualifying_row(),
                    policy=BATCH03_QUALIFICATION_POLICY,
                    geography_validation=aggregate,
                    geography_validations=(aggregate,),
                )
                self.assertEqual(result.employment_eligibility, "REVIEW")
                self.assertEqual(result.mission_eligibility, "REVIEW")

    def test_legacy_policy_semantics_and_evidence_are_unchanged(self):
        baseline = assess_maps_company(qualifying_row())
        explicit = assess_maps_company(
            qualifying_row(), policy=DEFAULT_QUALIFICATION_POLICY,
        )
        self.assertEqual(baseline, explicit)
        self.assertEqual(baseline.employment_eligibility, "ELIGIBLE")
        self.assertEqual(baseline.mission_eligibility, "ELIGIBLE")
        self.assertNotIn("geography_validation", baseline.evidence)


class GeographyPolicyPersistenceTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database)
        self.adapter = AuthoritativeDiscoveryAdapter(self.database)

    def add_run(self, run_id):
        connection = open_registry(self.database)
        connection.execute(
            """INSERT INTO discovery_runs
               (run_id, run_type, status, started_at, created_at)
               VALUES (?, 'SCRAPE', 'RUNNING', ?, ?)""",
            (run_id, STAMP, STAMP),
        )
        connection.commit()
        connection.close()

    def observation(self, key, status_marker=True, *, name="Phase Three Software"):
        row = qualifying_row(status_marker)
        row["title"] = name
        return IdentityObservation(
            source_system="GOOGLE_MAPS",
            source_record_key=key,
            observed_at=STAMP,
            name=name,
            website_url=row["webpage"],
            phone=row["phone_number"],
            address=row["address"],
            raw_payload=row,
        )

    def assessments(self, run_id, policy=BATCH03_QUALIFICATION_POLICY):
        assess_run(self.database, run_id, policy=policy, assessed_at=STAMP)
        connection = open_registry(self.database)
        rows = connection.execute(
            """SELECT assessment.* FROM qualification_assessments assessment
                 JOIN discovery_run_decisions decision
                   ON decision.decision_id=assessment.decision_id
                WHERE decision.run_id=? AND assessment.policy_version=?
                ORDER BY assessment.assessment_id""",
            (run_id, policy.version),
        ).fetchall()
        connection.close()
        return [dict(row) for row in rows]

    def test_persisted_status_is_used_and_missing_or_malformed_fail_closed(self):
        cases = (("match", "MATCH", "ELIGIBLE"),
                 ("missing", True, "REVIEW"),
                 ("malformed", "nearby", "REVIEW"),
                 ("nonscalar", ["MATCH"], "REVIEW"))
        for run_id, marker, expected in cases:
            with self.subTest(run_id=run_id):
                self.add_run(run_id)
                self.adapter.commit(run_id, self.observation(run_id, marker))
                row = self.assessments(run_id)[0]
                self.assertEqual(row["employment_eligibility"], expected)
                self.assertEqual(row["mission_eligibility"], expected)
                evidence = json.loads(row["evidence_json"])
                if expected == "REVIEW":
                    self.assertNotEqual(evidence["geography_validation"], "MATCH")

    def test_multi_observation_aggregation_is_order_independent_and_conservative(self):
        cases = (
            ("match-mismatch", ("MATCH", "MISMATCH")),
            ("mismatch-match", ("MISMATCH", "MATCH")),
            ("unknown-match", ("UNKNOWN", "MATCH")),
            ("multiple-conflicts", ("MATCH", "UNKNOWN", "AMBIGUOUS")),
        )
        for run_id, statuses in cases:
            with self.subTest(run_id=run_id):
                self.add_run(run_id)
                company_ids = []
                for index, status in enumerate(statuses):
                    decision = self.adapter.commit(
                        run_id, self.observation(f"{run_id}-{index}", status),
                    )
                    company_ids.append(decision.resolution.company_id)
                self.assertEqual(len(set(company_ids)), 1)
                rows = self.assessments(run_id)
                self.assertTrue(rows)
                self.assertTrue(all(
                    row["employment_eligibility"] == "REVIEW"
                    and row["mission_eligibility"] == "REVIEW"
                    for row in rows
                ))
                for row in rows:
                    evidence = json.loads(row["evidence_json"])
                    self.assertEqual(evidence["geography_validation"], "CONFLICTING")
                    self.assertEqual(
                        evidence["company_geography_validations"],
                        sorted(set(statuses)),
                    )

    def test_existing_company_rediscovered_uses_current_run_evidence(self):
        self.add_run("historical")
        original = self.adapter.commit(
            "historical", self.observation("original", True),
        )
        self.add_run("batch03")
        rediscovered = self.adapter.commit(
            "batch03", self.observation("rediscovered", "UNKNOWN"),
        )
        self.assertEqual(original.resolution.company_id, rediscovered.resolution.company_id)
        row = self.assessments("batch03")[0]
        self.assertEqual(row["employment_eligibility"], "REVIEW")
        self.assertEqual(row["mission_eligibility"], "REVIEW")

    def test_historical_assessment_is_not_rewritten(self):
        self.add_run("history")
        self.adapter.commit("history", self.observation("history", True))
        old = self.assessments("history", DEFAULT_QUALIFICATION_POLICY)[0]
        self.assessments("history", BATCH03_QUALIFICATION_POLICY)
        connection = open_registry(self.database)
        preserved = dict(connection.execute(
            "SELECT * FROM qualification_assessments WHERE assessment_id=?",
            (old["assessment_id"],),
        ).fetchone())
        connection.close()
        self.assertEqual(preserved, old)

    def test_policy_is_in_configuration_hash_and_resume_rejects_change_before_mutation(self):
        fresh = AuthoritativeMapsSession(
            self.database, self.exports, run_id="bound", new_company_limit=2,
            qualification_policy_version=BATCH03_QUALIFICATION_POLICY.version,
        )
        fresh.configure_queries(QUERIES)
        fresh.fail("INTERRUPTED")
        connection = open_registry(self.database)
        before = dict(connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='bound'"
        ).fetchone())
        connection.close()

        changed = AuthoritativeMapsSession(
            self.database, self.exports, resume_run_id="bound", new_company_limit=2,
            qualification_policy_version=DEFAULT_QUALIFICATION_POLICY.version,
        )
        with self.assertRaises(RunResumeError):
            changed.configure_queries(QUERIES)
        connection = open_registry(self.database)
        after_rejection = dict(connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id='bound'"
        ).fetchone())
        connection.close()
        self.assertEqual(after_rejection, before)

        matching = AuthoritativeMapsSession(
            self.database, self.exports, resume_run_id="bound", new_company_limit=2,
            qualification_policy_version=BATCH03_QUALIFICATION_POLICY.version,
        )
        matching.configure_queries(QUERIES)
        matching.fail("INTERRUPTED")

    def test_schema_v10_deduplication_and_new_budget_are_unchanged(self):
        self.assertEqual(SCHEMA_VERSION, 11)
        session = AuthoritativeMapsSession(
            self.database, self.exports, run_id="budget", new_company_limit=1,
            qualification_policy_version=BATCH03_QUALIFICATION_POLICY.version,
        )
        session.configure_queries(QUERIES)
        budget = RunAcceptanceBudget(1)
        observation = self.observation("budget-company", "MATCH")
        self.assertEqual(session.resolve(observation, budget).outcome, "new")
        self.assertEqual(session.resolve(observation, budget).outcome, "same_run")
        snapshot = session.budget_snapshot()
        self.assertEqual(snapshot.committed_new, 1)
        self.assertEqual(snapshot.remaining_capacity, 0)
        session.fail("INTERRUPTED")
