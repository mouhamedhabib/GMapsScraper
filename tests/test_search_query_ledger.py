"""Offline GS02-IMP-03 Search query-ledger and typed-outcome contracts."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from selenium.common.exceptions import TimeoutException

from company_registry.discovery_adapter import RegistryUnavailableError
from company_registry.storage import initialize_registry, open_registry
from utils.google_search_discovery import (
    read_current_search_results,
    run_search_discovery,
)
from utils.search_query_outcomes import (
    SearchDiscoveryIncompleteError,
    SearchQueryOutcome,
    SearchQueryResult,
)
from tests.search_authorization_support import write_search_authorization


STAMP = "2026-12-22T12:00:00+00:00"


class OfflineDriver:
    def find_elements(self, *_args):
        return []

    def quit(self):
        pass


def row(name: str, domain: str) -> dict:
    return {
        "company_name": name,
        "source_url": f"https://{domain}/about",
        "source_query": "",
    }


class SearchQueryLedgerTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        self.queries = self.root / "queries.txt"
        self.queries.write_text("software Tunis\nsoftware Sousse\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)

    def execute_search(self, run_id: str, search_side_effect, **options):
        with patch(
            "utils.google_search_discovery.search_query",
            side_effect=search_side_effect,
        ), patch(
            "utils.google_search_discovery.discovery_timestamp",
            return_value=STAMP,
        ):
            return run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id=run_id,
                authoritative_export_directory=self.exports,
                query_file=self.queries,
                output_path=self.root / "legacy.csv",
                limit=10,
                delay=0,
                provider_authorization_document=write_search_authorization(
                    self.root, query_file=self.queries, run_id=run_id,
                    limit=10, delay=0,
                    windowed=options.get("windowed", False),
                ),
                driver_factory=lambda windowed=False: OfflineDriver(),
                **options,
            )

    def rows(self, sql: str, parameters=()):
        connection = open_registry(self.database)
        try:
            return connection.execute(sql, parameters).fetchall()
        finally:
            connection.close()

    def test_completed_queries_persist_ledger_results_outcomes_and_links(self):
        def search(_driver, query, *_args, **_kwargs):
            location = "tunis.test" if "Tunis" in query else "sousse.test"
            return [row(location.split(".", 1)[0].title(), location)], ""

        result = self.execute_search("durable-success", search)

        self.assertTrue(all(
            isinstance(item, SearchQueryResult) for item in result["query_results"]
        ))
        self.assertEqual(
            [item.outcome for item in result["query_results"]],
            [SearchQueryOutcome.COMPLETED, SearchQueryOutcome.COMPLETED],
        )
        ledger = self.rows(
            "SELECT query_index, query_text, query_status, attempt_count "
            "FROM discovery_run_queries WHERE run_id=? ORDER BY query_index",
            ("durable-success",),
        )
        self.assertEqual(
            [tuple(item) for item in ledger],
            [
                (0, "software Tunis", "COMPLETED", 1),
                (1, "software Sousse", "COMPLETED", 1),
            ],
        )
        telemetry = self.rows(
            "SELECT query_index, detail_inspected, outcome "
            "FROM discovery_run_query_results WHERE run_id=? ORDER BY query_index",
            ("durable-success",),
        )
        self.assertEqual(
            [tuple(item) for item in telemetry],
            [(0, 1, "NEW"), (1, 1, "NEW")],
        )
        links = self.rows(
            "SELECT query_index FROM discovery_run_query_decisions "
            "WHERE run_id=? ORDER BY query_index",
            ("durable-success",),
        )
        self.assertEqual([item[0] for item in links], [0, 1])

    def test_result_wait_timeout_is_not_converted_to_no_results(self):
        wait = Mock()
        wait.until.side_effect = [True, TimeoutException("organic results timed out")]
        with patch(
            "selenium.webdriver.support.ui.WebDriverWait", return_value=wait,
        ):
            with self.assertRaises(TimeoutException):
                read_current_search_results(
                    OfflineDriver(), "software Tunis", 10, 1,
                )

    def test_duplicate_results_are_idempotent_and_latest_outcome_is_durable(self):
        duplicate = row("Duplicate", "duplicate.test")

        result = self.execute_search(
            "durable-duplicate",
            lambda *_args, **_kwargs: ([duplicate, duplicate], ""),
        )

        first = result["query_results"][0]
        self.assertEqual(first.results_discovered, 1)
        self.assertEqual(first.results_inspected, 2)
        telemetry = self.rows(
            "SELECT count(*), max(detail_inspected), max(outcome) "
            "FROM discovery_run_query_results WHERE run_id=? AND query_index=0",
            ("durable-duplicate",),
        )[0]
        self.assertEqual(tuple(telemetry), (1, 1, "DUPLICATE"))

    def test_legitimate_empty_queries_are_typed_no_results(self):
        result = self.execute_search(
            "durable-no-results", lambda *_args, **_kwargs: ([], ""),
        )

        self.assertEqual(
            [item.outcome for item in result["query_results"]],
            [SearchQueryOutcome.NO_RESULTS, SearchQueryOutcome.NO_RESULTS],
        )
        ledger = self.rows(
            "SELECT query_status FROM discovery_run_queries "
            "WHERE run_id=? ORDER BY query_index",
            ("durable-no-results",),
        )
        self.assertEqual([item[0] for item in ledger], ["NO_RESULTS", "NO_RESULTS"])
        status = self.rows(
            "SELECT status FROM discovery_runs WHERE run_id=?",
            ("durable-no-results",),
        )[0][0]
        self.assertEqual(status, "SUCCESS")

    def test_blocked_query_is_typed_durable_and_never_completes_successfully(self):
        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.execute_search(
                "durable-blocked",
                lambda *_args, **_kwargs: ([], "verification-required"),
            )

        query = raised.exception.result.query_results[0]
        self.assertEqual(query.outcome, SearchQueryOutcome.VERIFICATION_ABORTED)
        ledger = self.rows(
            "SELECT query_status FROM discovery_run_queries "
            "WHERE run_id=? ORDER BY query_index",
            ("durable-blocked",),
        )
        self.assertEqual([item[0] for item in ledger], ["VERIFICATION_ABORTED", "PENDING"])
        status = self.rows(
            "SELECT status FROM discovery_runs WHERE run_id=?",
            ("durable-blocked",),
        )[0][0]
        self.assertEqual(status, "INTERRUPTED")

    def test_manual_verification_abort_is_typed_and_durable(self):
        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.execute_search(
                "durable-consent-abort",
                lambda *_args, **_kwargs: ([], "verification-required"),
                windowed=True,
                input_function=lambda _prompt: "q",
            )

        self.assertEqual(
            raised.exception.result.query_results[0].outcome,
            SearchQueryOutcome.CONSENT_ABORTED,
        )
        durable = self.rows(
            "SELECT query_status FROM discovery_run_queries "
            "WHERE run_id=? AND query_index=0",
            ("durable-consent-abort",),
        )[0][0]
        self.assertEqual(durable, "CONSENT_ABORTED")

    def test_timeout_and_network_failures_are_typed_and_durable(self):
        cases = (
            (TimeoutError("slow provider"), SearchQueryOutcome.SEARCH_TIMEOUT),
            (ConnectionError("offline"), SearchQueryOutcome.NETWORK_INTERRUPTED),
            (RuntimeError("unexpected provider failure"), SearchQueryOutcome.FAILED),
        )
        for index, (error, expected) in enumerate(cases):
            with self.subTest(outcome=expected):
                run_id = f"typed-failure-{index}"
                with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
                    self.execute_search(run_id, error)
                query = raised.exception.result.query_results[0]
                self.assertEqual(query.outcome, expected)
                self.assertEqual(query.error_type, type(error).__name__)
                durable = self.rows(
                    "SELECT query_status FROM discovery_run_queries "
                    "WHERE run_id=? ORDER BY query_index",
                    (run_id,),
                )
                self.assertEqual(
                    [item[0] for item in durable], [expected.value, "PENDING"],
                )

    def test_registry_telemetry_failure_propagates_and_marks_query_failed(self):
        with patch(
            "company_registry.search_authoritative.AuthoritativeSearchSession."
            "record_result_outcome",
            side_effect=RegistryUnavailableError("telemetry unavailable"),
        ):
            with self.assertRaisesRegex(RegistryUnavailableError, "telemetry unavailable"):
                self.execute_search(
                    "telemetry-failure",
                    lambda *_args, **_kwargs: ([row("Acme", "acme.test")], ""),
                )

        durable = self.rows(
            "SELECT query_status FROM discovery_run_queries "
            "WHERE run_id=? AND query_index=0",
            ("telemetry-failure",),
        )[0][0]
        self.assertEqual(durable, "FAILED")
        run_status = self.rows(
            "SELECT status FROM discovery_runs WHERE run_id=?",
            ("telemetry-failure",),
        )[0][0]
        self.assertEqual(run_status, "FAILED")
