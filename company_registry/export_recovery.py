"""Read-only eligibility checks and atomic publication for terminal-run exports."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

from company_registry.exports import recover_run_exports, verify_run_exports
from company_registry.partial_inspection import inspect_terminal_run
from company_registry.qualification import qualification_policy
from company_registry.storage import open_registry_readonly


ELIGIBLE_STATUSES = frozenset({"SUCCESS", "PARTIAL", "INTERRUPTED"})


class ExportRecoveryError(RuntimeError):
    """The requested export-only recovery is not safe."""


class ExportRecoveryConflictError(ExportRecoveryError):
    """The explicit recovery destination contains conflicting artifacts."""


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _integrity_and_policy(
    database: Path,
    run_id: str,
    requested_policy: str | None,
) -> tuple[dict, str, int]:
    try:
        connection = open_registry_readonly(database)
    except RuntimeError as error:
        raise ExportRecoveryError(
            f"Registry integrity or schema validation failed: {error}"
        ) from error
    try:
        integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            raise ExportRecoveryError(
                f"Registry integrity verification failed: {integrity}"
            )
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise ExportRecoveryError(
                "Registry contains "
                f"{len(foreign_keys)} foreign-key violation(s)"
            )
        row = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Unknown discovery run: {run_id}")
        run = dict(row)
        versions = [item[0] for item in connection.execute(
            """SELECT DISTINCT assessment.policy_version
                 FROM qualification_assessments assessment
                 JOIN discovery_run_decisions decision
                   ON decision.decision_id=assessment.decision_id
                WHERE decision.run_id=? ORDER BY assessment.policy_version""",
            (run_id,),
        )]
        committed = connection.execute(
            """SELECT count(*) FROM discovery_run_decisions
                WHERE run_id=? AND classification='NEW'
                  AND resolution_action='CREATE_COMPANY'
                  AND requires_review=0""",
            (run_id,),
        ).fetchone()[0]
    finally:
        connection.close()

    if requested_policy is None:
        if len(versions) != 1:
            detail = "none are recorded" if not versions else "multiple are recorded"
            raise ExportRecoveryError(
                "--qualification-policy is required because "
                f"{detail} for this run"
            )
        policy_version = versions[0]
    else:
        policy_version = requested_policy
    if versions and policy_version not in versions:
        raise ExportRecoveryError(
            f"Qualification policy {policy_version!r} does not match recorded "
            f"assessment policies {versions}"
        )
    if not versions:
        # With no persisted assessments, the selected policy exists only as
        # manifest provenance, so accept only a currently supported policy.
        qualification_policy(policy_version)
    return run, policy_version, committed


def recover_terminal_run_exports(
    database: str | Path,
    run_id: str,
    recovery_destination: str | Path,
    *,
    policy_version: str | None = None,
    failure_injector: Callable[[str], None] | None = None,
) -> dict:
    """Publish verified exports without changing the registry or run status.

    Existing fully verified destinations are idempotently preserved. Any other
    existing destination is treated as a conflict and is never overwritten.
    """
    database = Path(database).expanduser().resolve()
    destination = Path(recovery_destination).expanduser().resolve()
    run, selected_policy, committed = _integrity_and_policy(
        database, run_id, policy_version,
    )
    status = run["status"]
    if run["run_type"] != "SCRAPE":
        raise ExportRecoveryError(
            f"Export recovery only supports SCRAPE runs, not {run['run_type']}"
        )
    if status not in ELIGIBLE_STATUSES:
        raise ExportRecoveryError(
            f"Run status {status!r} is not eligible for export recovery"
        )
    if committed < 1:
        raise ExportRecoveryError("Run has no committed NEW companies to export")

    inspection = inspect_terminal_run(
        database, run_id, export_directory=None, verify_exports=False,
    )
    lease = inspection["lease"]
    if lease["active"] or lease["terminal_lease_inconsistency"]:
        raise ExportRecoveryError(
            "Terminal run has an active or inconsistent writer lease"
        )
    if not inspection["query_ledger"]["healthy"]:
        raise ExportRecoveryError(
            "Run query ledger is inconsistent: "
            + "; ".join(inspection["query_ledger"]["issues"])
        )
    budget = inspection["new_company_budget"]
    if (
        budget["committed_new_from_decisions"] != committed
        or not budget["ledger_matches_decisions"]
    ):
        raise ExportRecoveryError("Committed company counts are inconsistent")

    if destination.exists():
        if not destination.is_dir():
            raise ExportRecoveryConflictError(
                f"Recovery destination is not a directory: {destination}"
            )
        try:
            verified = verify_run_exports(
                database, run_id, destination,
                policy_version=selected_policy,
            )
        except Exception as error:
            raise ExportRecoveryConflictError(
                "Recovery destination exists but is not the exact verified "
                f"export set for this run: {destination}: {error}"
            ) from error
        return {
            "run_id": run_id,
            "status": status,
            "destination": destination,
            "qualification_policy_version": selected_policy,
            "committed_new": committed,
            "publication": "PRESERVED",
            "verified": verified,
            "registry_status_unchanged": True,
        }

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(
        prefix=f".{destination.name}.recovering-", dir=destination.parent,
    ) as temporary:
        staging = Path(temporary)
        recovered = recover_run_exports(
            database,
            run_id,
            staging,
            policy_version=selected_policy,
            failure_injector=failure_injector,
        )
        verified = verify_run_exports(
            database, run_id, staging, policy_version=selected_policy,
        )
        try:
            staging.rename(destination)
        except FileExistsError as error:
            raise ExportRecoveryConflictError(
                f"Recovery destination appeared during publication: {destination}"
            ) from error
        _fsync_directory(destination.parent)
    verified = verify_run_exports(
        database, run_id, destination, policy_version=selected_policy,
    )

    # Prove that this export-only operation did not alter historical status.
    connection = open_registry_readonly(database)
    try:
        current_status = connection.execute(
            "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()[0]
    finally:
        connection.close()
    if current_status != status:
        raise ExportRecoveryError(
            f"Registry status changed concurrently from {status} to {current_status}"
        )
    return {
        "run_id": run_id,
        "status": status,
        "destination": destination,
        "qualification_policy_version": selected_policy,
        "committed_new": committed,
        "publication": "RECOVERED",
        "rebuilt": recovered["rebuilt"],
        "verified": verified,
        "registry_status_unchanged": True,
    }
