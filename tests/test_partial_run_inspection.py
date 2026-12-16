"""Offline Phase 6 terminal-run inspection and continuation planning tests."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.maps_authoritative import (
    AuthoritativeMapsSession,
    maps_observation,
)
from company_registry.partial_inspection import inspect_terminal_run
from company_registry.qualification import BATCH03_QUALIFICATION_POLICY
from company_registry.run_lease import RunResumeError
from company_registry.storage import initialize_registry, open_registry
from local_release import main as local_release_main
from utils.run_acceptance_budget import RunAcceptanceBudget


STAMP = "2026-11-02T12:00:00+00:00"
QUERIES = [
    "software company\tTunis\tTunisia",
    "technology company\tSfax\tTunisia",
    "engineering company\tSousse\tTunisia",
    "consulting company\tBizerte\tTunisia",
]


def company_row(index=1):
    return {
        "title": f"Inspection Company {index}",
        "category": "Software development company",
        "about_desc": "Custom software engineering and systems integration",
        "map_link": (
            "https://www.google.com/maps/place/Inspection/"
            f"data=!4m1!1sChIJ-Inspect-{index}"
        ),
        "webpage": f"https://inspection-{index}.test",
        "phone_number": f"+216 71 {index:06d}",
        "address": "1 Avenue de Tunis, Tunis, Tunisia",
        "country": "Tunisia",
        "city": "Tunis",
        "geography_validation": "MATCH",
    }


class PartialRunInspectionTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database)

    def session(self, run_id, *, limit=5, per_query=2):
        return AuthoritativeMapsSession(
            self.database,
            self.exports,
            run_id=run_id,
            new_company_limit=limit,
            max_new_per_query=per_query,
            qualification_policy_version=BATCH03_QUALIFICATION_POLICY.version,
            query_delay_seconds=5,
            max_runtime_minutes=240,
            max_consecutive_query_failures=3,
        )

    def create_partial(self, run_id="partial-run"):
        session = self.session(run_id)
        session.configure_queries(QUERIES)
        budget = RunAcceptanceBudget(5)

        session.start_query(0)
        session.record_discovered_results(0, ["maps-result-1", "maps-result-2"])
        session.record_result_outcome(
            0, "maps-result-1", inspected=True, outcome="new",
        )
        session.record_result_outcome(
            0, "maps-result-2", inspected=True,
            rejection_reason="non_place_result_url",
        )
        decision = session.resolve(
            maps_observation(
                company_row(), query=QUERIES[0], observed_at=STAMP,
            ),
            budget,
            query_index=0,
        )
        self.assertEqual(decision.outcome, "new")
        session.finish_query(0, "COMPLETED")

        session.start_query(1)
        session.finish_query(1, "FAILED")
        session.start_query(3)
        session.finish_query(3, "VERIFICATION_ABORTED")
        session.complete(status="PARTIAL")
        return session

    def create_success(self, run_id="success-run"):
        session = self.session(run_id)
        session.configure_queries(QUERIES[:1])
        session.start_query(0)
        session.finish_query(0, "NO_RESULTS")
        session.complete(status="SUCCESS")
        return session

    def create_interrupted(self, run_id="interrupted-run"):
        session = self.session(run_id)
        session.configure_queries(QUERIES[:2])
        session.start_query(0)
        session.finish_query(0, "INTERRUPTED")
        session.fail("INTERRUPTED")
        return session

    def digest(self):
        return sha256(self.database.read_bytes()).hexdigest()

    def status(self, run_id):
        connection = open_registry(self.database)
        try:
            return connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()[0]
        finally:
            connection.close()

    def test_partial_inspection_counts_exports_and_plan(self):
        self.create_partial()
        report = inspect_terminal_run(
            self.database, "partial-run", export_directory=self.exports,
        )

        self.assertEqual(report["run"]["status"], "PARTIAL")
        self.assertEqual(report["query_ledger"]["completed_query_indexes"], [0])
        self.assertEqual(report["query_ledger"]["failed_query_indexes"], [1, 3])
        self.assertEqual(report["query_ledger"]["unattempted_query_indexes"], [2])
        self.assertEqual(report["query_ledger"]["manual_review_query_indexes"], [3])
        query = report["query_ledger"]["queries"][0]
        self.assertEqual(query["counters"]["results_discovered"], 2)
        self.assertEqual(query["counters"]["detail_pages_inspected"], 2)
        self.assertEqual(query["counters"]["rejected_results"], 1)
        self.assertEqual(query["counters"]["committed_new"], 1)
        self.assertEqual(
            query["result_rejection_reasons"], ["non_place_result_url"],
        )
        self.assertEqual(report["new_company_budget"], {
            "original_run_limit": 5,
            "committed_new_from_decisions": 1,
            "committed_new_from_query_ledger": 1,
            "ledger_matches_decisions": True,
            "original_run_remaining_target": 4,
            "target_reached": False,
        })
        self.assertEqual(report["exports"]["overall_status"], "VERIFIED")
        plan = report["continuation_plan"]
        self.assertTrue(plan["available"])
        self.assertTrue(plan["required_new_run_id"])
        self.assertFalse(plan["original_partial_run_resumable"])
        self.assertEqual(plan["retry_candidate_query_indexes"], [1])
        self.assertEqual(plan["unattempted_candidate_query_indexes"], [2])
        self.assertEqual(plan["manual_review_query_indexes"], [3])
        self.assertIsNone(plan["continuation_new_company_limit"])
        self.assertIsNone(plan["campaign_remaining_capacity"])
        self.assertEqual(
            report["original_configuration"]["qualification_policy"]["selected"],
            BATCH03_QUALIFICATION_POLICY.version,
        )
        resumed = AuthoritativeMapsSession(
            self.database,
            self.exports,
            resume_run_id="partial-run",
            new_company_limit=5,
            max_new_per_query=2,
            qualification_policy_version=BATCH03_QUALIFICATION_POLICY.version,
            query_delay_seconds=5,
            max_runtime_minutes=240,
            max_consecutive_query_failures=3,
        )
        with self.assertRaises(RunResumeError):
            resumed.configure_queries(QUERIES)

    def test_success_and_interrupted_inspection_preserve_terminal_rules(self):
        self.create_success()
        success = inspect_terminal_run(
            self.database, "success-run", export_directory=self.exports,
        )
        self.assertFalse(success["continuation_plan"]["available"])
        self.assertFalse(success["continuation_plan"]["resume_original_run"])
        self.assertEqual(success["exports"]["overall_status"], "VERIFIED")

        self.create_interrupted()
        interrupted = inspect_terminal_run(
            self.database, "interrupted-run", export_directory=self.exports,
        )
        self.assertFalse(interrupted["continuation_plan"]["available"])
        self.assertTrue(interrupted["continuation_plan"]["resume_original_run"])
        self.assertEqual(
            interrupted["exports"]["overall_status"],
            "INCOMPLETE_OR_INVALID",
        )
        self.assertEqual(self.status("success-run"), "SUCCESS")
        self.assertEqual(self.status("interrupted-run"), "INTERRUPTED")

    def test_missing_run_and_malformed_ledger_fail_closed(self):
        with self.assertRaisesRegex(LookupError, "Unknown discovery run"):
            inspect_terminal_run(self.database, "missing")

        self.create_partial("malformed")
        connection = open_registry(self.database)
        try:
            connection.execute(
                "DELETE FROM discovery_run_queries "
                "WHERE run_id='malformed' AND query_index=1"
            )
            connection.commit()
        finally:
            connection.close()
        report = inspect_terminal_run(self.database, "malformed")
        self.assertFalse(report["query_ledger"]["healthy"])
        self.assertFalse(report["continuation_plan"]["available"])
        self.assertTrue(report["query_ledger"]["issues"])

    def test_missing_and_invalid_exports_are_reported_without_regeneration(self):
        self.create_partial()
        missing = self.exports / "qualified_mission_leads_partial-run.manifest.json"
        missing.unlink()
        report = inspect_terminal_run(
            self.database, "partial-run", export_directory=self.exports,
        )
        self.assertEqual(
            report["exports"]["artifacts"]["mission"]["status"], "MISSING",
        )
        discovery = self.exports / "new_companies_partial-run.csv"
        discovery.write_text("corrupted\n", encoding="utf-8")
        report = inspect_terminal_run(
            self.database, "partial-run", export_directory=self.exports,
        )
        self.assertEqual(
            report["exports"]["artifacts"]["discovery"]["status"], "INVALID",
        )
        self.assertFalse(missing.exists())

    def test_inspection_is_read_only_hash_stable_and_starts_no_subprocess(self):
        self.create_partial()
        before_hash = self.digest()
        before_status = self.status("partial-run")
        with patch("subprocess.run") as run, patch("subprocess.Popen") as popen:
            report = inspect_terminal_run(
                self.database, "partial-run", export_directory=self.exports,
            )
        self.assertEqual(self.digest(), before_hash)
        self.assertEqual(self.status("partial-run"), before_status)
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(report["inspection_mode"], "read_only")
        self.assertEqual(report["safety"]["database_writes"], False)
        self.assertEqual(report["safety"]["queries_executed"], False)

    def test_operator_command_prints_plan_without_backup_or_execution(self):
        self.create_partial()
        with patch("builtins.print") as output, patch(
            "local_release.create_verified_backup"
        ) as backup, patch("local_release.subprocess.run") as runner:
            result = local_release_main([
                "inspect",
                "--registry-path", str(self.database),
                "--run-id", "partial-run",
                "--export-directory", str(self.exports),
                "--format", "json",
            ])
        self.assertEqual(result, 0)
        payload = json.loads(output.call_args.args[0])
        self.assertEqual(payload["run"]["status"], "PARTIAL")
        self.assertTrue(payload["continuation_plan"]["required_new_run_id"])
        backup.assert_not_called()
        runner.assert_not_called()

    def test_hash_only_configuration_is_not_invented(self):
        self.create_partial()
        report = inspect_terminal_run(self.database, "partial-run")
        unavailable = report["original_configuration"]["hash_only_unavailable_fields"]
        self.assertIn("max_runtime_minutes", unavailable)
        self.assertEqual(
            report["continuation_plan"]["runtime_configuration"],
            "UNAVAILABLE_HASH_ONLY",
        )
        self.assertEqual(
            report["continuation_plan"]["campaign_budget_status"],
            "AMBIGUOUS_REQUIRES_OPERATOR_DECISION",
        )
        self.assertIn(
            "existing schema-v8 identity resolution",
            report["continuation_plan"]["deduplication_semantics"],
        )
