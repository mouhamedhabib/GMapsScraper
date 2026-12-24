"""Offline GS02-IMP-06 Search resume and orphan-recovery contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.discovery_adapter import RegistryUnavailableError
from company_registry.maps_authoritative import AuthoritativeMapsSession, maps_observation
from company_registry.run_lease import (
    ActiveRunLeaseError,
    RunResumeError,
)
from company_registry.search_authoritative import (
    AuthoritativeSearchSession,
    search_observation,
)
from company_registry.search_run_recovery import reconcile_orphaned_search_run
from company_registry.storage import initialize_registry, open_registry
from utils.google_search_discovery import run_search_discovery
from utils.run_acceptance_budget import RunAcceptanceBudget
from utils.search_run_config import build_search_run_configuration
from utils.provider_authorization import validate_provider_authorization_document
from tests.search_authorization_support import write_search_authorization


CONFIG_HASH = "c" * 64
QUERIES = ("software Tunis", "software Sousse")
STAMP = "2026-12-22T20:00:00+00:00"


class OfflineDriver:
    def quit(self):
        pass


def candidate(
    index: int,
    *,
    domain: str | None = None,
    name: str | None = None,
):
    return search_observation(
        {
            "company_name": name or f"Resume Company {index}",
            "source_url": f"https://{domain or f'resume-{index}.test'}/about",
            "source_query": QUERIES[0],
        },
        query=QUERIES[0],
        observed_at=STAMP,
    )


class SearchResumeRecoveryTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        self.query_file = self.root / "queries.txt"
        self.query_file.write_text("\n".join(QUERIES) + "\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)

    def session(self, run_id: str, **options) -> AuthoritativeSearchSession:
        return AuthoritativeSearchSession(
            self.database,
            self.exports / run_id,
            run_id=run_id,
            run_configuration_hash=CONFIG_HASH,
            queries=QUERIES,
            new_company_limit=options.pop("new_company_limit", 2),
            max_new_per_query=options.pop("max_new_per_query", 1),
            **options,
        )

    def resume(self, run_id: str, **options) -> AuthoritativeSearchSession:
        return AuthoritativeSearchSession(
            self.database,
            self.exports / run_id,
            resume_run_id=run_id,
            run_configuration_hash=options.pop("run_configuration_hash", CONFIG_HASH),
            queries=options.pop("queries", QUERIES),
            new_company_limit=options.pop("new_company_limit", 2),
            max_new_per_query=options.pop("max_new_per_query", 1),
            **options,
        )

    def row(self, run_id: str):
        connection = open_registry(self.database)
        try:
            return dict(connection.execute(
                "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone())
        finally:
            connection.close()

    def query_rows(self, run_id: str):
        connection = open_registry(self.database)
        try:
            return [tuple(item) for item in connection.execute(
                "SELECT query_index, query_text, query_status, attempt_count "
                "FROM discovery_run_queries WHERE run_id=? ORDER BY query_index",
                (run_id,),
            )]
        finally:
            connection.close()

    def expire(self, run_id: str):
        connection = open_registry(self.database)
        try:
            connection.execute(
                "UPDATE discovery_runs SET lease_expires_at=? WHERE run_id=?",
                ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), run_id),
            )
            connection.commit()
        finally:
            connection.close()

    def reconcile(self, run_id: str, **options):
        return reconcile_orphaned_search_run(
            self.database,
            run_id,
            options.pop("owner", "search-recovery"),
            expected_config_hash=options.pop("expected_config_hash", CONFIG_HASH),
            expected_new_company_limit=options.pop(
                "expected_new_company_limit", 2,
            ),
            expected_max_new_per_query=options.pop(
                "expected_max_new_per_query", 1,
            ),
            expected_queries=options.pop("expected_queries", QUERIES),
            **options,
        )

    def test_resume_requires_exact_interrupted_configuration_and_ledger(self):
        session = self.session("exact")
        session.fail("INTERRUPTED")
        before = self.row("exact")

        cases = (
            {"run_configuration_hash": "d" * 64},
            {"new_company_limit": 3},
            {"max_new_per_query": 2},
            {"queries": tuple(reversed(QUERIES))},
        )
        for options in cases:
            with self.subTest(options=options), self.assertRaises(RunResumeError):
                self.resume("exact", **options)

        after = self.row("exact")
        self.assertEqual(after["status"], before["status"])
        self.assertIsNone(after["lease_owner"])
        resumed = self.resume("exact", lease_owner="exact-owner")
        self.assertEqual(resumed.recovery_checkpoint.budget.remaining_capacity, 2)
        resumed.fail("INTERRUPTED")

    def test_terminal_states_and_running_takeover_are_rejected(self):
        terminal = self.session("terminal")
        terminal.fail("FAILED")
        for status in ("FAILED", "PARTIAL", "SUCCESS"):
            connection = open_registry(self.database)
            try:
                connection.execute(
                    "UPDATE discovery_runs SET status=? WHERE run_id='terminal'",
                    (status,),
                )
                connection.commit()
            finally:
                connection.close()
            with self.subTest(status=status), self.assertRaises(RunResumeError):
                self.resume("terminal")

        running = self.session("running")
        with self.assertRaises(RunResumeError):
            self.resume("running")
        self.expire("running")
        with self.assertRaises(RunResumeError):
            self.resume("running")
        running.release_lease()

    def test_orphan_reconciliation_protects_active_writer_and_is_idempotent(self):
        session = self.session("orphan")
        session.start_query(0)
        with self.assertRaises(ActiveRunLeaseError):
            self.reconcile("orphan")

        self.expire("orphan")
        with self.assertRaises(RunResumeError):
            self.reconcile("orphan", expected_config_hash="d" * 64)
        self.assertEqual(self.row("orphan")["status"], "RUNNING")
        self.assertEqual(self.query_rows("orphan")[0][2], "RUNNING")

        result = self.reconcile("orphan")
        self.assertFalse(result.already_interrupted)
        self.assertEqual(result.interrupted_query_count, 1)
        self.assertEqual(self.row("orphan")["status"], "INTERRUPTED")
        self.assertIsNone(self.row("orphan")["lease_owner"])
        self.assertEqual(self.query_rows("orphan")[0][2], "INTERRUPTED")

        repeated = self.reconcile("orphan", owner="second-recovery")
        self.assertTrue(repeated.already_interrupted)
        self.assertEqual(repeated.interrupted_query_count, 0)
        self.assertEqual(self.query_rows("orphan")[0][3], 1)

    def test_orphan_reconciliation_rolls_back_every_injected_crash_point(self):
        for index, point in enumerate((
            "after_recovery_lease_acquired",
            "after_stale_queries_interrupted",
            "before_reconciliation_commit",
        )):
            run_id = f"rollback-{index}"
            session = self.session(run_id)
            session.start_query(0)
            self.expire(run_id)
            before = self.row(run_id)

            def fail(current, expected=point):
                if current == expected:
                    raise RuntimeError(f"crash at {expected}")

            with self.subTest(point=point), self.assertRaisesRegex(
                RuntimeError, "crash at",
            ):
                self.reconcile(run_id, failure_injector=fail)

            after = self.row(run_id)
            self.assertEqual(after["status"], "RUNNING")
            self.assertEqual(after["lease_owner"], before["lease_owner"])
            self.assertEqual(self.query_rows(run_id)[0][2], "RUNNING")

    def test_resume_restores_durable_budget_and_cross_source_identity(self):
        maps = AuthoritativeMapsSession(
            self.database, self.exports / "maps", run_id="maps-source",
        )
        mapped = maps.resolve(
            maps_observation(
                {
                    "title": "Maps Known Company",
                    "map_link": (
                        "https://google.com/maps/place/x/"
                        "data=!4m1!1sChIJ-Resume-Maps"
                    ),
                    "webpage": "https://maps-known.test/contact",
                    "phone_number": "+216 71 555 000",
                    "address": "1 Resume Street, Tunis",
                },
                query=QUERIES[0],
                observed_at=STAMP,
            ),
            RunAcceptanceBudget(None),
        )
        self.assertEqual(mapped.outcome, "new")

        session = self.session("budget", new_company_limit=2, max_new_per_query=2)
        self.assertEqual(session.resolve(candidate(1), query_index=0).outcome, "new")
        session.fail("INTERRUPTED")

        resumed = self.resume(
            "budget", new_company_limit=2, max_new_per_query=2,
        )
        checkpoint = resumed.recovery_checkpoint
        self.assertEqual(checkpoint.budget.committed_new, 1)
        self.assertEqual(checkpoint.budget.remaining_capacity, 1)
        self.assertEqual(
            resumed.resolve(candidate(1), query_index=0).outcome,
            "same_run",
        )
        self.assertEqual(
            resumed.resolve(
                candidate(
                    99,
                    domain="maps-known.test",
                    name="Maps Known Company",
                ),
                query_index=0,
            ).outcome,
            "known",
        )
        self.assertEqual(resumed.budget_snapshot().committed_new, 1)
        self.assertEqual(resumed.resolve(candidate(2), query_index=1).outcome, "new")
        self.assertTrue(resumed.budget_snapshot().exhausted)
        resumed.fail("INTERRUPTED")

    def test_runtime_skips_completed_query_and_retries_interrupted_query(self):
        first_calls = []

        def interrupted(_driver, query, *_args, **_kwargs):
            first_calls.append(query)
            if query == QUERIES[0]:
                return [], ""
            raise KeyboardInterrupt()

        common = {
            "discovery_mode": "authoritative-canary",
            "registry_database": self.database,
            "authoritative_export_directory": self.exports / "runtime",
            "query_file": self.query_file,
            "output_path": self.root / "legacy.csv",
            "limit": 2,
            "max_new_per_query": 1,
            "delay": 0,
            "driver_factory": lambda windowed=False: OfflineDriver(),
        }
        with patch("utils.google_search_discovery.search_query", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                run_search_discovery(
                    registry_run_id="runtime-resume",
                    provider_authorization_document=write_search_authorization(
                        self.root, query_file=self.query_file,
                        run_id="runtime-resume", limit=2,
                        max_new_per_query=1, delay=0,
                    ),
                    **common,
                )
        self.assertEqual(first_calls, list(QUERIES))
        self.assertEqual(self.row("runtime-resume")["status"], "INTERRUPTED")

        resumed_calls = []

        def resumed_search(_driver, query, *_args, **_kwargs):
            resumed_calls.append(query)
            return [{
                "company_name": "Recovered Company",
                "source_url": "https://recovered.test/about",
                "source_query": query,
            }], ""

        with patch(
            "utils.google_search_discovery.search_query", side_effect=resumed_search,
        ):
            result = run_search_discovery(
                registry_resume_run_id="runtime-resume",
                provider_authorization_document=write_search_authorization(
                    self.root, query_file=self.query_file,
                    run_id="runtime-resume", event_type="RESUME", limit=2,
                    max_new_per_query=1, delay=0,
                ),
                **common,
            )

        self.assertEqual(resumed_calls, [QUERIES[1]])
        self.assertEqual(result["run_outcome"].status.value, "SUCCESS")
        self.assertEqual(self.query_rows("runtime-resume"), [
            (0, QUERIES[0], "NO_RESULTS", 1),
            (1, QUERIES[1], "COMPLETED", 2),
        ])

    def test_zero_remaining_capacity_resumes_without_constructing_driver(self):
        configuration = build_search_run_configuration(
            self.query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=1,
            max_new_per_query=1,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
        )
        session = AuthoritativeSearchSession(
            self.database,
            self.exports / "zero",
            run_id="zero-capacity",
            run_configuration_hash=configuration.configuration_sha256,
            queries=QUERIES,
            new_company_limit=1,
            max_new_per_query=1,
            run_configuration=configuration.canonical_payload,
            provider_authorization=validate_provider_authorization_document(
                write_search_authorization(
                    self.root, query_file=self.query_file,
                    run_id="zero-capacity", limit=1,
                    max_new_per_query=1, delay=0,
                ),
                configuration=configuration, run_id="zero-capacity",
                event_type="START",
            ),
        )
        self.assertEqual(session.resolve(candidate(10), query_index=0).outcome, "new")
        session.fail("INTERRUPTED")

        driver_factory = Mock(side_effect=AssertionError("driver must not start"))
        result = run_search_discovery(
            discovery_mode="authoritative-canary",
            registry_database=self.database,
            registry_resume_run_id="zero-capacity",
            authoritative_export_directory=self.exports / "zero",
            query_file=self.query_file,
            output_path=self.root / "legacy.csv",
            limit=1,
            max_new_per_query=1,
            delay=0,
            timeout=15,
            provider_authorization_document=write_search_authorization(
                self.root, query_file=self.query_file,
                run_id="zero-capacity", event_type="RESUME", limit=1,
                max_new_per_query=1, delay=0, timeout=15,
            ),
            driver_factory=driver_factory,
        )

        driver_factory.assert_not_called()
        self.assertEqual(result["run_outcome"].status.value, "SUCCESS")
        self.assertEqual(self.row("zero-capacity")["status"], "SUCCESS")

    def test_resumed_owner_is_fenced_after_ownership_loss(self):
        session = self.session("fenced")
        session.fail("INTERRUPTED")
        resumed = self.resume("fenced", lease_owner="resumed-owner")
        connection = open_registry(self.database)
        try:
            connection.execute(
                "UPDATE discovery_runs SET lease_owner='other-owner' WHERE run_id='fenced'"
            )
            connection.commit()
        finally:
            connection.close()

        with self.assertRaisesRegex(RegistryUnavailableError, "owned elsewhere"):
            resumed.resolve(candidate(20), query_index=0)
        with self.assertRaises(Exception):
            resumed.fail("INTERRUPTED")
        self.assertEqual(self.row("fenced")["lease_owner"], "other-owner")
