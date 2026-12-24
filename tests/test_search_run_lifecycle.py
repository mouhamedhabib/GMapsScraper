"""Offline GS02-IMP-04 truthful Search lifecycle and exit contracts."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from company_registry.storage import initialize_registry, open_registry
from utils.google_search_discovery import main, run_search_discovery
from utils.search_query_outcomes import (
    SearchDiscoveryExecutionError,
    SearchDiscoveryIncompleteError,
    SearchDiscoveryResult,
    SearchRunStatus,
    SearchTerminationReason,
    derive_search_run_outcome,
)
from tests.search_authorization_support import write_search_authorization


class OfflineDriver:
    def quit(self):
        pass


def search_row(name: str, domain: str) -> dict:
    return {
        "company_name": name,
        "source_url": f"https://{domain}/about",
        "source_query": "",
    }


class SearchRunLifecycleTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        self.queries = self.root / "queries.txt"
        self.queries.write_text("software Tunis\nsoftware Sousse\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)

    def run_search(self, run_id: str, side_effect, *, limit: int = 10):
        with patch(
            "utils.google_search_discovery.search_query", side_effect=side_effect,
        ):
            return run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id=run_id,
                authoritative_export_directory=self.exports / run_id,
                query_file=self.queries,
                output_path=self.root / "legacy.csv",
                limit=limit,
                delay=0,
                provider_authorization_document=write_search_authorization(
                    self.root, query_file=self.queries, run_id=run_id,
                    limit=limit, delay=0,
                ),
                driver_factory=lambda windowed=False: OfflineDriver(),
            )

    def status(self, run_id: str) -> str:
        connection = open_registry(self.database)
        try:
            return str(connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()[0])
        finally:
            connection.close()

    def test_complete_query_plan_is_success(self):
        result = self.run_search(
            "complete",
            lambda *_args, **_kwargs: ([], ""),
        )

        self.assertEqual(result["run_outcome"].status, SearchRunStatus.SUCCESS)
        self.assertEqual(
            result["run_outcome"].termination_reason,
            SearchTerminationReason.COMPLETE_QUERY_PLAN,
        )
        self.assertEqual(self.status("complete"), "SUCCESS")

    def test_recoverable_failure_after_completed_query_is_partial(self):
        calls = 0

        def search(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], ""
            raise TimeoutError("provider timed out")

        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.run_search("partial", search)

        outcome = raised.exception.run_outcome
        self.assertEqual(outcome.status, SearchRunStatus.PARTIAL)
        self.assertEqual(
            outcome.termination_reason, SearchTerminationReason.SEARCH_TIMEOUT,
        )
        self.assertEqual(self.status("partial"), "PARTIAL")
        self.assertTrue((self.exports / "partial").is_dir())

    def test_block_before_persisted_work_is_interrupted(self):
        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.run_search(
                "blocked",
                lambda *_args, **_kwargs: ([], "verification-required"),
            )

        outcome = raised.exception.run_outcome
        self.assertEqual(outcome.status, SearchRunStatus.INTERRUPTED)
        self.assertEqual(
            outcome.termination_reason,
            SearchTerminationReason.VERIFICATION_ABORTED,
        )
        self.assertEqual(self.status("blocked"), "INTERRUPTED")

    def test_process_interruption_is_interrupted_even_after_prior_work(self):
        calls = 0

        def search(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [search_row("Acme", "acme.test")], ""
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            self.run_search("operator-stop", search)

        self.assertEqual(self.status("operator-stop"), "INTERRUPTED")

    def test_fatal_failure_remains_failed_after_prior_work(self):
        calls = 0

        def search(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return [], ""
            raise RuntimeError("internal invariant failed")

        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.run_search("fatal", search)

        self.assertEqual(raised.exception.run_outcome.status, SearchRunStatus.FAILED)
        self.assertEqual(
            raised.exception.run_outcome.termination_reason,
            SearchTerminationReason.FATAL_FAILURE,
        )
        self.assertEqual(self.status("fatal"), "FAILED")

    def test_outcome_derivation_rejects_incomplete_plan_as_success(self):
        outcome = derive_search_run_outcome(
            ["COMPLETED", "PENDING"],
            persisted_result_count=1,
            persisted_decision_count=1,
        )
        self.assertEqual(outcome.status, SearchRunStatus.PARTIAL)
        self.assertEqual(outcome.exit_code, 2)

    def test_cli_returns_nonzero_for_typed_non_success_and_130_for_interrupt(self):
        arguments = SimpleNamespace(
            discovery_mode="authoritative-canary",
            company_registry_shadow=False,
            registry_database=self.database,
            registry_run_id="cli",
            authoritative_export_dir=self.exports,
            shadow_database=self.root / "shadow.db",
            shadow_report_dir=self.root / "reports",
            query_file=self.queries,
            output=self.root / "legacy.csv",
            limit=10,
            max_new_per_query=None,
            delay=0,
            timeout=1,
            windowed=False,
            verbose=False,
            rebuild=False,
            incremental=False,
        )
        outcome = derive_search_run_outcome(
            ["COMPLETED", "SEARCH_TIMEOUT"],
            persisted_result_count=0,
            persisted_decision_count=0,
        )
        incomplete = SearchDiscoveryIncompleteError(
            SearchDiscoveryResult([], ()), outcome,
        )
        with patch(
            "utils.google_search_discovery.parse_arguments", return_value=arguments,
        ), patch(
            "utils.google_search_discovery.run_search_discovery",
            side_effect=incomplete,
        ), redirect_stderr(StringIO()):
            self.assertEqual(main(), 2)

        with patch(
            "utils.google_search_discovery.parse_arguments", return_value=arguments,
        ), patch(
            "utils.google_search_discovery.run_search_discovery",
            side_effect=KeyboardInterrupt(),
        ), redirect_stderr(StringIO()):
            self.assertEqual(main(), 130)

        successful = {
            "discoveries": [],
            "authoritative_export": None,
        }
        with patch(
            "utils.google_search_discovery.parse_arguments", return_value=arguments,
        ), patch(
            "utils.google_search_discovery.run_search_discovery",
            return_value=successful,
        ), redirect_stdout(StringIO()):
            self.assertEqual(main(), 0)

    def test_legacy_live_failures_are_nonzero_but_empty_results_succeed(self):
        with patch(
            "utils.google_search_discovery.search_query",
            return_value=([], "verification-required"),
        ):
            with self.assertRaises(SearchDiscoveryExecutionError) as blocked:
                run_search_discovery(
                    query_file=self.queries,
                    output_path=self.root / "legacy-blocked.csv",
                    limit=10,
                    delay=0,
                    driver_factory=lambda windowed=False: OfflineDriver(),
                )
        self.assertEqual(blocked.exception.exit_code, 2)
        self.assertEqual(
            blocked.exception.reason, SearchTerminationReason.VERIFICATION_ABORTED,
        )

        with patch(
            "utils.google_search_discovery.search_query",
            side_effect=RuntimeError("provider failed"),
        ):
            with self.assertRaises(SearchDiscoveryExecutionError) as failed:
                run_search_discovery(
                    query_file=self.queries,
                    output_path=self.root / "legacy-failed.csv",
                    limit=10,
                    delay=0,
                    driver_factory=lambda windowed=False: OfflineDriver(),
                )
        self.assertEqual(failed.exception.exit_code, 1)

        with patch(
            "utils.google_search_discovery.search_query", return_value=([], ""),
        ):
            result = run_search_discovery(
                query_file=self.queries,
                output_path=self.root / "legacy-empty.csv",
                limit=10,
                delay=0,
                driver_factory=lambda windowed=False: OfflineDriver(),
            )
        self.assertEqual(result["discoveries"], [])
