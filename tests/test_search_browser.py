"""Offline GS02-IMP-08 Search browser contracts."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.storage import initialize_registry, open_registry
from tests.search_authorization_support import write_search_authorization
from utils.google_search_discovery import run_search_discovery
from utils.search_browser import (
    SearchBrowserCleanupError,
    SearchBrowserConfig,
    SearchBrowserReadinessError,
    SearchBrowserSession,
    SearchBrowserUnavailableError,
    build_search_chrome_driver,
    preflight_search_browser,
)


class SearchBrowserTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.chrome = self.executable("chrome")
        self.driver_path = self.executable("chromedriver")
        self.config = SearchBrowserConfig(
            chrome_binary=self.chrome,
            chromedriver=self.driver_path,
        )

    def executable(self, name: str) -> Path:
        path = self.root / name
        path.write_text("offline fixture\n", encoding="utf-8")
        path.chmod(0o700)
        return path

    def versions(self, path: Path) -> str:
        if path == self.chrome.resolve():
            return "Google Chrome 151.0.7922.169"
        return "ChromeDriver 151.0.7922.138"

    def test_preflight_requires_explicit_executables_and_matching_majors(self):
        readiness = preflight_search_browser(
            self.config, version_reader=self.versions,
        )

        self.assertEqual(readiness.chrome_binary, self.chrome.resolve())
        self.assertEqual(readiness.chromedriver, self.driver_path.resolve())
        self.assertEqual(readiness.chrome_major, 151)
        self.assertEqual(readiness.chromedriver_major, 151)

        with self.assertRaises(SearchBrowserReadinessError):
            preflight_search_browser(
                SearchBrowserConfig(
                    chrome_binary=self.chrome,
                    chromedriver=self.root / "missing-driver",
                ),
                version_reader=self.versions,
            )
        with self.assertRaises(SearchBrowserReadinessError):
            preflight_search_browser(
                self.config,
                version_reader=lambda path: (
                    "Google Chrome 151.0.7922.169"
                    if path == self.chrome.resolve()
                    else "ChromeDriver 150.0.7000.1"
                ),
            )

    def test_factory_passes_preflighted_paths_without_selenium_manager(self):
        readiness = preflight_search_browser(
            self.config, version_reader=self.versions,
        )
        profile = self.root / "profile"
        profile.mkdir()
        options = Mock()
        service = Mock()
        created = Mock()

        with (
            patch("selenium.webdriver.ChromeOptions", return_value=options),
            patch("selenium.webdriver.chrome.service.Service", return_value=service) as service_type,
            patch("selenium.webdriver.Chrome", return_value=created) as chrome_type,
        ):
            result = build_search_chrome_driver(
                self.config, readiness, profile,
            )

        self.assertIs(result, created)
        self.assertEqual(options.binary_location, str(self.chrome.resolve()))
        service_type.assert_called_once_with(
            executable_path=str(self.driver_path.resolve()),
        )
        chrome_type.assert_called_once_with(service=service, options=options)
        arguments = [call.args[0] for call in options.add_argument.call_args_list]
        self.assertIn("--headless=new", arguments)
        self.assertIn(f"--user-data-dir={profile}", arguments)

    def test_session_owns_isolated_profile_cleanup_and_one_replacement(self):
        profiles = []
        drivers = [Mock(), Mock()]

        def build(_config, _readiness, profile):
            profiles.append(profile)
            self.assertTrue(profile.is_dir())
            return drivers[len(profiles) - 1]

        session = SearchBrowserSession(
            self.config,
            driver_builder=build,
            version_reader=self.versions,
        )
        with session:
            profile = session.profile_directory
            self.assertIs(session.driver, drivers[0])
            self.assertIs(session.replace(), drivers[1])
            drivers[0].quit.assert_called_once_with()
            with self.assertRaises(SearchBrowserUnavailableError):
                session.replace()

        drivers[1].quit.assert_called_once_with()
        self.assertEqual(profiles, [profile, profile])
        self.assertFalse(profile.exists())

    def test_runtime_deadline_prevents_browser_replacement(self):
        now = [0.0]
        driver = Mock()

        def check_deadline():
            if now[0] >= 5:
                raise TimeoutError("runtime exhausted")

        factory = Mock(return_value=driver)
        session = SearchBrowserSession.for_injected_driver(
            windowed=False,
            driver_factory=factory,
            deadline_checker=check_deadline,
        )
        with session:
            now[0] = 5.0
            with self.assertRaisesRegex(TimeoutError, "runtime exhausted"):
                session.replace()

        factory.assert_called_once_with(windowed=False)
        driver.quit.assert_called_once_with()

    def test_persistent_profile_is_protected_and_exclusively_locked(self):
        profile = self.root / "persistent-profile"
        profile.mkdir(mode=0o700)
        config = SearchBrowserConfig(
            chrome_binary=self.chrome,
            chromedriver=self.driver_path,
            windowed=True,
            profile_directory=profile,
        )
        builder = Mock(return_value=Mock())
        first = SearchBrowserSession(
            config, driver_builder=builder, version_reader=self.versions,
        )
        second = SearchBrowserSession(
            config, driver_builder=builder, version_reader=self.versions,
        )

        with first:
            with self.assertRaises(SearchBrowserReadinessError):
                second.__enter__()
        with second:
            self.assertEqual(second.profile_directory, profile.resolve())

        os.chmod(profile, 0o750)
        insecure = SearchBrowserSession(
            config, driver_builder=builder, version_reader=self.versions,
        )
        with self.assertRaises(SearchBrowserReadinessError):
            insecure.__enter__()

    def test_creation_and_cleanup_failures_are_typed(self):
        failed = SearchBrowserSession(
            self.config,
            driver_builder=Mock(side_effect=RuntimeError("create failed")),
            version_reader=self.versions,
        )
        with self.assertRaises(SearchBrowserUnavailableError):
            failed.__enter__()
        self.assertIsNone(failed.profile_directory)

        driver = Mock()
        driver.quit.side_effect = RuntimeError("quit failed")
        cleanup = SearchBrowserSession(
            self.config,
            driver_builder=Mock(return_value=driver),
            version_reader=self.versions,
        )
        with self.assertRaises(SearchBrowserCleanupError):
            with cleanup:
                pass
        self.assertIsNone(cleanup.profile_directory)

    def test_injected_offline_driver_skips_local_component_preflight(self):
        driver = Mock()
        factory = Mock(return_value=driver)
        session = SearchBrowserSession.for_injected_driver(
            windowed=True, driver_factory=factory,
        )

        with session:
            self.assertIs(session.driver, driver)

        factory.assert_called_once_with(windowed=True)
        driver.quit.assert_called_once_with()

    def test_authoritative_readiness_failure_is_a_durable_interruption(self):
        database = self.root / "registry.db"
        queries = self.root / "queries.txt"
        queries.write_text("software Tunis\n", encoding="utf-8")
        initialize_registry(database, schema_version=10)
        authorization = write_search_authorization(
            self.root,
            query_file=queries,
            run_id="browser-unavailable",
            limit=5,
            delay=0,
        )
        config = SearchBrowserConfig(
            chrome_binary=self.root / "missing-chrome",
            chromedriver=self.driver_path,
        )

        with self.assertRaises(SearchBrowserReadinessError):
            run_search_discovery(
                discovery_mode="authoritative-canary",
                registry_database=database,
                registry_run_id="browser-unavailable",
                provider_authorization_document=authorization,
                authoritative_export_directory=self.root / "exports",
                query_file=queries,
                output_path=self.root / "legacy.csv",
                limit=5,
                delay=0,
                browser_config=config,
            )

        connection = open_registry(database)
        try:
            status = connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?",
                ("browser-unavailable",),
            ).fetchone()[0]
            query_status = connection.execute(
                "SELECT query_status FROM discovery_run_queries WHERE run_id=?",
                ("browser-unavailable",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(status, "INTERRUPTED")
        self.assertEqual(query_status, "PENDING")

if __name__ == "__main__":
    from unittest import main

    main()
