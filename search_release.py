"""Guarded release wrapper for independently authorized company Search."""

from __future__ import annotations

from argparse import ArgumentParser, Namespace
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Callable, Sequence

from company_registry.production_lock import (
    ProductionReleaseLockError,
    production_release_lock,
)
from company_registry.search_authoritative import validate_search_authoritative_paths
from company_registry.search_exports import verify_search_run_publication
from local_release import (
    create_verified_backup,
    validate_registry_path,
    verify_sqlite_backup,
)
from utils.provider_authorization import validate_provider_authorization_document
from utils.search_browser import (
    DEFAULT_SEARCH_CHROME_BINARY,
    DEFAULT_SEARCH_CHROMEDRIVER,
    SearchBrowserConfig,
    preflight_search_browser,
)
from utils.search_run_config import build_search_run_configuration


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_SEARCH_REGISTRY = PROJECT_ROOT / "data/local_registry/company_registry.db"
DEFAULT_SEARCH_EXPORTS = PROJECT_ROOT / "data/local_registry/search_exports"


class SearchReleaseError(RuntimeError):
    """A guarded Search release precondition or verification failed."""


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def build_search_command(
    *,
    query_file: str | Path,
    max_new: int,
    run_id: str,
    provider_authorization: str | Path,
    registry_path: str | Path = DEFAULT_SEARCH_REGISTRY,
    export_directory: str | Path = DEFAULT_SEARCH_EXPORTS,
    resume: bool = False,
    max_new_per_query: int | None = None,
    max_pages_per_query: int | None = None,
    max_runtime_seconds: int = 300,
    query_delay_seconds: float = 3,
    result_timeout_seconds: float = 15,
    windowed: bool = False,
    chrome_binary: str | Path = DEFAULT_SEARCH_CHROME_BINARY,
    chromedriver: str | Path = DEFAULT_SEARCH_CHROMEDRIVER,
    search_profile: str | Path | None = None,
    incremental: bool = False,
    rebuild: bool = False,
    website_verification_run_id: str | None = None,
    website_verification_authorization: str | Path | None = None,
    website_verification_max_candidates: int | None = None,
    website_verification_target_country: str = "Tunisia",
    website_verification_target_city: str = "",
) -> list[str]:
    """Construct the fixed independent authoritative Search command."""
    if max_new < 0:
        raise SearchReleaseError("--max-new must be >= 0")
    if max_new_per_query is not None and max_new_per_query < 1:
        raise SearchReleaseError("--max-new-per-query must be >= 1")
    if query_delay_seconds < 0:
        raise SearchReleaseError("--query-delay-seconds must be >= 0")
    if result_timeout_seconds <= 0:
        raise SearchReleaseError("--result-timeout-seconds must be > 0")
    if max_pages_per_query is not None and (
        isinstance(max_pages_per_query, bool)
        or not isinstance(max_pages_per_query, int)
        or max_pages_per_query < 1
    ):
        raise SearchReleaseError("--max-pages-per-query must be >= 1")
    if (
        isinstance(max_runtime_seconds, bool)
        or not isinstance(max_runtime_seconds, int)
        or max_runtime_seconds < 1
    ):
        raise SearchReleaseError("--max-runtime-seconds must be >= 1")
    if not run_id.strip():
        raise SearchReleaseError("--run-id must not be empty")
    if search_profile is not None and not windowed:
        raise SearchReleaseError("--search-profile requires --windowed")
    identifier = "--registry-resume-run-id" if resume else "--registry-run-id"
    export_path = _resolved(export_directory)
    command = [
        sys.executable,
        "-m", "utils.google_search_discovery",
        "--query-file", str(_resolved(query_file)),
        "--limit", str(max_new),
        "--delay", str(query_delay_seconds),
        "--timeout", str(result_timeout_seconds),
        "--max-runtime-seconds", str(max_runtime_seconds),
        "--discovery-mode", "authoritative",
        "--registry-database", str(_resolved(registry_path)),
        identifier, run_id,
        "--provider-authorization", str(_resolved(provider_authorization)),
        "--authoritative-export-dir", str(export_path),
        "--output", str(export_path / ".authoritative-no-legacy-output.csv"),
        "--chrome-binary", str(_resolved(chrome_binary)),
        "--chromedriver", str(_resolved(chromedriver)),
    ]
    if max_new_per_query is not None:
        command.extend(["--max-new-per-query", str(max_new_per_query)])
    if max_pages_per_query is not None:
        command.extend(["--max-pages-per-query", str(max_pages_per_query)])
    if windowed:
        command.append("--windowed")
    if search_profile is not None:
        command.extend(["--search-profile", str(_resolved(search_profile))])
    if incremental:
        command.append("--incremental")
    if rebuild:
        command.append("--rebuild")
    if website_verification_run_id is not None:
        if website_verification_max_candidates is None or website_verification_max_candidates < 1:
            raise SearchReleaseError("website verification maximum must be >= 1")
        command.extend([
            "--website-verification-run-id", website_verification_run_id,
            "--website-verification-authorization",
            str(_resolved(website_verification_authorization)),
            "--website-verification-max-candidates",
            str(website_verification_max_candidates),
            "--website-verification-target-country", website_verification_target_country,
            "--website-verification-target-city", website_verification_target_city,
        ])
    return command


def _read_run(registry: Path, run_id: str):
    connection = sqlite3.connect(f"file:{registry}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        run = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        metadata = connection.execute(
            "SELECT * FROM discovery_run_metadata WHERE run_id=?", (run_id,),
        ).fetchone()
        queries = connection.execute(
            "SELECT query_index, query_text FROM discovery_run_queries "
            "WHERE run_id=? ORDER BY query_index",
            (run_id,),
        ).fetchall()
        return run, metadata, queries
    finally:
        connection.close()


def _validate_registry_and_selection(
    registry: Path,
    *,
    run_id: str,
    resume: bool,
    configuration,
) -> None:
    verification = verify_sqlite_backup(registry)
    if verification["schema_version"] < 9:
        raise SearchReleaseError(
            "Guarded Search release requires schema v9 or newer"
        )
    run, metadata, queries = _read_run(registry, run_id)
    if not resume:
        if run is not None:
            raise SearchReleaseError(f"Fresh Search run ID already exists: {run_id}")
        return
    if run is None:
        raise SearchReleaseError(f"Cannot resume unknown Search run ID: {run_id}")
    if run["status"] != "INTERRUPTED":
        raise SearchReleaseError(
            f"Search run {run_id!r} in {run['status']} state cannot resume"
        )
    if run["lease_owner"] is not None or run["lease_expires_at"] is not None:
        raise SearchReleaseError(
            f"Search run {run_id!r} retains writer ownership and cannot resume"
        )
    if metadata is None or metadata["source_system"] != "GOOGLE_SEARCH":
        raise SearchReleaseError("Search resume requires schema-v9 run metadata")
    if run["run_config_hash"] != configuration.configuration_sha256:
        raise SearchReleaseError("Search resume configuration hash mismatch")
    if run["new_company_limit"] != configuration.new_company_limit:
        raise SearchReleaseError("Search resume global budget mismatch")
    if run["max_new_per_query"] != configuration.max_new_per_query:
        raise SearchReleaseError("Search resume per-query budget mismatch")
    actual_queries = tuple(row["query_text"] for row in queries)
    if actual_queries != configuration.query_plan.queries:
        raise SearchReleaseError("Search resume query ledger mismatch")


def _run_status(registry: Path, run_id: str) -> str | None:
    run, _metadata, _queries = _read_run(registry, run_id)
    return None if run is None else str(run["status"])


def execute_search_release(
    args: Namespace,
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    browser_preflight: Callable | None = None,
) -> dict[str, object]:
    """Lock, back up, run, verify, and back up one authorized Search release."""
    try:
        registry = validate_registry_path(args.registry_path)
    except Exception as error:
        raise SearchReleaseError(str(error)) from error
    query_file = _resolved(args.query_file)
    authorization_path = _resolved(args.provider_authorization)
    export_directory = _resolved(args.export_directory)
    resume = args.command == "resume"
    try:
        validate_search_authoritative_paths(
            registry, export_directory, mode="authoritative",
        )
        configuration = build_search_run_configuration(
            query_file,
            discovery_mode="authoritative",
            new_company_limit=args.max_new,
            max_new_per_query=args.max_new_per_query,
            maximum_pages_per_query=args.max_pages_per_query,
            maximum_runtime_seconds=args.max_runtime_seconds,
            query_delay_seconds=args.query_delay_seconds,
            result_timeout_seconds=args.result_timeout_seconds,
            windowed=args.windowed,
            incremental=args.incremental,
            rebuild=args.rebuild,
        )
        expected_classifier = None
        if resume:
            _run, metadata, _queries = _read_run(registry, args.run_id)
            if metadata is not None:
                expected_classifier = metadata["classifier_version"]
        authorization_options = {}
        if expected_classifier is not None:
            authorization_options["expected_classifier_version"] = expected_classifier
        validate_provider_authorization_document(
            authorization_path,
            configuration=configuration,
            run_id=args.run_id,
            event_type=("RESUME" if resume else "START"),
            **authorization_options,
        )
    except (OSError, UnicodeError, ValueError, RuntimeError, sqlite3.Error) as error:
        raise SearchReleaseError(f"Search release preflight failed: {error}") from error
    command = build_search_command(
        query_file=query_file,
        max_new=args.max_new,
        max_new_per_query=args.max_new_per_query,
        max_pages_per_query=args.max_pages_per_query,
        max_runtime_seconds=args.max_runtime_seconds,
        query_delay_seconds=args.query_delay_seconds,
        result_timeout_seconds=args.result_timeout_seconds,
        run_id=args.run_id,
        provider_authorization=authorization_path,
        registry_path=registry,
        export_directory=export_directory,
        resume=resume,
        windowed=args.windowed,
        chrome_binary=args.chrome_binary,
        chromedriver=args.chromedriver,
        search_profile=args.search_profile,
        incremental=args.incremental,
        rebuild=args.rebuild,
        website_verification_run_id=args.website_verification_run_id,
        website_verification_authorization=args.website_verification_authorization,
        website_verification_max_candidates=args.website_verification_max_candidates,
        website_verification_target_country=args.website_verification_target_country,
        website_verification_target_city=args.website_verification_target_city,
    )
    try:
        with production_release_lock(
            registry, owner=f"search:{args.command}:{args.run_id}",
        ) as release_lock:
            _validate_registry_and_selection(
                registry,
                run_id=args.run_id,
                resume=resume,
                configuration=configuration,
            )
            schema_version = verify_sqlite_backup(registry)["schema_version"]
            if schema_version >= 11:
                if not all((
                    args.website_verification_run_id,
                    args.website_verification_authorization,
                    args.website_verification_max_candidates,
                )):
                    raise SearchReleaseError(
                        "schema-v11 release requires exact website verification scope"
                    )
                if not _resolved(args.website_verification_authorization).is_file():
                    raise SearchReleaseError(
                        "website verification authorization document is missing"
                    )
            try:
                readiness = (browser_preflight or preflight_search_browser)(
                    SearchBrowserConfig(
                        chrome_binary=args.chrome_binary,
                        chromedriver=args.chromedriver,
                        windowed=args.windowed,
                        profile_directory=args.search_profile,
                    )
                )
            except (OSError, ValueError, RuntimeError) as error:
                raise SearchReleaseError(
                    f"Search browser preflight failed: {error}"
                ) from error
            pre_backup = create_verified_backup(
                registry, args.backup_directory, label=f"pre-search-{args.run_id}",
            )
            completed = runner(command, cwd=PROJECT_ROOT, check=False)
            if completed.returncode != 0:
                raise SearchReleaseError(
                    f"Search process failed with exit code {completed.returncode}; "
                    f"verified pre-run backup: {pre_backup['path']}"
                )
            status = _run_status(registry, args.run_id)
            if status != "SUCCESS":
                raise SearchReleaseError(
                    f"Search run {args.run_id} ended with status "
                    f"{status or 'MISSING'}, not SUCCESS; verified pre-run backup: "
                    f"{pre_backup['path']}"
                )
            publication = verify_search_run_publication(
                registry, args.run_id, export_directory,
            )
            post_backup = create_verified_backup(
                registry, args.backup_directory, label=f"post-search-{args.run_id}",
            )
            return {
                "status": status,
                "command": command,
                "pre_backup": pre_backup,
                "post_backup": post_backup,
                "publication": publication,
                "browser_readiness": readiness,
                "production_lock": release_lock.path,
            }
    except ProductionReleaseLockError as error:
        raise SearchReleaseError(str(error)) from error
    except SearchReleaseError:
        raise
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        raise SearchReleaseError(f"Search release failed safely: {error}") from error


def build_parser() -> ArgumentParser:
    parser = ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "resume"):
        operation = subparsers.add_parser(name)
        operation.add_argument("--query-file", required=True)
        operation.add_argument("--max-new", required=True, type=int)
        operation.add_argument("--max-new-per-query", type=int)
        operation.add_argument("--max-pages-per-query", type=int)
        operation.add_argument("--max-runtime-seconds", type=int, default=300)
        operation.add_argument("--query-delay-seconds", type=float, default=3)
        operation.add_argument("--result-timeout-seconds", type=float, default=15)
        operation.add_argument("--run-id", required=True)
        operation.add_argument("--provider-authorization", required=True)
        operation.add_argument("--registry-path", default=str(DEFAULT_SEARCH_REGISTRY))
        operation.add_argument("--backup-directory")
        operation.add_argument("--export-directory", default=str(DEFAULT_SEARCH_EXPORTS))
        operation.add_argument("--chrome-binary", default=str(DEFAULT_SEARCH_CHROME_BINARY))
        operation.add_argument("--chromedriver", default=str(DEFAULT_SEARCH_CHROMEDRIVER))
        operation.add_argument("--windowed", action="store_true")
        operation.add_argument("--search-profile")
        operation.add_argument("--incremental", action="store_true")
        operation.add_argument("--rebuild", action="store_true")
        operation.add_argument("--website-verification-run-id")
        operation.add_argument("--website-verification-authorization")
        operation.add_argument("--website-verification-max-candidates", type=int)
        operation.add_argument("--website-verification-target-country", default="Tunisia")
        operation.add_argument("--website-verification-target-city", default="")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = execute_search_release(args)
        print(f"Search run status: {result['status']}")
        print(f"Search manifest: {result['publication']['manifest']}")
        print(f"Post-run backup: {result['post_backup']['path']}")
        return 0
    except (SearchReleaseError, OSError, sqlite3.Error, ValueError) as error:
        print(f"Search release failed safely: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
