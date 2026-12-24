"""Deterministic manifest-last publication for authoritative company Search."""

from __future__ import annotations

from csv import DictWriter
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from company_registry.normalization import canonical_json
from company_registry.schema import SCHEMA_VERSION
from company_registry.service import get_run_budget_snapshot
from company_registry.storage import open_registry_readonly
from utils.search_query_outcomes import derive_search_run_outcome
from utils.search_run_config import WEBSITE_VERIFICATION_POLICY_REQUIRED


SEARCH_DATASET_FORMAT = "search-discovery-v1"
SEARCH_DATASET_DIRECTORY = "search-discovery-v1"
ACCEPTED_FIELDS = (
    "decision_id", "company_id", "query_index", "source_system",
    "source_record_key", "company_name", "website", "source_query",
    "observed_at", "resolution_reason", "resolver_version",
)
REVIEW_FIELDS = (
    "classification_id", "query_index", "result_key", "classifier_version",
    "decision", "result_outcome", "routing_reason", "reason_codes_json",
    "evidence_json", "evidence_hash", "classified_at",
)
REQUIRED_FILES = (
    "accepted_companies.csv", "review_candidates.csv", "run_summary.json",
)
FailureInjector = Callable[[str], None]


class SearchPublicationError(RuntimeError):
    """Search publication cannot be proven against SQLite."""


class SearchPublicationConflictError(SearchPublicationError):
    """An already committed Search dataset differs from SQLite."""


def derive_persisted_search_outcome(database: str | Path, run_id: str):
    """Derive Search outcome from the durable ledger without coordinator state."""
    connection = open_registry_readonly(database)
    try:
        statuses = tuple(row[0] for row in connection.execute(
            "SELECT query_status FROM discovery_run_queries "
            "WHERE run_id=? ORDER BY query_index", (run_id,),
        ))
        results = int(connection.execute(
            "SELECT count(*) FROM discovery_run_query_results WHERE run_id=?",
            (run_id,),
        ).fetchone()[0])
        decisions = int(connection.execute(
            "SELECT count(*) FROM discovery_run_decisions WHERE run_id=?",
            (run_id,),
        ).fetchone()[0])
    finally:
        connection.close()
    return derive_search_run_outcome(
        statuses,
        persisted_result_count=results,
        persisted_decision_count=decisions,
        durable_target_reached=get_run_budget_snapshot(database, run_id).exhausted,
    )


def _safe_run_token(run_id: str) -> str:
    token = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in run_id
    )
    return token or "run"


def search_dataset_directory(export_root: str | Path, run_id: str) -> Path:
    return Path(export_root) / SEARCH_DATASET_DIRECTORY / _safe_run_token(run_id)


def _hash_bytes(value: bytes) -> str:
    return sha256(value).hexdigest()


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _csv_bytes(fields: tuple[str, ...], rows: list[dict]) -> bytes:
    from io import StringIO

    buffer = StringIO(newline="")
    writer = DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _snapshot(database: Path, run_id: str, intended_status: str) -> dict:
    if intended_status not in {"SUCCESS", "PARTIAL"}:
        raise SearchPublicationError(
            "Search publication requires SUCCESS or PARTIAL intent"
        )
    connection = open_registry_readonly(database)
    try:
        schema_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if schema_version < 9:
            raise SearchPublicationError("Search publication requires schema v9")
        run = connection.execute(
            "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        metadata = connection.execute(
            "SELECT * FROM discovery_run_metadata WHERE run_id=?", (run_id,),
        ).fetchone()
        if run is None:
            raise SearchPublicationError(f"Unknown discovery run: {run_id}")
        if metadata is None or metadata["source_system"] != "GOOGLE_SEARCH":
            raise SearchPublicationError("Run lacks authoritative Search metadata")
        if run["status"] not in {"FINALIZING", intended_status}:
            raise SearchPublicationError(
                f"Run status {run['status']!r} cannot publish {intended_status}"
            )
        if metadata["configuration_hash"] != run["run_config_hash"]:
            raise SearchPublicationError("Search metadata configuration mismatch")
        try:
            persisted_configuration = json.loads(metadata["configuration_json"])
        except (TypeError, json.JSONDecodeError) as error:
            raise SearchPublicationError(
                "Search metadata configuration is not valid JSON"
            ) from error
        verification_required = (
            persisted_configuration.get("website_verification_policy")
            == WEBSITE_VERIFICATION_POLICY_REQUIRED
        )
        if verification_required and schema_version < 11:
            raise SearchPublicationError(
                "website-verification execution policy requires schema v11"
            )

        query_rows = connection.execute(
            """SELECT query_index, query_text, query_status, attempt_count,
                      committed_new_count, last_started_at, last_finished_at
                 FROM discovery_run_queries WHERE run_id=? ORDER BY query_index""",
            (run_id,),
        ).fetchall()
        if not query_rows:
            raise SearchPublicationError("Search publication requires a query ledger")
        result_rows = connection.execute(
            """SELECT query_index, result_key, detail_inspected,
                      duplicate_observed, rejected_observed, outcome,
                      rejection_reason, first_discovered_at, last_observed_at
                 FROM discovery_run_query_results WHERE run_id=?
                 ORDER BY query_index, result_key""",
            (run_id,),
        ).fetchall()
        decision_links = connection.execute(
            """SELECT query_index, decision_id
                 FROM discovery_run_query_decisions WHERE run_id=?
                 ORDER BY query_index, decision_id""",
            (run_id,),
        ).fetchall()
        decision_count = int(connection.execute(
            "SELECT count(*) FROM discovery_run_decisions WHERE run_id=?",
            (run_id,),
        ).fetchone()[0])
        accepted_records = connection.execute(
            """SELECT decision.decision_id, decision.company_id,
                      link.query_index, observation.source_system,
                      observation.source_record_key,
                      observation.raw_payload_json, decision.observed_at,
                      decision.resolution_reason, decision.resolver_version
                 FROM discovery_run_decisions decision
                 JOIN discovery_run_query_decisions link
                   ON link.run_id=decision.run_id
                  AND link.decision_id=decision.decision_id
                 JOIN discovery_observations observation
                   ON observation.observation_id=decision.observation_id
                WHERE decision.run_id=? AND decision.classification='NEW'
                  AND decision.resolution_action='CREATE_COMPANY'
                  AND decision.requires_review=0
                  AND observation.source_system='GOOGLE_SEARCH'
                ORDER BY decision.decision_id""",
            (run_id,),
        ).fetchall()
        all_accepted_count = int(connection.execute(
            """SELECT count(*) FROM discovery_run_decisions
                WHERE run_id=? AND classification='NEW'
                  AND resolution_action='CREATE_COMPANY' AND requires_review=0""",
            (run_id,),
        ).fetchone()[0])
        if len(accepted_records) != all_accepted_count:
            raise SearchPublicationError(
                "Accepted Search decisions are not fully linked to the query ledger"
            )
        classifications = connection.execute(
            """SELECT * FROM discovery_result_classifications
                WHERE run_id=? ORDER BY query_index, result_key""",
            (run_id,),
        ).fetchall()
        if (
            metadata["classifier_version"] == "official-site-v1"
            and len(classifications)
            != sum(int(row["detail_inspected"]) for row in result_rows)
        ):
            raise SearchPublicationError(
                "Official-site classification coverage is incomplete"
            )
        reviews = [dict(row) for row in connection.execute(
            """SELECT classification.*, result.outcome AS result_outcome,
                      result.rejection_reason AS routing_reason
                 FROM discovery_result_classifications classification
                 JOIN discovery_run_query_results result
                   ON result.run_id=classification.run_id
                  AND result.query_index=classification.query_index
                  AND result.result_key=classification.result_key
                WHERE classification.run_id=? AND result.outcome='REVIEW'
                ORDER BY classification.query_index, classification.result_key""",
            (run_id,),
        )]
        authorizations = [dict(row) for row in connection.execute(
            """SELECT authorization_event_id, event_type, authorization_id,
                      approval_reference, policy_reference, recorded_at
                 FROM discovery_run_authorizations WHERE run_id=?
                 ORDER BY recorded_at, authorization_event_id""",
            (run_id,),
        )]
        source_systems = [row[0] for row in connection.execute(
            """SELECT DISTINCT observation.source_system
                 FROM discovery_run_decisions decision
                 JOIN discovery_observations observation
                   ON observation.observation_id=decision.observation_id
                WHERE decision.run_id=? ORDER BY observation.source_system""",
            (run_id,),
        )]
        classification_counts = {
            decision: int(connection.execute(
                """SELECT count(*) FROM discovery_result_classifications
                    WHERE run_id=? AND decision=?""",
                (run_id, decision),
            ).fetchone()[0])
            for decision in ("ACCEPT", "REVIEW", "REJECT")
        }
        verification_runs = []
        if schema_version >= 11:
            verification_runs = [dict(row) for row in connection.execute(
                """SELECT verification_run_id, status, configuration_hash,
                          input_cohort_digest, maximum_candidates,
                          evidence_version, classifier_version, authorization_id
                     FROM website_verification_runs
                    WHERE source_discovery_run_id=? ORDER BY verification_run_id""",
                (run_id,),
            )]
            eligible_verification_count = int(connection.execute(
                """SELECT count(*) FROM discovery_result_classifications
                    WHERE run_id=? AND decision IN ('ACCEPT', 'REVIEW')""",
                (run_id,),
            ).fetchone()[0])
            if verification_required and (
                (eligible_verification_count and (
                    len(verification_runs) != 1
                    or verification_runs[0]["status"] != "SUCCESS"
                ))
                or (not eligible_verification_count and verification_runs)
            ):
                raise SearchPublicationError(
                    "Search execution policy requires one successful website verification run"
                )
    finally:
        connection.close()

    budget = get_run_budget_snapshot(database, run_id)
    query_statuses = tuple(str(row["query_status"]) for row in query_rows)
    derived = derive_search_run_outcome(
        query_statuses,
        persisted_result_count=len(result_rows),
        persisted_decision_count=decision_count,
        durable_target_reached=budget.exhausted,
    )
    if derived.status.value != intended_status:
        raise SearchPublicationError(
            "Requested terminal status conflicts with durable Search evidence: "
            f"{intended_status} != {derived.status.value}"
        )

    accepted = []
    for record in accepted_records:
        raw = json.loads(record["raw_payload_json"])
        accepted.append({
            "decision_id": record["decision_id"],
            "company_id": record["company_id"],
            "query_index": record["query_index"],
            "source_system": record["source_system"],
            "source_record_key": record["source_record_key"],
            "company_name": raw.get("company_name") or raw.get("title") or "",
            "website": raw.get("source_url") or raw.get("website") or "",
            "source_query": raw.get("source_query") or "",
            "observed_at": record["observed_at"],
            "resolution_reason": record["resolution_reason"],
            "resolver_version": record["resolver_version"],
        })
    review_rows = [
        {field: (row[field] if row[field] is not None else "") for field in REVIEW_FIELDS}
        for row in reviews
    ]
    ledger_payload = {
        "queries": [dict(row) for row in query_rows],
        "results": [dict(row) for row in result_rows],
        "decision_links": [dict(row) for row in decision_links],
    }
    ledger_digest = _hash_bytes(canonical_json(ledger_payload).encode("utf-8"))
    query_summaries = []
    for row in query_rows:
        index = row["query_index"]
        outcomes: dict[str, int] = {}
        for result in result_rows:
            if result["query_index"] == index:
                outcome = result["outcome"] or "UNRESOLVED"
                outcomes[outcome] = outcomes.get(outcome, 0) + 1
        query_summaries.append({
            **dict(row),
            "result_count": sum(result["query_index"] == index for result in result_rows),
            "decision_count": sum(link["query_index"] == index for link in decision_links),
            "outcome_counts": outcomes,
        })
    summary = {
        "format": "search-discovery-run-summary-v1",
        "run_id": run_id,
        "run_status": intended_status,
        "termination_reason": derived.termination_reason.value,
        "source_system": metadata["source_system"],
        "provider": metadata["provider"],
        "operation": metadata["operation"],
        "classifier_version": metadata["classifier_version"],
        "configuration_hash": metadata["configuration_hash"],
        "configuration": json.loads(metadata["configuration_json"]),
        "registry_schema_version": schema_version,
        "new_company_budget": {
            "limit": budget.configured_limit,
            "committed_new": budget.committed_new,
            "remaining_capacity": budget.remaining_capacity,
        },
        "max_new_per_query": run["max_new_per_query"],
        "accepted_company_count": len(accepted),
        "review_candidate_count": len(review_rows),
        "classification_counts": classification_counts,
        "website_verification_runs": verification_runs,
        "authorization_events": authorizations,
        "source_provenance": source_systems or [metadata["source_system"]],
        "query_ledger_sha256": ledger_digest,
        "queries": query_summaries,
    }
    return {
        "accepted": accepted,
        "reviews": review_rows,
        "summary": summary,
        "ledger_digest": ledger_digest,
        "schema_version": schema_version,
        "metadata": dict(metadata),
    }


def _expected_files(snapshot: dict) -> dict[str, bytes]:
    return {
        "accepted_companies.csv": _csv_bytes(ACCEPTED_FIELDS, snapshot["accepted"]),
        "review_candidates.csv": _csv_bytes(REVIEW_FIELDS, snapshot["reviews"]),
        "run_summary.json": (
            canonical_json(snapshot["summary"]) + "\n"
        ).encode("utf-8"),
    }


def _manifest(run_id: str, intended_status: str, snapshot: dict, files: dict[str, bytes]) -> dict:
    return {
        "format": SEARCH_DATASET_FORMAT,
        "format_version": 1,
        "run_id": run_id,
        "run_status": intended_status,
        "registry_schema_version": snapshot["schema_version"],
        "source_system": snapshot["metadata"]["source_system"],
        "provider": snapshot["metadata"]["provider"],
        "operation": snapshot["metadata"]["operation"],
        "classifier_version": snapshot["metadata"]["classifier_version"],
        "configuration_hash": snapshot["metadata"]["configuration_hash"],
        "authorization_event_ids": [
            row["authorization_event_id"]
            for row in snapshot["summary"]["authorization_events"]
        ],
        "source_provenance": snapshot["summary"]["source_provenance"],
        "query_ledger_sha256": snapshot["ledger_digest"],
        "files": {
            name: {
                "sha256": _hash_bytes(content),
                "row_count": (
                    len(snapshot["accepted"])
                    if name == "accepted_companies.csv"
                    else len(snapshot["reviews"])
                    if name == "review_candidates.csv"
                    else 1
                ),
            }
            for name, content in files.items()
        },
        "decision_ids": [row["decision_id"] for row in snapshot["accepted"]],
        "company_ids": [row["company_id"] for row in snapshot["accepted"]],
        "review_classification_ids": [
            row["classification_id"] for row in snapshot["reviews"]
        ],
    }


def verify_search_dataset(
    database: str | Path,
    run_id: str,
    dataset_directory: str | Path,
) -> dict:
    """Verify one committed Search dataset byte-for-byte against SQLite."""
    directory = Path(dataset_directory)
    manifest_path = directory / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SearchPublicationError("Search dataset manifest is unreadable") from error
    intended_status = manifest.get("run_status")
    snapshot = _snapshot(Path(database), run_id, intended_status)
    files = _expected_files(snapshot)
    expected_manifest = _manifest(run_id, intended_status, snapshot, files)
    if manifest != expected_manifest:
        raise SearchPublicationError("Search dataset manifest differs from SQLite")
    for name, content in files.items():
        try:
            actual = (directory / name).read_bytes()
        except OSError as error:
            raise SearchPublicationError(f"Search dataset file is missing: {name}") from error
        if actual != content:
            raise SearchPublicationError(f"Search dataset file differs from SQLite: {name}")
    return {
        "format": SEARCH_DATASET_FORMAT,
        "directory": directory,
        "manifest": manifest_path,
        "status": intended_status,
        "rows": len(snapshot["accepted"]),
        "review_rows": len(snapshot["reviews"]),
        "csv": directory / "accepted_companies.csv",
        "review_csv": directory / "review_candidates.csv",
        "summary": directory / "run_summary.json",
        "decision_ids": expected_manifest["decision_ids"],
        "company_ids": expected_manifest["company_ids"],
        "query_ledger_sha256": snapshot["ledger_digest"],
    }


def publish_search_dataset(
    database: str | Path,
    run_id: str,
    dataset_directory: str | Path,
    *,
    intended_status: str,
    failure_injector: FailureInjector | None = None,
) -> dict:
    """Publish required files and atomically commit one Search manifest last."""
    directory = Path(dataset_directory)
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        try:
            return verify_search_dataset(database, run_id, directory)
        except Exception as error:
            raise SearchPublicationConflictError(
                "Committed Search dataset conflicts with SQLite"
            ) from error
    directory.mkdir(parents=True, exist_ok=True)
    snapshot = _snapshot(Path(database), run_id, intended_status)
    files = _expected_files(snapshot)
    manifest = _manifest(run_id, intended_status, snapshot, files)
    staged: list[Path] = []
    try:
        for name in REQUIRED_FILES:
            with NamedTemporaryFile(
                "wb", dir=directory, prefix=f".{name}.", suffix=".tmp", delete=False,
            ) as handle:
                handle.write(files[name])
                handle.flush()
                os.fsync(handle.fileno())
                temporary = Path(handle.name)
            staged.append(temporary)
            if failure_injector:
                failure_injector(f"before_{name}_publish")
            os.replace(temporary, directory / name)
            staged.remove(temporary)
            _fsync_directory(directory)
            if failure_injector:
                failure_injector(f"after_{name}_publish")
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=directory,
            prefix=".manifest.", suffix=".tmp", delete=False,
        ) as handle:
            handle.write(canonical_json(manifest) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            temporary_manifest = Path(handle.name)
        staged.append(temporary_manifest)
        if failure_injector:
            failure_injector("before_manifest_publish")
        os.replace(temporary_manifest, manifest_path)
        staged.remove(temporary_manifest)
        _fsync_directory(directory)
        if failure_injector:
            failure_injector("after_manifest_publish")
        return verify_search_dataset(database, run_id, directory)
    finally:
        for temporary in staged:
            temporary.unlink(missing_ok=True)


def publish_search_run(
    database: str | Path,
    run_id: str,
    export_root: str | Path,
    *,
    intended_status: str,
    failure_injector: FailureInjector | None = None,
) -> dict:
    return publish_search_dataset(
        database,
        run_id,
        search_dataset_directory(export_root, run_id),
        intended_status=intended_status,
        failure_injector=failure_injector,
    )


def verify_search_run_publication(
    database: str | Path,
    run_id: str,
    export_root: str | Path,
) -> dict:
    return verify_search_dataset(
        database, run_id, search_dataset_directory(export_root, run_id),
    )
