"""GS02-IMP-00 offline compatibility locks and Search P0 reproductions."""

from __future__ import annotations

from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch

from company_registry.maps_authoritative import (
    AuthoritativeMapsSession,
    maps_observation,
)
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.storage import initialize_registry
from local_release import build_maps_command
from utils.google_maps_scraper import GoogleMaps
from utils.google_search_discovery import run_search_discovery
from utils.run_acceptance_budget import RunAcceptanceBudget
from tests.search_authorization_support import write_search_authorization
from utils.search_query_outcomes import SearchDiscoveryIncompleteError


STAMP = "2026-12-21T12:00:00+00:00"


class _OfflineDriver:
    def __init__(self) -> None:
        self.find_elements = Mock(return_value=[])

    def quit(self) -> None:
        pass


class MapsCompatibilityLocks(TestCase):
    """Freeze stabilized Maps contracts before Search remediation begins."""

    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_maps_browser_factory_contract_is_unchanged(self):
        scraper = GoogleMaps(
            headless=True,
            low_resource=False,
            output_path=str(self.root / "worker-output"),
            verbose=False,
        )
        options = Mock()
        driver = Mock()

        with patch(
            "utils.google_maps_scraper.uc.ChromeOptions", return_value=options,
        ), patch.object(
            GoogleMaps, "detect_chrome_major_version", return_value=151,
        ), patch(
            "utils.google_maps_scraper.uc.Chrome", return_value=driver,
        ) as chrome, patch("utils.google_maps_scraper.WebDriverWait"):
            created = scraper.create_chrome_driver()

        self.assertIs(created, driver)
        options.add_argument.assert_has_calls([
            call(argument="--title=Developer - Google Maps Scraper"),
            call(argument="--disable-popup-blocking"),
        ])
        options.add_extension.assert_called_once_with(
            extension="./extensions/finger_print_defender.crx",
        )
        chrome.assert_called_once_with(
            options=options,
            headless=True,
            use_subprocess=False,
            version_main=151,
        )

    def test_maps_release_command_remains_maps_only_and_authoritative(self):
        command = build_maps_command(
            query_file=self.root / "maps-queries.txt",
            max_new=3,
            run_id="maps-compatibility-lock",
            registry_path=self.root / "registry.db",
            export_directory=self.root / "maps-exports",
        )

        self.assertEqual(Path(command[1]).name, "maps.py")
        self.assertEqual(
            command[command.index("--discovery-mode") + 1], "authoritative",
        )
        self.assertEqual(
            command[command.index("--registry-run-id") + 1],
            "maps-compatibility-lock",
        )
        self.assertEqual(command[command.index("--limit") + 1], "3")
        self.assertIn("--low-resource", command)
        self.assertNotIn("--resume-run-id", command)
        self.assertFalse(any("search" in value.casefold() for value in command))

    def test_maps_publication_contract_keeps_all_three_verified_artifacts(self):
        database = self.root / "registry.db"
        exports = self.root / "maps-exports"
        initialize_registry(database, schema_version=10)
        session = AuthoritativeMapsSession(
            database,
            exports,
            run_id="maps-export-compatibility-lock",
        )
        observation = maps_observation(
            {
                "title": "Maps Compatibility Company",
                "map_link": (
                    "https://google.com/maps/place/x/"
                    "data=!4m1!1sChIJ-Maps-Compatibility"
                ),
                "webpage": "https://maps-compatibility.test/contact",
                "phone_number": "+216 71 000 000",
                "address": "1 Compatibility Street, Tunis",
            },
            query="software companies Tunis",
            observed_at=STAMP,
        )
        session.resolve(observation, RunAcceptanceBudget(1))

        discovery = session.complete()

        self.assertEqual(discovery["rows"], 1)
        self.assertEqual(
            set(session.qualified_export_results), {"employment", "mission"},
        )
        for result in (discovery, *session.qualified_export_results.values()):
            self.assertTrue(result["manifest"].is_file())


class SearchP0DefectReproductions(TestCase):
    """Keep unresolved P0 contracts expected and resolved contracts passing."""

    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "search-exports"
        self.query_file = self.root / "search-queries.txt"
        self.query_file.write_text("software companies Tunis\n", encoding="utf-8")
        initialize_registry(self.database, schema_version=10)

    def status(self, run_id: str) -> str:
        connection = sqlite3.connect(self.database)
        try:
            row = connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()
            return row[0]
        finally:
            connection.close()

    def stored_limit(self, run_id: str):
        connection = sqlite3.connect(self.database)
        try:
            row = connection.execute(
                "SELECT new_company_limit FROM discovery_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            return row[0]
        finally:
            connection.close()

    def run_search(self, run_id: str, *, limit: int = 1):
        return run_search_discovery(
            discovery_mode="authoritative-canary",
            registry_database=self.database,
            registry_run_id=run_id,
            authoritative_export_directory=self.exports,
            query_file=self.query_file,
            output_path=self.root / "legacy-must-not-be-written.csv",
            limit=limit,
            delay=0,
            provider_authorization_document=write_search_authorization(
                self.root, query_file=self.query_file, run_id=run_id,
                limit=limit, delay=0,
            ),
            driver_factory=lambda windowed=False: _OfflineDriver(),
        )

    def test_p0_blocked_search_cannot_finalize_success(self):
        with patch(
            "utils.google_search_discovery.search_query",
            return_value=([], "verification-required"),
        ):
            with self.assertRaises(SearchDiscoveryIncompleteError):
                self.run_search("search-blocked-reproduction")

        self.assertNotEqual(self.status("search-blocked-reproduction"), "SUCCESS")

    def test_p0_search_starts_writer_lease_heartbeat(self):
        with patch(
            "utils.google_search_discovery.search_query",
            return_value=([{
                "company_name": "Heartbeat Company",
                "source_url": "https://heartbeat.test/about",
                "source_query": "software companies Tunis",
            }], ""),
        ), patch.object(
            AuthoritativeSearchSession, "start_heartbeat", autospec=True,
        ) as start_heartbeat:
            self.run_search("search-heartbeat-reproduction")

        start_heartbeat.assert_called_once()
        connection = sqlite3.connect(self.database)
        try:
            owner = connection.execute(
                "SELECT lease_owner FROM discovery_runs WHERE run_id=?",
                ("search-heartbeat-reproduction",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertIsNone(owner)

    def test_p0_search_persists_global_acceptance_budget(self):
        with patch(
            "utils.google_search_discovery.search_query", return_value=([], ""),
        ):
            self.run_search("search-budget-reproduction", limit=3)

        self.assertEqual(self.stored_limit("search-budget-reproduction"), 3)
