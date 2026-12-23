"""Fenced FINALIZING and read-only terminal recovery for Search datasets."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable
from uuid import uuid4

from company_registry.run_lease import (
    acquire_finalization_lease,
    heartbeat_run_lease,
    release_run_lease,
)
from company_registry.run_lifecycle import transition_run
from company_registry.search_authoritative import validate_search_authoritative_paths
from company_registry.search_exports import (
    SearchPublicationError,
    derive_persisted_search_outcome,
    publish_search_dataset,
    publish_search_run,
    verify_search_dataset,
)
from company_registry.storage import open_registry_readonly


FailureInjector = Callable[[str], None]


class SearchExportRecoveryError(RuntimeError):
    """Search export recovery eligibility or verification failed."""


class SearchExportRecoveryConflictError(SearchExportRecoveryError):
    """An explicit terminal recovery destination conflicts with SQLite."""


def _run_evidence(database: Path, run_id: str) -> tuple[dict, dict]:
    connection = open_registry_readonly(database)
    try:
        integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            raise SearchExportRecoveryError(
                f"Registry integrity verification failed: {integrity}"
            )
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise SearchExportRecoveryError("Registry has foreign-key violations")
        run = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        metadata = connection.execute(
            "SELECT * FROM discovery_run_metadata WHERE run_id=?", (run_id,),
        ).fetchone()
        if run is None:
            raise SearchExportRecoveryError(f"Unknown discovery run: {run_id}")
        if metadata is None or metadata["source_system"] != "GOOGLE_SEARCH":
            raise SearchExportRecoveryError("Run is not an audited company Search run")
        return dict(run), dict(metadata)
    finally:
        connection.close()


def recover_finalizing_search_run(
    database: str | Path,
    export_root: str | Path,
    run_id: str,
    *,
    lease_seconds: int = 120,
    lease_owner: str | None = None,
    failure_injector: FailureInjector | None = None,
) -> dict:
    """Rebuild, verify, and terminally transition one fenced FINALIZING run."""
    database_path, export_path = validate_search_authoritative_paths(
        database, export_root, mode="authoritative-canary",
    )
    run, metadata = _run_evidence(database_path, run_id)
    if run["status"] != "FINALIZING":
        raise SearchExportRecoveryError(
            f"Run status {run['status']!r} is not FINALIZING"
        )
    outcome = derive_persisted_search_outcome(database_path, run_id)
    if outcome.status.value not in {"SUCCESS", "PARTIAL"}:
        raise SearchExportRecoveryError(
            f"Durable Search evidence derives {outcome.status.value}, not completion"
        )
    owner = lease_owner or f"search-finalizer-{uuid4()}"
    acquired = False
    acquire_finalization_lease(
        database_path,
        run_id,
        owner,
        expected_config_hash=metadata["configuration_hash"],
        expected_new_company_limit=run["new_company_limit"],
        lease_seconds=lease_seconds,
    )
    acquired = True
    try:
        publication = publish_search_run(
            database_path,
            run_id,
            export_path,
            intended_status=outcome.status.value,
            failure_injector=failure_injector,
        )
        heartbeat_run_lease(
            database_path, run_id, owner, lease_seconds=lease_seconds,
        )
        if failure_injector:
            failure_injector("after_dataset_verified_before_terminal")
        transition_run(
            database_path, run_id, outcome.status.value, lease_owner=owner,
        )
        return {
            "run_id": run_id,
            "status": outcome.status.value,
            "termination_reason": outcome.termination_reason.value,
            "publication": publication,
        }
    finally:
        if acquired:
            release_run_lease(database_path, run_id, owner)


def recover_terminal_search_exports(
    database: str | Path,
    run_id: str,
    recovery_destination: str | Path,
    *,
    failure_injector: FailureInjector | None = None,
) -> dict:
    """Publish to a distinct destination without changing terminal status."""
    database_path = Path(database).expanduser().resolve()
    destination = Path(recovery_destination).expanduser().resolve()
    run, _metadata = _run_evidence(database_path, run_id)
    status = run["status"]
    if status not in {"SUCCESS", "PARTIAL"}:
        raise SearchExportRecoveryError(
            f"Run status {status!r} is not eligible for terminal Search recovery"
        )
    if run["lease_owner"] is not None or run["lease_expires_at"] is not None:
        raise SearchExportRecoveryError("Terminal Search run has a residual writer lease")
    if destination == database_path or destination in database_path.parents:
        raise SearchExportRecoveryError(
            "Recovery destination cannot contain the registry database"
        )
    if destination.exists():
        if not destination.is_dir():
            raise SearchExportRecoveryConflictError(
                f"Recovery destination is not a directory: {destination}"
            )
        try:
            verified = verify_search_dataset(database_path, run_id, destination)
        except Exception as error:
            raise SearchExportRecoveryConflictError(
                "Existing recovery destination conflicts with SQLite"
            ) from error
        return {
            "run_id": run_id,
            "status": status,
            "destination": destination,
            "publication": "PRESERVED",
            "verified": verified,
            "registry_status_unchanged": True,
        }

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(
        prefix=f".{destination.name}.recovering-", dir=destination.parent,
    ) as temporary:
        staging = Path(temporary) / "dataset"
        try:
            verified = publish_search_dataset(
                database_path,
                run_id,
                staging,
                intended_status=status,
                failure_injector=failure_injector,
            )
        except (SearchPublicationError, OSError) as error:
            raise SearchExportRecoveryError(
                f"Search dataset recovery failed: {error}"
            ) from error
        if failure_injector:
            failure_injector("before_destination_publish")
        try:
            staging.rename(destination)
        except FileExistsError as error:
            raise SearchExportRecoveryConflictError(
                f"Recovery destination appeared during publication: {destination}"
            ) from error
        if failure_injector:
            failure_injector("after_destination_publish")
        descriptor = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    verified = verify_search_dataset(database_path, run_id, destination)
    current, _metadata = _run_evidence(database_path, run_id)
    if current["status"] != status:
        raise SearchExportRecoveryError(
            f"Registry status changed from {status} to {current['status']}"
        )
    return {
        "run_id": run_id,
        "status": status,
        "destination": destination,
        "publication": "RECOVERED",
        "verified": verified,
        "registry_status_unchanged": True,
    }
