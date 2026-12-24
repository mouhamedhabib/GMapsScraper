"""Offline regression coverage for status-preserving terminal export recovery."""

from csv import DictReader
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.export_recovery import (
    ExportRecoveryConflictError,
    ExportRecoveryError,
    recover_terminal_run_exports,
)
from company_registry.exports import verify_run_exports
from company_registry.maps_authoritative import AuthoritativeMapsSession, maps_observation
from company_registry.qualification import BATCH03_QUALIFICATION_POLICY
from company_registry.storage import initialize_registry, open_registry
from local_release import main as local_release_main
from utils.run_acceptance_budget import RunAcceptanceBudget


POLICY = BATCH03_QUALIFICATION_POLICY.version
STAMP = "2026-12-15T09:00:00+00:00"
QUERIES = [
    "software company\tTunis\tTunisia",
    "engineering company\tSfax\tTunisia",
]


def company_row(index=1):
    return {
        "title": f"Recovery Company {index}",
        "category": "Software company",
        "about_desc": "Software engineering, consulting and employment services",
        "map_link": f"https://google.test/maps/data=!4m1!1sChIJ-Recovery-{index}",
        "webpage": f"https://recovery-{index}.test",
        "phone_number": f"+216 71 00 00 {index:02d}",
        "email": f"contact{index}@recovery.test",
        "address": f"{index} Recovery Street, Tunis, Tunisia",
        "country": "Tunisia",
        "city": "Tunis",
        "geography_validation": "MATCH",
    }


class TerminalExportRecoveryTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        initialize_registry(self.database, schema_version=10)

    def session(self, run_id, *, limit=1, exports=None):
        return AuthoritativeMapsSession(
            self.database,
            exports or self.root / f"original-{run_id}",
            run_id=run_id,
            new_company_limit=limit,
            max_new_per_query=2,
            qualification_policy_version=POLICY,
        )

    def add_company(self, session, *, index=1, query_index=0):
        return session.resolve(
            maps_observation(
                company_row(index),
                query=QUERIES[query_index],
                observed_at=STAMP,
            ),
            RunAcceptanceBudget(None),
            query_index=query_index,
        )

    def create_interrupted(self, run_id="interrupted", *, with_company=True):
        session = self.session(run_id)
        session.configure_queries(QUERIES)
        session.start_query(0)
        if with_company:
            self.add_company(session)
        session.finish_query(0, "COMPLETED")
        session.fail("INTERRUPTED")
        return session

    def status(self, run_id):
        connection = open_registry(self.database)
        try:
            return connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()[0]
        finally:
            connection.close()

    def recovery(self, run_id, destination=None, **kwargs):
        return recover_terminal_run_exports(
            self.database,
            run_id,
            destination or self.root / f"recovered-{run_id}",
            policy_version=POLICY,
            **kwargs,
        )

    def test_interrupted_target_reached_recovers_contacts_without_status_change(self):
        self.create_interrupted()
        destination = self.root / "recovered"
        result = self.recovery("interrupted", destination)

        self.assertEqual(result["publication"], "RECOVERED")
        self.assertEqual(result["committed_new"], 1)
        self.assertEqual(self.status("interrupted"), "INTERRUPTED")
        discovery = result["verified"]["discovery"]
        with Path(discovery["csv"]).open(newline="", encoding="utf-8") as handle:
            rows = list(DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["phone_number"], "+216 71 00 00 01")
        self.assertEqual(rows[0]["email"], "contact1@recovery.test")
        self.assertEqual(rows[0]["webpage"], "https://recovery-1.test")
        self.assertEqual(
            rows[0]["address"], "1 Recovery Street, Tunis, Tunisia",
        )
        self.assertEqual(rows[0]["country"], "Tunisia")
        self.assertEqual(rows[0]["city"], "Tunis")
        self.assertEqual(len(discovery["company_ids"]), 1)
        self.assertEqual(len(set(discovery["company_ids"])), 1)
        self.assertTrue(verify_run_exports(
            self.database, "interrupted", destination, policy_version=POLICY,
        ))

    def test_success_partial_and_fix02_warning_run_are_eligible(self):
        success = self.session("success", limit=2)
        success.configure_queries(QUERIES[:1])
        success.start_query(0)
        self.add_company(success)
        success.finish_query(0, "COMPLETED")
        success.complete(status="SUCCESS")

        partial = self.session("partial", limit=1)
        partial.configure_queries(QUERIES)
        partial.start_query(0)
        self.add_company(partial, index=2)
        partial.finish_query(0, "COMPLETED")
        partial.start_query(1)
        partial.finish_query(1, "FAILED")
        partial.complete(status="PARTIAL")

        for run_id, expected in (("success", "SUCCESS"), ("partial", "PARTIAL")):
            result = self.recovery(run_id)
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["verified"]["discovery"]["rows"], 1)
            self.assertEqual(result["verified"]["employment"]["rows"], 1)
            self.assertEqual(result["verified"]["mission"]["rows"], 1)
            self.assertEqual(self.status(run_id), expected)

    def test_zero_committed_companies_is_rejected(self):
        self.create_interrupted("empty", with_company=False)
        with self.assertRaisesRegex(ExportRecoveryError, "no committed NEW"):
            self.recovery("empty")

    def test_unassessed_interrupted_run_requires_explicit_policy_provenance(self):
        self.create_interrupted()
        with self.assertRaisesRegex(ExportRecoveryError, "qualification-policy"):
            recover_terminal_run_exports(
                self.database,
                "interrupted",
                self.root / "missing-policy",
            )

    def test_existing_verified_destination_is_idempotently_preserved(self):
        self.create_interrupted()
        destination = self.root / "recovered"
        first = self.recovery("interrupted", destination)
        snapshots = {
            path.name: path.read_bytes() for path in destination.iterdir()
        }
        second = self.recovery("interrupted", destination)
        self.assertEqual(first["publication"], "RECOVERED")
        self.assertEqual(second["publication"], "PRESERVED")
        self.assertEqual(
            snapshots,
            {path.name: path.read_bytes() for path in destination.iterdir()},
        )

    def test_conflicting_or_corrupted_destination_is_never_overwritten(self):
        self.create_interrupted()
        destination = self.root / "recovered"
        result = self.recovery("interrupted", destination)
        csv_path = Path(result["verified"]["discovery"]["csv"])
        csv_path.write_text("corrupt\n", encoding="utf-8")
        corrupted = csv_path.read_bytes()
        with self.assertRaises(ExportRecoveryConflictError):
            self.recovery("interrupted", destination)
        self.assertEqual(csv_path.read_bytes(), corrupted)

    def test_active_or_residual_writer_lease_is_rejected(self):
        self.create_interrupted()
        connection = open_registry(self.database)
        try:
            connection.execute(
                """UPDATE discovery_runs
                      SET lease_owner='writer', lease_expires_at=?
                    WHERE run_id='interrupted'""",
                ((datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ExportRecoveryError, "writer lease"):
            self.recovery("interrupted")

    def test_duplicate_observation_still_exports_one_company(self):
        session = self.session("duplicate")
        session.configure_queries(QUERIES[:1])
        session.start_query(0)
        first = self.add_company(session)
        second = self.add_company(session)
        self.assertEqual(
            first.decision.resolution.company_id,
            second.decision.resolution.company_id,
        )
        session.finish_query(0, "COMPLETED")
        session.fail("INTERRUPTED")
        result = self.recovery("duplicate")
        self.assertEqual(result["verified"]["discovery"]["rows"], 1)

    def test_interrupted_write_leaves_no_destination_and_retry_succeeds(self):
        self.create_interrupted()
        destination = self.root / "recovered"

        def fail(point):
            if point == "discovery:before_manifest_publish":
                raise RuntimeError("simulated interruption")

        with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
            self.recovery("interrupted", destination, failure_injector=fail)
        self.assertFalse(destination.exists())
        result = self.recovery("interrupted", destination)
        self.assertEqual(result["publication"], "RECOVERED")

    def test_foreign_key_integrity_failure_is_rejected(self):
        self.create_interrupted()
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("PRAGMA foreign_keys=OFF")
            observation_id = connection.execute(
                "SELECT observation_id FROM discovery_run_decisions "
                "WHERE run_id='interrupted'"
            ).fetchone()[0]
            connection.execute(
                "DELETE FROM discovery_observations WHERE observation_id=?",
                (observation_id,),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ExportRecoveryError, "foreign-key"):
            self.recovery("interrupted")

    def test_cli_recovery_does_not_launch_scraping_or_browser(self):
        self.create_interrupted()
        destination = self.root / "cli-recovered"
        with patch("local_release.execute_release") as execute:
            exit_code = local_release_main([
                "recover-exports",
                "--registry-path", str(self.database),
                "--run-id", "interrupted",
                "--recovery-destination", str(destination),
                "--qualification-policy", POLICY,
            ])
        self.assertEqual(exit_code, 0)
        execute.assert_not_called()
        self.assertTrue(destination.is_dir())
