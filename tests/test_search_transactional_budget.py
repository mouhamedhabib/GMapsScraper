"""Offline GS02-IMP-05 transactional Search budget contracts."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.discovery_adapter import (
    AuthoritativeDiscoveryAdapter,
    RegistryUnavailableError,
)
from company_registry.maps_authoritative import AuthoritativeMapsSession, maps_observation
from company_registry.search_authoritative import (
    AuthoritativeSearchSession,
    search_observation,
)
from company_registry.service import RegistryService
from company_registry.storage import initialize_registry, open_registry
from utils.google_search_discovery import run_search_discovery
from utils.run_acceptance_budget import RunAcceptanceBudget
from tests.search_authorization_support import write_search_authorization


STAMP = "2026-12-22T18:00:00+00:00"
CONFIG_HASH = "b" * 64
QUERIES = ("software Tunis", "software Sousse")


class OfflineDriver:
    def quit(self):
        pass


def search_candidate(index: int, *, name: str | None = None, domain: str | None = None):
    return search_observation(
        {
            "company_name": name or f"Search Company {index}",
            "source_url": f"https://{domain or f'search-{index}.test'}/about",
            "source_query": QUERIES[0],
        },
        query=QUERIES[0],
        observed_at=STAMP,
    )


class SearchTransactionalBudgetTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database, schema_version=10)

    def session(
        self,
        run_id: str,
        *,
        global_limit: int | None = 2,
        per_query: int | None = 1,
    ) -> AuthoritativeSearchSession:
        return AuthoritativeSearchSession(
            self.database,
            self.exports / run_id,
            run_id=run_id,
            run_configuration_hash=CONFIG_HASH,
            queries=QUERIES,
            new_company_limit=global_limit,
            max_new_per_query=per_query,
        )

    def scalar(self, sql: str, parameters=()):
        connection = open_registry(self.database)
        try:
            return connection.execute(sql, parameters).fetchone()[0]
        finally:
            connection.close()

    def test_global_and_per_query_boundaries_are_exact(self):
        session = self.session("boundaries", global_limit=2, per_query=1)

        outcomes = [
            session.resolve(search_candidate(1), query_index=0).outcome,
            session.resolve(search_candidate(2), query_index=0).outcome,
            session.resolve(search_candidate(2), query_index=1).outcome,
            session.resolve(search_candidate(3), query_index=1).outcome,
        ]

        self.assertEqual(outcomes, ["new", "query_limit", "new", "limit"])
        self.assertEqual(session.budget_snapshot().committed_new, 2)
        self.assertEqual(session.budget_snapshot().remaining_capacity, 0)
        self.assertEqual(session.query_budget_snapshot(0).committed_new, 1)
        self.assertEqual(session.query_budget_snapshot(1).committed_new, 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 2)

    def test_runtime_persists_limits_and_stops_each_query_at_its_capacity(self):
        query_file = self.root / "queries.txt"
        query_file.write_text("\n".join(QUERIES) + "\n", encoding="utf-8")

        def search(_driver, query, *_args, **_kwargs):
            base = 10 if query == QUERIES[0] else 20
            return [
                {
                    "company_name": f"Company {base + offset}",
                    "source_url": f"https://company-{base + offset}.test/about",
                    "source_query": query,
                }
                for offset in (1, 2)
            ], ""

        with patch(
            "utils.google_search_discovery.search_query", side_effect=search,
        ), patch(
            "utils.google_search_discovery.KnownCompanies.from_directory",
            side_effect=AssertionError("legacy/domain dedup must not authorize acceptance"),
        ) as legacy_dedup:
            result = run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=self.database,
                registry_run_id="runtime-limits",
                authoritative_export_directory=self.exports / "runtime",
                query_file=query_file,
                output_path=self.root / "legacy.csv",
                limit=3,
                max_new_per_query=1,
                incremental=True,
                delay=0,
                provider_authorization_document=write_search_authorization(
                    self.root, query_file=query_file, run_id="runtime-limits",
                    limit=3, max_new_per_query=1, incremental=True, delay=0,
                ),
                driver_factory=lambda windowed=False: OfflineDriver(),
            )

        legacy_dedup.assert_not_called()

        self.assertEqual(result["run_outcome"].status.value, "SUCCESS")
        connection = open_registry(self.database)
        try:
            run = connection.execute(
                "SELECT new_company_limit, max_new_per_query "
                "FROM discovery_runs WHERE run_id='runtime-limits'",
            ).fetchone()
            counts = connection.execute(
                "SELECT committed_new_count FROM discovery_run_queries "
                "WHERE run_id='runtime-limits' ORDER BY query_index",
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(tuple(run), (3, 1))
        self.assertEqual([row[0] for row in counts], [1, 1])
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 2)

    def test_duplicate_review_and_known_results_do_not_consume_capacity(self):
        session = self.session("duplicates", global_limit=2, per_query=2)
        created = session.resolve(search_candidate(1), query_index=0)
        duplicate = session.resolve(search_candidate(1), query_index=0)
        shared_domain = session.resolve(
            search_candidate(2, name="Unrelated Entity", domain="search-1.test"),
            query_index=0,
        )

        self.assertEqual(created.outcome, "new")
        self.assertEqual(duplicate.outcome, "same_run")
        self.assertEqual(shared_domain.outcome, "ambiguous")
        self.assertEqual(session.budget_snapshot().committed_new, 1)
        self.assertEqual(session.query_budget_snapshot(0).committed_new, 1)

    def test_fresh_process_objects_reconstruct_budget_only_from_sqlite(self):
        session = self.session("restart-accounting", global_limit=1, per_query=1)
        ignored_process_budget = RunAcceptanceBudget(100)
        self.assertEqual(
            session.resolve(
                search_candidate(1), ignored_process_budget, query_index=0,
            ).outcome,
            "new",
        )

        session.adapter = AuthoritativeDiscoveryAdapter(self.database)
        reset_process_budget = RunAcceptanceBudget(100)
        self.assertEqual(
            session.resolve(
                search_candidate(2), reset_process_budget, query_index=1,
            ).outcome,
            "limit",
        )
        self.assertEqual(reset_process_budget.snapshot()["committed"], 0)
        self.assertTrue(session.budget_snapshot().exhausted)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)

    def test_transaction_failure_rolls_back_entity_decision_and_query_count(self):
        session = self.session("rollback", global_limit=2, per_query=1)

        def fail(point: str):
            if point == "before_commit":
                raise RuntimeError("simulated commit failure")

        failing_service = RegistryService(self.database, failure_injector=fail)
        with patch(
            "company_registry.discovery_adapter.RegistryService",
            return_value=failing_service,
        ):
            with self.assertRaisesRegex(
                RegistryUnavailableError, "simulated commit failure",
            ):
                session.resolve(search_candidate(1), query_index=0)

        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM discovery_run_decisions"), 0)
        self.assertEqual(session.budget_snapshot().committed_new, 0)
        self.assertEqual(session.query_budget_snapshot(0).committed_new, 0)

    def test_maps_company_is_registry_known_and_costs_search_no_capacity(self):
        maps = AuthoritativeMapsSession(
            self.database,
            self.root / "maps-exports",
            run_id="maps-source",
            new_company_limit=1,
        )
        mapped = maps.resolve(
            maps_observation(
                {
                    "title": "Shared Company",
                    "map_link": (
                        "https://google.com/maps/place/x/"
                        "data=!4m1!1sChIJ-Shared-Tunis"
                    ),
                    "webpage": "https://shared.test/contact",
                    "phone_number": "+216 71 111 111",
                    "address": "1 Shared Street, Tunis",
                },
                query=QUERIES[0],
                observed_at=STAMP,
            ),
            RunAcceptanceBudget(1),
        )
        self.assertEqual(mapped.outcome, "new")

        search = self.session("search-source", global_limit=1, per_query=1)
        found = search.resolve(
            search_candidate(99, name="Shared Company", domain="shared.test"),
            query_index=0,
        )

        self.assertEqual(found.outcome, "known")
        self.assertEqual(search.budget_snapshot().committed_new, 0)
        self.assertEqual(search.query_budget_snapshot(0).committed_new, 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 1)
