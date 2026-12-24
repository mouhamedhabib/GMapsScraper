"""Schema-v9 Search run metadata and append-only authorization evidence."""

from __future__ import annotations

import sqlite3
from uuid import uuid4

from company_registry.normalization import canonical_json
from utils.provider_authorization import ValidatedProviderAuthorization


MANUAL_SEARCH_IMPORT_PROVIDER = "LOCAL_SAVED_GOOGLE_SEARCH_HTML"


def record_search_start_evidence(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    configuration: dict[str, object],
    configuration_hash: str,
    authorization: ValidatedProviderAuthorization,
    recorded_at: str,
) -> None:
    """Insert immutable metadata and one START event in the caller transaction."""
    if authorization.event_type != "START" or authorization.run_id != run_id:
        raise ValueError("START authorization does not match the discovery run")
    if authorization.configuration_hash != configuration_hash:
        raise ValueError("START authorization configuration hash mismatch")
    connection.execute(
        """INSERT INTO discovery_run_metadata
           (run_id, source_system, provider, operation, configuration_json,
            configuration_hash, classifier_version, created_at)
           VALUES (?, 'GOOGLE_SEARCH', ?, ?, ?, ?, ?, ?)""",
        (
            run_id, authorization.provider, authorization.operation,
            canonical_json(configuration), configuration_hash,
            authorization.classifier_version, recorded_at,
        ),
    )
    append_search_authorization_event(
        connection, run_id=run_id, authorization=authorization,
        recorded_at=recorded_at,
    )


def record_manual_search_import_start_evidence(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    configuration: dict[str, object],
    configuration_hash: str,
    classifier_version: str,
    recorded_at: str,
) -> None:
    """Record a local-file import without inventing provider authorization."""
    if configuration.get("discovery_method") != "MANUAL_SAVED_HTML":
        raise ValueError("manual Search import configuration is not local-file scoped")
    if configuration.get("input_html_sha256") is None:
        raise ValueError("manual Search import configuration requires an input digest")
    connection.execute(
        """INSERT INTO discovery_run_metadata
           (run_id, source_system, provider, operation, configuration_json,
            configuration_hash, classifier_version, created_at)
           VALUES (?, 'GOOGLE_SEARCH', ?, 'COMPANY_DISCOVERY', ?, ?, ?, ?)""",
        (
            run_id, MANUAL_SEARCH_IMPORT_PROVIDER, canonical_json(configuration),
            configuration_hash, classifier_version, recorded_at,
        ),
    )


def append_search_authorization_event(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    authorization: ValidatedProviderAuthorization,
    recorded_at: str,
) -> str:
    """Validate persisted identity and append one authorization audit event."""
    if authorization.run_id != run_id:
        raise ValueError("authorization does not match the discovery run")
    metadata = connection.execute(
        "SELECT * FROM discovery_run_metadata WHERE run_id=?", (run_id,),
    ).fetchone()
    if metadata is None:
        raise RuntimeError(f"Search run {run_id!r} has no schema-v9 metadata")
    if (
        metadata["source_system"] != "GOOGLE_SEARCH"
        or metadata["provider"] != authorization.provider
        or metadata["operation"] != authorization.operation
        or metadata["classifier_version"] != authorization.classifier_version
        or metadata["configuration_hash"] != authorization.configuration_hash
    ):
        raise RuntimeError("authorization does not match persisted Search metadata")
    event_id = str(uuid4())
    connection.execute(
        """INSERT INTO discovery_run_authorizations
           (authorization_event_id, run_id, event_type, authorization_id,
            document_hash, scope_hash, approval_reference, policy_reference,
            issued_at, expires_at, recorded_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            event_id, run_id, authorization.event_type,
            authorization.authorization_id, authorization.document_hash,
            authorization.scope_hash, authorization.approval_reference,
            authorization.policy_reference, authorization.issued_at,
            authorization.expires_at, recorded_at,
        ),
    )
    return event_id
