"""Read-only terminal-run inspection and PARTIAL continuation planning."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from company_registry.exports import verify_run_export
from company_registry.normalization import canonical_json
from company_registry.storage import open_registry_readonly


REPORT_FORMAT = "company-registry-terminal-run-inspection-v1"
COMPLETE_QUERY_STATES = frozenset({"COMPLETED", "NO_RESULTS"})
RETRYABLE_QUERY_STATES = frozenset({
    "FAILED", "SEARCH_TIMEOUT", "NETWORK_INTERRUPTED", "INTERRUPTED",
})
MANUAL_REVIEW_QUERY_STATES = frozenset({
    "VERIFICATION_ABORTED", "CONSENT_ABORTED", "RUNNING",
})
FAILED_QUERY_STATES = RETRYABLE_QUERY_STATES | MANUAL_REVIEW_QUERY_STATES


def _lease_report(run: dict) -> dict:
    owner = run.get("lease_owner")
    expires_at = run.get("lease_expires_at")
    active = False
    if owner and expires_at:
        try:
            expiration = datetime.fromisoformat(expires_at)
            if expiration.tzinfo is None:
                expiration = expiration.replace(tzinfo=timezone.utc)
            active = expiration.astimezone(timezone.utc) > datetime.now(timezone.utc)
        except ValueError:
            active = None
    return {
        "owner": owner,
        "expires_at": expires_at,
        "heartbeat_at": run.get("heartbeat_at"),
        "active": active,
        "terminal_lease_inconsistency": bool(
            run.get("status") in {"SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED"}
            and (owner or expires_at)
        ),
    }


def _qualification_policy(connection, run_id: str) -> dict:
    rows = connection.execute(
        """SELECT DISTINCT assessment.policy_version
             FROM qualification_assessments assessment
             JOIN discovery_run_decisions decision
               ON decision.decision_id=assessment.decision_id
            WHERE decision.run_id=? ORDER BY assessment.policy_version""",
        (run_id,),
    ).fetchall()
    versions = [row["policy_version"] for row in rows]
    return {
        "versions": versions,
        "selected": versions[0] if len(versions) == 1 else None,
        "source": "qualification_assessments" if versions else "unavailable",
        "ambiguous": len(versions) > 1,
    }


def _query_counters(connection, run_id: str) -> tuple[dict, dict]:
    decisions: dict[int, Counter] = {}
    for row in connection.execute(
        """SELECT link.query_index, decision.classification,
                  decision.requires_review, count(*) AS count
             FROM discovery_run_query_decisions link
             JOIN discovery_run_decisions decision
               ON decision.run_id=link.run_id
              AND decision.decision_id=link.decision_id
            WHERE link.run_id=?
            GROUP BY link.query_index, decision.classification,
                     decision.requires_review""",
        (run_id,),
    ):
        counter = decisions.setdefault(row["query_index"], Counter())
        key = "REVIEW" if row["requires_review"] else row["classification"]
        counter[key] += row["count"]

    results: dict[int, dict] = {}
    for row in connection.execute(
        """SELECT query_index, count(*) AS discovered,
                  sum(detail_inspected) AS inspected,
                  sum(duplicate_observed) AS duplicates,
                  sum(rejected_observed) AS rejected
             FROM discovery_run_query_results
            WHERE run_id=? GROUP BY query_index""",
        (run_id,),
    ):
        results[row["query_index"]] = dict(row)
    outcomes: dict[int, Counter] = {}
    for row in connection.execute(
        """SELECT query_index, outcome, count(*) AS count
             FROM discovery_run_query_results
            WHERE run_id=? AND outcome IS NOT NULL
            GROUP BY query_index, outcome""",
        (run_id,),
    ):
        outcomes.setdefault(row["query_index"], Counter())[row["outcome"]] = row["count"]
    rejection_reasons: dict[int, list[str]] = {}
    for row in connection.execute(
        """SELECT query_index, rejection_reason
             FROM discovery_run_query_results
            WHERE run_id=? AND rejection_reason IS NOT NULL
            GROUP BY query_index, rejection_reason
            ORDER BY query_index, rejection_reason""",
        (run_id,),
    ):
        rejection_reasons.setdefault(row["query_index"], []).append(
            row["rejection_reason"]
        )
    return decisions, {
        "results": results,
        "outcomes": outcomes,
        "rejection_reasons": rejection_reasons,
    }


def _export_report(
    database: Path,
    run_id: str,
    export_directory: Path | None,
    *,
    verify_exports: bool,
) -> dict:
    if export_directory is None:
        return {
            "directory": None,
            "verification_requested": False,
            "artifacts": {},
            "overall_status": "NOT_REQUESTED",
        }
    artifacts = {}
    for name in ("discovery", "employment", "mission"):
        if not verify_exports:
            artifacts[name] = {"status": "NOT_VERIFIED"}
            continue
        try:
            verified = verify_run_export(database, run_id, export_directory, name)
        except FileNotFoundError as error:
            artifacts[name] = {
                "status": "MISSING", "error": str(error),
            }
        except Exception as error:
            artifacts[name] = {
                "status": "INVALID",
                "error_type": type(error).__name__,
                "error": str(error),
            }
        else:
            artifacts[name] = {
                "status": "VERIFIED",
                "manifest": str(verified["manifest"]),
                "csv": str(verified["csv"]),
                "rows": verified["rows"],
                "sha256": verified["sha256"],
            }
    statuses = {item["status"] for item in artifacts.values()}
    overall = (
        "VERIFIED" if statuses == {"VERIFIED"}
        else "NOT_VERIFIED" if statuses == {"NOT_VERIFIED"}
        else "INCOMPLETE_OR_INVALID"
    )
    return {
        "directory": str(export_directory),
        "verification_requested": verify_exports,
        "artifacts": artifacts,
        "overall_status": overall,
    }


def inspect_terminal_run(
    database: str | Path,
    run_id: str,
    *,
    export_directory: str | Path | None = None,
    verify_exports: bool = True,
) -> dict:
    """Return a read-only terminal-run inspection and non-executing plan."""
    database = Path(database).expanduser().resolve()
    exports = (
        Path(export_directory).expanduser().resolve()
        if export_directory is not None else None
    )
    connection = open_registry_readonly(database)
    try:
        run_row = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if run_row is None:
            raise LookupError(f"Unknown discovery run: {run_id}")
        run = dict(run_row)
        if run["status"] not in {"SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED"}:
            raise ValueError(
                f"Run {run_id!r} is not terminal: {run['status']}"
            )
        query_rows = [dict(row) for row in connection.execute(
            "SELECT * FROM discovery_run_queries WHERE run_id=? ORDER BY query_index",
            (run_id,),
        )]
        decisions, result_data = _query_counters(connection, run_id)
        policy = _qualification_policy(connection, run_id)
        global_committed_new = connection.execute(
            """SELECT count(*) FROM discovery_run_decisions
                WHERE run_id=? AND classification='NEW'
                  AND resolution_action='CREATE_COMPANY'
                  AND requires_review=0""",
            (run_id,),
        ).fetchone()[0]
        decision_total = connection.execute(
            "SELECT count(*) FROM discovery_run_decisions WHERE run_id=?",
            (run_id,),
        ).fetchone()[0]
        linked_decision_total = connection.execute(
            "SELECT count(*) FROM discovery_run_query_decisions WHERE run_id=?",
            (run_id,),
        ).fetchone()[0]
    finally:
        connection.close()

    indexes = [row["query_index"] for row in query_rows]
    expected_indexes = list(range(len(query_rows)))
    ledger_issues = []
    if run["run_type"] == "SCRAPE" and not query_rows:
        ledger_issues.append("SCRAPE run has no durable query ledger")
    if indexes != expected_indexes:
        ledger_issues.append(
            "Query indexes are not a contiguous zero-based sequence"
        )
    if any(
        row["query_status"] == "RUNNING"
        or (row["query_status"] == "PENDING" and row["attempt_count"] > 0)
        or (row["query_status"] != "PENDING" and row["attempt_count"] == 0)
        for row in query_rows
    ):
        ledger_issues.append(
            "Terminal run contains an inconsistent query state/attempt count"
        )
    decisions_complete = linked_decision_total == decision_total
    if not decisions_complete:
        ledger_issues.append(
            "Not every run decision has durable per-query attribution"
        )

    queries = []
    for row in query_rows:
        index = row["query_index"]
        state = row["query_status"]
        result_counts = result_data["results"].get(index, {})
        decision_counts = decisions.get(index, Counter())
        per_query_limit = run["max_new_per_query"]
        committed = row["committed_new_count"]
        queries.append({
            "query_index": index,
            "query_specification": row["query_text"],
            "durable_state": state,
            "attempt_count": row["attempt_count"],
            "last_started_at": row["last_started_at"],
            "last_finished_at": row["last_finished_at"],
            "classification": (
                "complete" if state in COMPLETE_QUERY_STATES
                else "unattempted" if state == "PENDING" and row["attempt_count"] == 0
                else "manual_review" if state in MANUAL_REVIEW_QUERY_STATES
                else "failed"
            ),
            "failure_reason": (
                state if state in FAILED_QUERY_STATES else None
            ),
            "failure_detail": (
                None if state not in FAILED_QUERY_STATES
                else "No durable query-level error message is stored in schema v8"
            ),
            "result_rejection_reasons": result_data["rejection_reasons"].get(index, []),
            "counters": {
                "results_discovered": int(result_counts.get("discovered") or 0),
                "detail_pages_inspected": int(result_counts.get("inspected") or 0),
                "duplicate_results": int(result_counts.get("duplicates") or 0),
                "rejected_results": int(result_counts.get("rejected") or 0),
                "outcomes": dict(result_data["outcomes"].get(index, Counter())),
                "decisions": dict(decision_counts) if decisions_complete else None,
                "committed_new": committed,
            },
            "previous_per_query_budget": {
                "limit": per_query_limit,
                "committed_new": committed,
                "remaining": (
                    max(0, per_query_limit - committed)
                    if per_query_limit is not None else None
                ),
                "transferable_to_continuation": False,
            },
        })

    ledger_committed_new = sum(row["committed_new_count"] for row in query_rows)
    query_budget_enabled = run["max_new_per_query"] is not None
    if query_budget_enabled and ledger_committed_new != global_committed_new:
        ledger_issues.append(
            "Query-ledger committed NEW total does not match run decisions"
        )
    global_limit = run["new_company_limit"]
    original_remaining = (
        max(0, global_limit - global_committed_new)
        if global_limit is not None else None
    )
    completed = [q["query_index"] for q in queries if q["classification"] == "complete"]
    failed = [
        q["query_index"] for q in queries
        if q["durable_state"] in FAILED_QUERY_STATES
    ]
    unattempted = [q["query_index"] for q in queries if q["classification"] == "unattempted"]
    manual = [q["query_index"] for q in queries if q["classification"] == "manual_review"]
    retryable = [
        q["query_index"] for q in queries
        if q["durable_state"] in RETRYABLE_QUERY_STATES
    ]
    target_reached = (
        global_limit is not None and global_committed_new >= global_limit
    )

    terminal = run["status"] in {"SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED"}
    plan_available = run["status"] == "PARTIAL" and not ledger_issues
    report = {
        "format": REPORT_FORMAT,
        "inspection_mode": "read_only",
        "database": str(database),
        "run": {
            "run_id": run_id,
            "status": run["status"],
            "terminal": terminal,
            "run_type": run["run_type"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
        },
        "original_configuration": {
            "run_config_hash": run["run_config_hash"],
            "new_company_limit": global_limit,
            "max_new_per_query": run["max_new_per_query"],
            "qualification_policy": policy,
            "query_specifications": [row["query_text"] for row in query_rows],
            "hash_only_unavailable_fields": [
                "discovery_mode", "export_root", "website_enrichment_mode",
                "suggested_extensions", "query_delay_seconds",
                "max_runtime_minutes", "max_consecutive_query_failures",
            ],
        },
        "lease": _lease_report(run),
        "query_ledger": {
            "healthy": not ledger_issues,
            "issues": ledger_issues,
            "decision_attribution_complete": decisions_complete,
            "query_count": len(queries),
            "completed_query_indexes": completed,
            "failed_query_indexes": failed,
            "unattempted_query_indexes": unattempted,
            "manual_review_query_indexes": manual,
            "queries": queries,
        },
        "new_company_budget": {
            "original_run_limit": global_limit,
            "committed_new_from_decisions": global_committed_new,
            "committed_new_from_query_ledger": ledger_committed_new,
            "ledger_matches_decisions": (
                not query_budget_enabled
                or ledger_committed_new == global_committed_new
            ),
            "original_run_remaining_target": original_remaining,
            "target_reached": target_reached,
        },
        "completion_observability": {
            "target_reached": target_reached,
            "failed_query_count": len(failed),
            "failed_query_indexes": failed,
            "completed_with_warnings": bool(
                run["status"] == "PARTIAL" and failed
            ),
        },
        "exports": _export_report(
            database, run_id, exports, verify_exports=verify_exports,
        ),
        "continuation_plan": {
            "available": plan_available,
            "reason_unavailable": (
                None if plan_available
                else "Continuation planning requires a terminal PARTIAL run with a healthy ledger"
            ),
            "execution_performed": False,
            "required_new_run_id": plan_available,
            "proposed_new_run_id": None,
            "new_run_id_input": (
                "REQUIRED_FROM_OPERATOR" if plan_available else None
            ),
            "new_run_id_must_differ": plan_available,
            "resume_original_run": run["status"] == "INTERRUPTED",
            "original_partial_run_resumable": False,
            "retry_candidate_query_indexes": retryable if plan_available else [],
            "unattempted_candidate_query_indexes": unattempted if plan_available else [],
            "already_complete_query_indexes": completed,
            "manual_review_query_indexes": manual,
            "previous_run_remaining_target": original_remaining,
            "continuation_new_company_limit": None,
            "campaign_remaining_capacity": None,
            "campaign_budget_status": "AMBIGUOUS_REQUIRES_OPERATOR_DECISION",
            "qualification_policy": policy["selected"],
            "runtime_configuration": "UNAVAILABLE_HASH_ONLY",
            "per_query_limit_implication": (
                "Previous per-query remaining values are inspection evidence only; "
                "a continuation is a new run and requires an explicit new limit"
            ),
            "deduplication_semantics": (
                "A separately approved authoritative run uses existing schema-v8 "
                "identity resolution; matched companies do not consume NEW budget"
            ),
            "repeat_query_risk": (
                "Repeating attempted queries can revisit results and consume time; "
                "only genuinely new resolved companies consume the new run's NEW budget"
            ),
        },
        "safety": {
            "database_writes": False,
            "leases_acquired": False,
            "exports_generated": False,
            "backups_created": False,
            "subprocesses_started": False,
            "queries_executed": False,
            "historical_status_modified": False,
        },
    }
    return report


def format_terminal_run_inspection(report: dict) -> str:
    """Render a concise operator-facing representation without side effects."""
    run = report["run"]
    ledger = report["query_ledger"]
    budget = report["new_company_budget"]
    plan = report["continuation_plan"]
    lines = [
        f"Run: {run['run_id']}",
        f"Status: {run['status']}",
        f"Configuration hash: {report['original_configuration']['run_config_hash']}",
        f"Qualification policy: {report['original_configuration']['qualification_policy']['selected'] or 'unavailable'}",
        f"Queries: {ledger['query_count']}",
        f"Completed: {ledger['completed_query_indexes']}",
        f"Failed: {ledger['failed_query_indexes']}",
        f"Unattempted: {ledger['unattempted_query_indexes']}",
        f"Manual review: {ledger['manual_review_query_indexes']}",
        f"Committed NEW: {budget['committed_new_from_decisions']}",
        f"Original remaining target: {budget['original_run_remaining_target']}",
        f"Target reached: {report['completion_observability']['target_reached']}",
        f"Completed with warnings: {report['completion_observability']['completed_with_warnings']}",
        f"Lease active: {report['lease']['active']}",
        f"Exports: {report['exports']['overall_status']}",
        f"Continuation plan available: {plan['available']}",
        f"New run ID required: {plan['required_new_run_id']}",
        f"Campaign budget: {plan['campaign_budget_status']}",
        "No execution, retry, lease acquisition, export generation, or database mutation was performed.",
    ]
    return "\n".join(lines)


def inspection_json(report: dict) -> str:
    return canonical_json(report)
