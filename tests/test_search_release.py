"""Offline GS02-IMP-11 guarded Search release contracts."""

from argparse import Namespace
from pathlib import Path
import sqlite3
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.production_lock import (
    ProductionReleaseLockError,
    production_release_lock,
)
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.storage import initialize_registry
from search_release import (
    SearchReleaseError,
    build_search_command,
    execute_search_release,
)
from tests.search_authorization_support import write_search_authorization
from utils.provider_authorization import validate_provider_authorization_document
from utils.search_run_config import build_search_run_configuration


class SearchReleaseTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.registry = self.root / "registry.db"
        initialize_registry(self.registry, schema_version=10)
        self.query_file = self.root / "search-queries.txt"
        self.query_file.write_text("software Tunis\n", encoding="utf-8")
        preflight = patch(
            "search_release.preflight_search_browser",
            return_value={"offline": "ready"},
        )
        self.browser_preflight = preflight.start()
        self.addCleanup(preflight.stop)

    def args(self, *, run_id="search-release", command="run") -> Namespace:
        authorization = write_search_authorization(
            self.root,
            query_file=self.query_file,
            run_id=run_id,
            event_type=("RESUME" if command == "resume" else "START"),
            discovery_mode="authoritative",
            limit=3,
            delay=0,
        )
        return Namespace(
            command=command,
            query_file=str(self.query_file),
            max_new=3,
            max_new_per_query=None,
            max_pages_per_query=10,
            max_runtime_seconds=300,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            run_id=run_id,
            provider_authorization=str(authorization),
            registry_path=str(self.registry),
            backup_directory=str(self.root / "backups"),
            export_directory=str(self.root / "exports"),
            chrome_binary="/offline/chrome",
            chromedriver="/offline/chromedriver",
            windowed=False,
            search_profile=None,
            incremental=False,
            rebuild=False,
        )

    def test_command_is_independent_authoritative_and_exact(self):
        args = self.args()
        command = build_search_command(
            query_file=args.query_file,
            max_new=args.max_new,
            run_id=args.run_id,
            provider_authorization=args.provider_authorization,
            registry_path=args.registry_path,
            export_directory=args.export_directory,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            max_pages_per_query=1,
            max_runtime_seconds=900,
        )
        self.assertIn("utils.google_search_discovery", command)
        self.assertEqual(command[command.index("--discovery-mode") + 1], "authoritative")
        self.assertIn("--registry-run-id", command)
        self.assertNotIn("--registry-resume-run-id", command)
        self.assertIn("--provider-authorization", command)
        self.assertEqual(command[command.index("--max-pages-per-query") + 1], "1")
        self.assertEqual(command[command.index("--max-runtime-seconds") + 1], "900")
        self.assertNotIn("maps.py", command)

    def test_staged_discovery_command_pauses_without_verification_document(self):
        staged_registry = self.root / "staged-v11.db"
        initialize_registry(staged_registry, schema_version=11)
        args = self.args(run_id="staged-release", command="discover")
        args.registry_path = str(staged_registry)
        args.provider_authorization = str(write_search_authorization(
            self.root,
            query_file=self.query_file,
            run_id=args.run_id,
            event_type="START",
            discovery_mode="authoritative",
            limit=3,
            max_pages_per_query=10,
            delay=0,
            website_verification_policy="website-verification-required-v1",
        ))
        args.website_verification_run_id = None
        args.website_verification_authorization = None
        args.website_verification_max_candidates = None
        runner = Mock(return_value=CompletedProcess([], 9))
        with patch(
            "search_release.create_verified_backup",
            return_value={"path": self.root / "pre.db"},
        ), self.assertRaisesRegex(SearchReleaseError, "exit code 9"):
            execute_search_release(args, runner=runner)
        runner.assert_called_once()
        command = runner.call_args.args[0]
        self.assertIn("--pause-before-website-verification", command)
        self.assertNotIn("--website-verification-authorization", command)

    def test_invalid_authorization_fails_before_backup_or_runner(self):
        args = self.args()
        Path(args.provider_authorization).write_text("{}", encoding="utf-8")
        runner = Mock()
        with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
            SearchReleaseError, "authorization fields",
        ):
            execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()

    def test_schema_v9_is_required_before_backup_or_runner(self):
        connection = sqlite3.connect(self.registry)
        try:
            connection.executescript(
                """DROP TABLE discovery_result_classifications;
                   DROP TABLE discovery_run_authorizations;
                   DROP TABLE discovery_run_metadata;
                   PRAGMA user_version=8;"""
            )
            connection.commit()
        finally:
            connection.close()
        args = self.args()
        runner = Mock()
        with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
            SearchReleaseError, "requires schema v9",
        ):
            execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()

    def test_browser_readiness_failure_prevents_backup_and_runner(self):
        args = self.args()
        runner = Mock()
        self.browser_preflight.side_effect = RuntimeError("browser mismatch")
        with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
            SearchReleaseError, "browser mismatch",
        ):
            execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()

    def test_lock_spans_backups_runner_and_verification(self):
        args = self.args()
        events = []

        def assert_locked(event, value):
            events.append(event)
            with self.assertRaises(ProductionReleaseLockError):
                with production_release_lock(self.registry, owner="competitor"):
                    pass
            return value

        backups = iter((
            {"path": self.root / "pre.db"},
            {"path": self.root / "post.db"},
        ))

        def backup(*_args, **_kwargs):
            return assert_locked("backup", next(backups))

        def runner(*_args, **_kwargs):
            return assert_locked("runner", CompletedProcess([], 0))

        def verify(*_args, **_kwargs):
            return assert_locked("verify", {"manifest": self.root / "manifest.json"})

        with (
            patch("search_release.create_verified_backup", side_effect=backup),
            patch("search_release._run_status", return_value="SUCCESS"),
            patch("search_release.verify_search_run_publication", side_effect=verify),
        ):
            result = execute_search_release(args, runner=runner)
        self.assertEqual(events, ["backup", "runner", "verify", "backup"])
        self.assertEqual(result["status"], "SUCCESS")
        self.assertTrue(result["production_lock"].exists())

    def test_isolated_release_creates_verified_backups_and_publication(self):
        args = self.args(run_id="integrated-release")
        configuration = build_search_run_configuration(
            self.query_file,
            discovery_mode="authoritative",
            new_company_limit=3,
            max_new_per_query=None,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
        )
        authorization = validate_provider_authorization_document(
            args.provider_authorization,
            configuration=configuration,
            run_id=args.run_id,
            event_type="START",
        )

        def runner(*_args, **_kwargs):
            session = AuthoritativeSearchSession(
                self.registry,
                args.export_directory,
                mode="authoritative",
                run_id=args.run_id,
                run_configuration_hash=configuration.configuration_sha256,
                run_configuration=configuration.canonical_payload,
                provider_authorization=authorization,
                queries=configuration.query_plan.queries,
                new_company_limit=configuration.new_company_limit,
            )
            session.start_query(0)
            session.finish_query(0, "NO_RESULTS")
            session.complete()
            return CompletedProcess([], 0)

        result = execute_search_release(args, runner=runner)
        self.assertEqual(result["status"], "SUCCESS")
        self.assertTrue(result["publication"]["manifest"].is_file())
        self.assertTrue(result["pre_backup"]["manifest"].is_file())
        self.assertTrue(result["post_backup"]["manifest"].is_file())

    def test_contended_lock_fails_before_backup_runner_or_registry_change(self):
        args = self.args()
        runner = Mock()
        with production_release_lock(self.registry, owner="maps"):
            with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
                SearchReleaseError, "Another guarded release",
            ):
                execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()
        connection = sqlite3.connect(self.registry)
        try:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_runs"
            ).fetchone()[0], 0)
        finally:
            connection.close()

    def test_runner_failure_preserves_only_verified_prebackup(self):
        args = self.args()
        backup = Mock(return_value={"path": self.root / "pre.db"})
        with patch("search_release.create_verified_backup", backup), self.assertRaisesRegex(
            SearchReleaseError, "exit code 9.*verified pre-run backup",
        ):
            execute_search_release(
                args, runner=Mock(return_value=CompletedProcess([], 9)),
            )
        self.assertEqual(backup.call_count, 1)

    def test_backup_failure_prevents_runner(self):
        args = self.args()
        runner = Mock()
        with patch(
            "search_release.create_verified_backup",
            side_effect=RuntimeError("backup verification failed"),
        ), self.assertRaisesRegex(SearchReleaseError, "backup verification failed"):
            execute_search_release(args, runner=runner)
        runner.assert_not_called()

    def test_publication_failure_prevents_post_backup(self):
        args = self.args()
        backup = Mock(return_value={"path": self.root / "pre.db"})
        with (
            patch("search_release.create_verified_backup", backup),
            patch("search_release._run_status", return_value="SUCCESS"),
            patch(
                "search_release.verify_search_run_publication",
                side_effect=RuntimeError("publication mismatch"),
            ),
            self.assertRaisesRegex(SearchReleaseError, "publication mismatch"),
        ):
            execute_search_release(
                args, runner=Mock(return_value=CompletedProcess([], 0)),
            )
        self.assertEqual(backup.call_count, 1)

    def test_protected_registry_is_rejected_before_backup_or_runner(self):
        args = self.args()
        args.registry_path = "data/company_registry.db"
        runner = Mock()
        with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
            SearchReleaseError, "protected production/shadow",
        ):
            execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()

    def test_export_path_containing_registry_fails_before_backup_or_runner(self):
        args = self.args()
        args.export_directory = str(self.root)
        runner = Mock()
        with patch("search_release.create_verified_backup") as backup, self.assertRaisesRegex(
            SearchReleaseError, "cannot contain the SQLite database",
        ):
            execute_search_release(args, runner=runner)
        backup.assert_not_called()
        runner.assert_not_called()
