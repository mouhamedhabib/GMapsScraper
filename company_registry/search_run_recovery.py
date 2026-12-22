"""Search-only schema-v8 orphan reconciliation primitives."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Sequence

from company_registry.run_lease import ActiveRunLeaseError, RunResumeError
from company_registry.search_run_metadata import append_search_authorization_event
from company_registry.storage import open_registry
from utils.provider_authorization import ValidatedProviderAuthorization


FailureInjector = Callable[[str], None]


@dataclass(frozen=True)
class SearchOrphanReconciliation:
    """Outcome of one exact, idempotent orphan-reconciliation transaction."""

    run_id: str
    already_interrupted: bool
    interrupted_query_count: int


def _utc_now(now: datetime | None) -> datetime:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("recovery timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _validate_exact_state(
    connection,
    row,
    *,
    run_id: str,
    expected_config_hash: str,
    expected_new_company_limit: int | None,
    expected_max_new_per_query: int | None,
    expected_queries: Sequence[str],
) -> None:
    if row["run_config_hash"] is None:
        raise RunResumeError(
            f"Run {run_id!r} has no durable configuration and cannot recover"
        )
    if row["run_config_hash"] != expected_config_hash:
        raise RunResumeError(f"Run {run_id!r} configuration hash mismatch")
    if row["new_company_limit"] != expected_new_company_limit:
        raise RunResumeError(f"Run {run_id!r} NEW-company limit mismatch")
    if row["max_new_per_query"] != expected_max_new_per_query:
        raise RunResumeError(
            f"Run {run_id!r} per-query NEW-company limit mismatch"
        )
    query_rows = connection.execute(
        """SELECT query_index, query_text
             FROM discovery_run_queries
            WHERE run_id=? ORDER BY query_index""",
        (run_id,),
    ).fetchall()
    actual = [(item["query_index"], item["query_text"]) for item in query_rows]
    if actual != list(enumerate(expected_queries)):
        raise RunResumeError(f"Run {run_id!r} durable query ledger mismatch")


def reconcile_orphaned_search_run(
    database: str | Path,
    run_id: str,
    owner: str,
    *,
    expected_config_hash: str,
    expected_new_company_limit: int | None,
    expected_max_new_per_query: int | None,
    expected_queries: Sequence[str],
    lease_seconds: int = 120,
    now: datetime | None = None,
    failure_injector: FailureInjector | None = None,
    provider_authorization: ValidatedProviderAuthorization | None = None,
) -> SearchOrphanReconciliation:
    """Reconcile an expired Search ``RUNNING`` run; never continue discovery.

    Exact configuration, budgets, and the ordered ledger are validated in the
    same immediate transaction that fences the stale owner, interrupts a stale
    query, marks the run ``INTERRUPTED``, and releases the recovery token.
    Calling the operation again against that exact interrupted state is a
    read-equivalent success.
    """
    if not owner.strip():
        raise ValueError("recovery owner must not be empty")
    if lease_seconds < 1:
        raise ValueError("lease_seconds must be >= 1")
    if not expected_queries:
        raise ValueError("expected_queries must not be empty")

    timestamp = _utc_now(now)
    now_text = timestamp.isoformat()
    expires_text = (timestamp + timedelta(seconds=lease_seconds)).isoformat()
    connection = open_registry(database)
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if row is None:
            raise RunResumeError(f"Unknown discovery run: {run_id}")
        _validate_exact_state(
            connection,
            row,
            run_id=run_id,
            expected_config_hash=expected_config_hash,
            expected_new_company_limit=expected_new_company_limit,
            expected_max_new_per_query=expected_max_new_per_query,
            expected_queries=expected_queries,
        )
        has_metadata = (
            connection.execute("PRAGMA user_version").fetchone()[0] >= 9
            and connection.execute(
                "SELECT 1 FROM discovery_run_metadata WHERE run_id=?", (run_id,),
            ).fetchone() is not None
        )
        if has_metadata and provider_authorization is None:
            raise RunResumeError(
                "schema-v9 Search reconciliation requires RECOVER authorization"
            )
        active = bool(
            row["lease_owner"]
            and row["lease_expires_at"]
            and row["lease_expires_at"] > now_text
        )
        if active:
            raise ActiveRunLeaseError(
                f"Run {run_id!r} has an active writer lease"
            )
        if row["status"] == "INTERRUPTED":
            if provider_authorization is not None:
                if provider_authorization.event_type != "RECOVER":
                    raise ValueError(
                        "RECOVER authorization is required for reconciliation"
                    )
                append_search_authorization_event(
                    connection, run_id=run_id,
                    authorization=provider_authorization,
                    recorded_at=now_text,
                )
            connection.execute(
                """UPDATE discovery_runs
                      SET lease_owner=NULL, lease_expires_at=NULL,
                          heartbeat_at=NULL, updated_at=?
                    WHERE run_id=? AND status='INTERRUPTED'""",
                (now_text, run_id),
            )
            connection.commit()
            return SearchOrphanReconciliation(run_id, True, 0)
        if row["status"] != "RUNNING":
            raise RunResumeError(
                f"Run {run_id!r} in {row['status']} state cannot reconcile an orphan"
            )

        acquired = connection.execute(
            """UPDATE discovery_runs
                  SET lease_owner=?, lease_expires_at=?, heartbeat_at=?, updated_at=?
                WHERE run_id=? AND status='RUNNING'""",
            (owner, expires_text, now_text, now_text, run_id),
        )
        if acquired.rowcount != 1:
            raise RunResumeError(
                f"Run {run_id!r} changed state during orphan reconciliation"
            )
        if failure_injector is not None:
            failure_injector("after_recovery_lease_acquired")

        interrupted = connection.execute(
            """UPDATE discovery_run_queries
                  SET query_status='INTERRUPTED', last_finished_at=?, updated_at=?
                WHERE run_id=? AND query_status='RUNNING'""",
            (now_text, now_text, run_id),
        ).rowcount
        if failure_injector is not None:
            failure_injector("after_stale_queries_interrupted")

        reconciled = connection.execute(
            """UPDATE discovery_runs
                  SET status='INTERRUPTED', finished_at=?, lease_owner=NULL,
                      lease_expires_at=NULL, heartbeat_at=NULL, updated_at=?
                WHERE run_id=? AND status='RUNNING' AND lease_owner=?""",
            (now_text, now_text, run_id, owner),
        )
        if reconciled.rowcount != 1:
            raise RunResumeError(
                f"Run {run_id!r} lost recovery ownership before reconciliation"
            )
        if failure_injector is not None:
            failure_injector("before_reconciliation_commit")
        if provider_authorization is not None:
            if provider_authorization.event_type != "RECOVER":
                raise ValueError("RECOVER authorization is required for reconciliation")
            append_search_authorization_event(
                connection, run_id=run_id,
                authorization=provider_authorization,
                recorded_at=now_text,
            )
        connection.commit()
        return SearchOrphanReconciliation(run_id, False, interrupted)
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()
