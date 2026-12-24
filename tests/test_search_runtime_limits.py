"""Offline GS03-FIX-01/02 Search page and runtime limit contracts."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.storage import initialize_registry, open_registry
from tests.search_authorization_support import write_search_authorization
from utils.google_search_discovery import (
    SearchRuntimeDeadlineExceeded,
    wait_for_manual_verification,
    run_search_discovery,
)
from utils.search_query_outcomes import SearchDiscoveryIncompleteError


class OfflineDriver:
    def quit(self):
        pass


class SearchRuntimeLimitTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        self.queries = self.root / "queries.txt"
        self.queries.write_text("software Tunis\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)

    def run_search(self, run_id, search, *, pages, runtime, clock):
        authorization = write_search_authorization(
            self.root,
            query_file=self.queries,
            run_id=run_id,
            limit=10,
            delay=0,
            max_pages_per_query=pages,
            max_runtime_seconds=runtime,
        )
        with (
            patch("utils.google_search_discovery.search_query", side_effect=search),
            patch("utils.google_search_discovery.has_next_search_page", return_value=True),
        ):
            return run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id=run_id,
                authoritative_export_directory=self.exports / run_id,
                query_file=self.queries,
                output_path=self.root / "legacy.csv",
                limit=10,
                delay=0,
                max_pages_per_query=pages,
                max_runtime_seconds=runtime,
                monotonic_clock=clock,
                provider_authorization_document=authorization,
                driver_factory=lambda windowed=False: OfflineDriver(),
            )

    def metadata(self, run_id):
        connection = open_registry(self.database)
        try:
            row = connection.execute(
                "SELECT configuration_json FROM discovery_run_metadata WHERE run_id=?",
                (run_id,),
            ).fetchone()
            status = connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()[0]
            return json.loads(row[0]), status
        finally:
            connection.close()

    def test_page_limit_is_exact_and_persisted(self):
        calls = []

        def search(_driver, _query, _limit, _timeout, **options):
            calls.append(options["start"])
            return [], ""

        result = self.run_search(
            "page-limit", search, pages=1, runtime=30, clock=lambda: 0.0,
        )

        self.assertEqual(calls, [0])
        self.assertEqual(result["run_outcome"].status.value, "SUCCESS")
        configuration, status = self.metadata("page-limit")
        self.assertEqual(configuration["maximum_pages_per_query"], 1)
        self.assertEqual(configuration["maximum_runtime_seconds"], 30)
        self.assertEqual(status, "SUCCESS")

    def test_runtime_deadline_stops_after_current_page_and_is_truthful(self):
        now = [0.0]
        calls = []

        def search(_driver, _query, _limit, _timeout, **options):
            calls.append(options["start"])
            now[0] = 5.0
            return [], ""

        with self.assertRaises(SearchDiscoveryIncompleteError) as raised:
            self.run_search(
                "runtime-limit", search, pages=5, runtime=5,
                clock=lambda: now[0],
            )

        self.assertEqual(calls, [0])
        self.assertEqual(raised.exception.run_outcome.status.value, "INTERRUPTED")
        configuration, status = self.metadata("runtime-limit")
        self.assertEqual(configuration["maximum_pages_per_query"], 5)
        self.assertEqual(configuration["maximum_runtime_seconds"], 5)
        self.assertEqual(status, "INTERRUPTED")

    def test_manual_verification_console_wait_uses_remaining_deadline(self):
        with patch(
            "utils.google_search_discovery._read_console_input_before_deadline",
            side_effect=SearchRuntimeDeadlineExceeded("runtime exhausted"),
        ) as timed_input, self.assertRaisesRegex(
            SearchRuntimeDeadlineExceeded, "runtime exhausted",
        ):
            wait_for_manual_verification(
                OfflineDriver(),
                "software Tunis",
                10,
                15,
                self.root / "legacy.csv",
                [],
                checkpoint_function=lambda: None,
                deadline_checker=lambda: None,
                deadline_remaining=lambda: 2.5,
            )

        timed_input.assert_called_once_with(
            "Press ENTER to continue, or q to quit: ", 2.5,
        )
