import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.maps_authoritative import AuthoritativeMapsSession, maps_observation
from company_registry.production_lock import production_release_lock
from company_registry.schema import SCHEMA_VERSION
from company_registry.storage import initialize_registry
from utils.run_acceptance_budget import RunAcceptanceBudget
from local_release import (
    DEFAULT_BROWSER_HOME,
    DEFAULT_LOCAL_EXPORTS,
    DEFAULT_LOCAL_REGISTRY,
    LocalReleaseError,
    LocalReleaseCompletedWithWarnings,
    build_maps_command,
    build_parser,
    create_verified_backup,
    execute_release,
    validate_registry_path,
    verify_sqlite_backup,
)


class LocalReleaseTests(TestCase):
    def make_registry(self, root: Path) -> Path:
        database = root / "registry.db"
        initialize_registry(database)
        return database

    def release_args(self, root: Path, registry: Path, command: str = "run") -> Namespace:
        query_file = root / "queries.txt"
        query_file.write_text("software companies Tunis\n", encoding="utf-8")
        return Namespace(
            command=command,
            query_file=str(query_file),
            max_new=3,
            run_id="local-20261010",
            registry_path=str(registry),
            backup_directory=str(root / "backups"),
            export_directory=str(root / "exports"),
            browser_home=str(root / "browser-home"),
            show_browser=False,
            diagnostic_stack_interval_seconds=None,
            max_new_per_query=None,
            visit_company_websites=False,
            suggested_ext=None,
            query_delay_seconds=5.0,
            max_runtime_minutes=240.0,
            max_consecutive_query_failures=3,
        )

    def test_parser_uses_permanent_local_defaults(self):
        args = build_parser().parse_args([
            "run", "--query-file", "queries.txt", "--max-new", "3",
            "--run-id", "daily-1",
        ])
        self.assertEqual(Path(args.registry_path), DEFAULT_LOCAL_REGISTRY)
        self.assertEqual(Path(args.export_directory), DEFAULT_LOCAL_EXPORTS)
        self.assertEqual(Path(args.browser_home), DEFAULT_BROWSER_HOME)
        self.assertFalse(args.show_browser)
        self.assertIsNone(args.diagnostic_stack_interval_seconds)
        self.assertIsNone(args.max_new_per_query)
        self.assertFalse(args.visit_company_websites)
        self.assertIsNone(args.suggested_ext)
        self.assertEqual(args.query_delay_seconds, 5.0)
        self.assertEqual(args.max_runtime_minutes, 240.0)
        self.assertEqual(args.max_consecutive_query_failures, 3)

    def test_fresh_command_is_fixed_to_authoritative_local_options(self):
        command = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1",
        )
        self.assertIn("authoritative", command)
        self.assertIn("--registry-run-id", command)
        self.assertNotIn("--resume-run-id", command)
        self.assertNotIn("--allow-production-registry", command)
        self.assertEqual(command[command.index("--limit") + 1], "3")

    def test_resume_command_uses_only_explicit_resume_id(self):
        command = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1", resume=True,
        )
        self.assertIn("--resume-run-id", command)
        self.assertNotIn("--registry-run-id", command)
        self.assertEqual(command[command.index("--resume-run-id") + 1], "daily-1")

    def test_per_query_limit_is_optional_and_forwarded(self):
        default = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1",
        )
        self.assertNotIn("--max-new-per-query", default)
        capped = build_maps_command(
            query_file="queries.txt", max_new=3, max_new_per_query=2,
            run_id="daily-1",
        )
        self.assertEqual(capped[capped.index("--max-new-per-query") + 1], "2")

    def test_show_browser_is_forwarded_for_resume(self):
        command = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1",
            resume=True, show_browser=True,
        )
        self.assertIn("--show-browser", command)

    def test_runtime_controls_are_always_forwarded(self):
        command = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1",
            query_delay_seconds=7.5, max_runtime_minutes=180,
            max_consecutive_query_failures=2,
        )
        self.assertEqual(command[command.index("--query-delay-seconds") + 1], "7.5")
        self.assertEqual(command[command.index("--max-runtime-minutes") + 1], "180")
        self.assertEqual(
            command[command.index("--max-consecutive-query-failures") + 1],
            "2",
        )

    def test_website_opt_in_and_normalized_extensions_are_forwarded(self):
        command = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1",
            visit_company_websites=True,
            suggested_extensions=["/Contact-Us/", "CONTACT", "about-us"],
        )
        self.assertIn("--visit-company-websites", command)
        extensions = [
            command[index + 1]
            for index, value in enumerate(command)
            if value == "--suggested-ext"
        ]
        self.assertEqual(extensions, ["contact", "about"])
        self.assertIn("maps-dual-purpose-v4-confirmed-geography", command)

    def test_suggested_extensions_without_opt_in_fail_before_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            args.suggested_ext = ["contact"]
            runner = Mock()
            with patch("local_release.create_verified_backup") as backup, self.assertRaisesRegex(
                LocalReleaseError, "requires --visit-company-websites",
            ):
                execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_stack_snapshot_watchdog_cannot_be_forwarded(self):
        default = build_maps_command(
            query_file="queries.txt", max_new=3, run_id="daily-1", resume=True,
        )
        self.assertNotIn("--diagnostic-stack-interval-seconds", default)
        with self.assertRaisesRegex(
            LocalReleaseError, "faulthandler watchdog is unsafe"
        ):
            build_maps_command(
                query_file="queries.txt", max_new=3, run_id="daily-1",
                diagnostic_stack_interval_seconds=30,
            )

    def test_invalid_runtime_setting_fails_before_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            args.max_runtime_minutes = 0
            runner = Mock()
            with patch("local_release.create_verified_backup") as backup, self.assertRaisesRegex(
                LocalReleaseError, "--max-runtime-minutes must be > 0",
            ):
                execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_production_and_shadow_paths_are_rejected(self):
        for relative in ("data/company_registry.db", "data/company_registry_shadow.db"):
            with self.subTest(relative=relative), self.assertRaisesRegex(
                LocalReleaseError, "protected production/shadow"
            ):
                validate_registry_path(relative)

    def test_backup_is_online_verified_private_and_manifested(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            result = create_verified_backup(
                registry, root / "backups", label="pre-run",
                now=datetime(2026, 10, 10, tzinfo=timezone.utc),
            )
            self.assertEqual(result["schema_version"], SCHEMA_VERSION)
            self.assertEqual(result["integrity_check"], "ok")
            self.assertEqual(result["foreign_key_violations"], 0)
            self.assertEqual(result["path"].stat().st_mode & 0o777, 0o600)
            record = json.loads(result["manifest"].read_text(encoding="utf-8"))
            self.assertEqual(record["sha256"], result["sha256"])
            self.assertEqual(verify_sqlite_backup(result["path"])["sha256"], result["sha256"])

    def test_backup_never_overwrites_an_existing_name(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            instant = datetime(2026, 10, 10, tzinfo=timezone.utc)
            create_verified_backup(registry, root / "backups", now=instant)
            with self.assertRaisesRegex(LocalReleaseError, "Refusing to overwrite"):
                create_verified_backup(registry, root / "backups", now=instant)

    def test_invalid_backup_fails_verification(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / "old.db"
            connection = sqlite3.connect(database)
            connection.execute("PRAGMA user_version=2")
            connection.close()
            with self.assertRaisesRegex(LocalReleaseError, "requires a compatible schema"):
                verify_sqlite_backup(database)

    def test_required_backup_failure_prevents_maps_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            runner = Mock()
            with patch(
                "local_release.create_verified_backup",
                side_effect=LocalReleaseError("verification failed"),
            ), self.assertRaisesRegex(LocalReleaseError, "verification failed"):
                execute_release(args, runner=runner)
            runner.assert_not_called()

    def test_shared_release_lock_contention_prevents_maps_backup_and_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            runner = Mock()
            with production_release_lock(registry, owner="search"):
                with (
                    patch("local_release.create_verified_backup") as backup,
                    self.assertRaisesRegex(
                        LocalReleaseError, "Another guarded release",
                    ),
                ):
                    execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_stack_watchdog_option_fails_before_backup_or_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            args.diagnostic_stack_interval_seconds = 30
            runner = Mock()
            with (
                patch("local_release.create_verified_backup") as backup,
                self.assertRaisesRegex(
                    LocalReleaseError, "faulthandler watchdog is unsafe"
                ),
            ):
                execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_malformed_query_spec_fails_before_backup_or_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            Path(args.query_file).write_text(
                "software Tokyo\tTokyo\n", encoding="utf-8"
            )
            runner = Mock()
            with (
                patch("local_release.create_verified_backup") as backup,
                self.assertRaisesRegex(
                    LocalReleaseError, "exactly three tab-separated fields"
                ),
            ):
                execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_missing_wslg_display_fails_before_backup_or_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            args.show_browser = True
            runner = Mock()
            with (
                patch(
                    "local_release.validate_wslg_display",
                    side_effect=ValueError("WSLg display unavailable"),
                ),
                patch("local_release.create_verified_backup") as backup,
                self.assertRaisesRegex(LocalReleaseError, "WSLg display unavailable"),
            ):
                execute_release(args, runner=runner)
            backup.assert_not_called()
            runner.assert_not_called()

    def test_subprocess_failure_is_reported_and_home_is_isolated(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            runner = Mock(return_value=CompletedProcess([], 9))
            with self.assertRaisesRegex(
                LocalReleaseError,
                r"exit code 9.*logs/writer_lease\.jsonl",
            ):
                execute_release(args, runner=runner)
            kwargs = runner.call_args.kwargs
            self.assertEqual(kwargs["env"]["HOME"], str((root / "browser-home").resolve()))
            self.assertFalse(kwargs["check"])

    def test_success_verifies_exports_and_creates_post_backup(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            backups = [
                {"path": root / "pre.db"},
                {"path": root / "post.db"},
            ]
            exports = {
                name: {"csv": root / f"{name}.csv", "manifest": root / f"{name}.json"}
                for name in ("discovery", "employment", "mission")
            }
            with patch("local_release.create_verified_backup", side_effect=backups) as backup, patch(
                "local_release._run_status", return_value="SUCCESS"
            ), patch("local_release.verify_run_exports", return_value=exports) as verify:
                result = execute_release(
                    args, runner=Mock(return_value=CompletedProcess([], 0))
                )
            self.assertEqual(result["status"], "SUCCESS")
            self.assertEqual(
                result["lease_diagnostics"],
                registry.parent / "logs/writer_lease.jsonl",
            )
            self.assertEqual(backup.call_count, 2)
            verify.assert_called_once_with(
                registry.resolve(), args.run_id, (root / "exports").resolve()
            )

    def test_verified_target_achieved_partial_is_reported_as_warnings(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry, command="resume")
            session = AuthoritativeMapsSession(
                registry,
                root / "exports",
                run_id=args.run_id,
                new_company_limit=1,
            )
            session.configure_queries(["software companies Tunis"])
            session.start_query(0)
            session.resolve(
                maps_observation({
                    "title": "Warning Company",
                    "map_link": (
                        "https://www.google.com/maps/place/Warning/"
                        "data=!4m1!1sChIJ-Local-Warning"
                    ),
                    "webpage": "https://warning.test",
                    "phone_number": "+216 71 000001",
                    "address": "1 Tunis Street, Tunis",
                }, query="software companies Tunis",
                    observed_at="2026-12-15T12:00:00+00:00"),
                RunAcceptanceBudget(1),
                query_index=0,
            )
            session.finish_query(0, "FAILED")
            session.complete(status="PARTIAL")

            with self.assertRaisesRegex(
                LocalReleaseCompletedWithWarnings,
                "verified completion with warnings.*Exit code remains 1",
            ):
                execute_release(
                    args, runner=Mock(return_value=CompletedProcess([], 0))
                )

    def test_export_verification_failure_remains_fatal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry)
            with patch(
                "local_release.create_verified_backup",
                return_value={"path": root / "pre.db"},
            ), patch(
                "local_release._run_status", return_value="SUCCESS",
            ), patch(
                "local_release.verify_run_exports",
                side_effect=OSError("manifest mismatch"),
            ), self.assertRaisesRegex(OSError, "manifest mismatch"):
                execute_release(
                    args, runner=Mock(return_value=CompletedProcess([], 0))
                )

    def test_resume_requires_an_existing_run_before_launch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            registry = self.make_registry(root)
            args = self.release_args(root, registry, command="resume")
            runner = Mock()
            with self.assertRaisesRegex(LocalReleaseError, "unknown run ID"):
                execute_release(args, runner=runner)
            runner.assert_not_called()
