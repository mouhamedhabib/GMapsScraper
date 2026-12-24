"""Schema-v11 website-verification runs and append-only observations."""

from __future__ import annotations

import sqlite3
from typing import Iterable, Mapping

from company_registry.normalization import canonical_json, payload_hash
from company_registry.repository import stable_id
from utils.website_verification import (
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    WebsiteEvidence,
    WebsiteVerificationClassification,
)
from utils.website_verification_authorization import (
    OFFICIAL_WEBSITE_PROVIDER,
    WEBSITE_VERIFICATION_OPERATION,
    ValidatedWebsiteVerificationAuthorization,
)


TERMINAL_VERIFICATION_STATUSES = frozenset({
    "SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED",
})


def _normalized_candidates(
    source_discovery_run_id: str,
    candidates: Iterable[tuple[int, str]],
    *,
    allow_empty: bool = False,
) -> tuple[tuple[int, str], ...]:
    if not source_discovery_run_id.strip():
        raise ValueError("source discovery run ID must be non-empty")
    normalized = tuple(sorted(set(candidates)))
    if not normalized and not allow_empty:
        raise ValueError("website verification cohort must not be empty")
    if any(
        not isinstance(index, int) or index < 0
        or not isinstance(result_key, str) or len(result_key) != 64
        for index, result_key in normalized
    ):
        raise ValueError("website verification candidates are invalid")
    return normalized


def website_verification_input_cohort_digest(
    source_discovery_run_id: str,
    candidates: Iterable[tuple[int, str]],
) -> str:
    """Return the order-independent identity of explicitly selected results."""
    normalized = _normalized_candidates(
        source_discovery_run_id, candidates, allow_empty=True,
    )
    return payload_hash({
        "source_discovery_run_id": source_discovery_run_id,
        "candidates": [
            {"query_index": index, "result_key": result_key}
            for index, result_key in normalized
        ],
    })


def start_website_verification_run(
    connection: sqlite3.Connection,
    *,
    verification_run_id: str,
    source_discovery_run_id: str,
    candidates: Iterable[tuple[int, str]],
    configuration: Mapping[str, object],
    configuration_hash: str,
    input_cohort_digest: str,
    authorization: ValidatedWebsiteVerificationAuthorization,
    started_at: str,
) -> None:
    """Create exact authorized run metadata and cohort in the caller transaction."""
    if connection.execute("PRAGMA user_version").fetchone()[0] < 11:
        raise RuntimeError("website verification requires company-registry schema v11")
    selected = _normalized_candidates(source_discovery_run_id, candidates)
    if len(selected) > authorization.maximum_candidates:
        raise ValueError("website verification cohort exceeds authorized limit")
    actual_cohort_digest = website_verification_input_cohort_digest(
        source_discovery_run_id, selected,
    )
    configuration_json = canonical_json(dict(configuration))
    if len(configuration_json) > 8192:
        raise ValueError("website verification configuration exceeds schema-v11 bounds")
    if payload_hash(dict(configuration)) != configuration_hash:
        raise ValueError("website verification configuration hash mismatch")
    if actual_cohort_digest != input_cohort_digest:
        raise ValueError("website verification input cohort digest mismatch")
    expected = (
        authorization.verification_run_id == verification_run_id
        and authorization.source_discovery_run_id == source_discovery_run_id
        and authorization.configuration_hash == configuration_hash
        and authorization.input_cohort_digest == input_cohort_digest
        and authorization.evidence_version == WEBSITE_EVIDENCE_VERSION
        and authorization.classifier_version
        == WEBSITE_VERIFICATION_CLASSIFIER_VERSION
        and authorization.provider == OFFICIAL_WEBSITE_PROVIDER
        and authorization.operation == WEBSITE_VERIFICATION_OPERATION
    )
    if not expected:
        raise ValueError("website verification authorization does not match run inputs")
    source = connection.execute(
        "SELECT 1 FROM discovery_runs WHERE run_id=?", (source_discovery_run_id,),
    ).fetchone()
    if source is None:
        raise ValueError("source discovery run does not exist")
    connection.execute(
        """INSERT INTO website_verification_runs
           (verification_run_id, source_discovery_run_id, provider, operation,
            status, configuration_json, configuration_hash, input_cohort_digest,
            maximum_candidates, evidence_version, classifier_version,
            authorization_id, authorization_document_hash,
            authorization_scope_hash, approval_reference, policy_reference,
            authorization_issued_at, authorization_expires_at, started_at,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, 'RUNNING', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?)""",
        (
            verification_run_id, source_discovery_run_id, authorization.provider,
            authorization.operation, configuration_json, configuration_hash,
            input_cohort_digest, authorization.maximum_candidates,
            authorization.evidence_version, authorization.classifier_version,
            authorization.authorization_id, authorization.document_hash,
            authorization.scope_hash, authorization.approval_reference,
            authorization.policy_reference, authorization.issued_at,
            authorization.expires_at, started_at, started_at, started_at,
        ),
    )
    connection.executemany(
        """INSERT INTO website_verification_candidates
           (verification_run_id, source_discovery_run_id, query_index,
            result_key, created_at) VALUES (?, ?, ?, ?, ?)""",
        (
            (verification_run_id, source_discovery_run_id, index, result_key,
             started_at)
            for index, result_key in selected
        ),
    )


def complete_website_verification_run(
    connection: sqlite3.Connection,
    verification_run_id: str,
    *,
    status: str,
    finished_at: str,
) -> None:
    """Terminalize one active verification run without changing discovery state."""
    if status not in TERMINAL_VERIFICATION_STATUSES:
        raise ValueError("invalid terminal website verification status")
    cursor = connection.execute(
        """UPDATE website_verification_runs
              SET status=?, finished_at=?, updated_at=?
            WHERE verification_run_id=? AND status='RUNNING'""",
        (status, finished_at, finished_at, verification_run_id),
    )
    if cursor.rowcount != 1:
        raise RuntimeError("website verification run is missing or already terminal")


def record_website_verification_observation(
    connection: sqlite3.Connection,
    *,
    verification_run_id: str,
    source_discovery_run_id: str,
    query_index: int,
    result_key: str,
    evidence: WebsiteEvidence,
    classification: WebsiteVerificationClassification,
    observed_at: str,
) -> str:
    """Append integrity-checked evidence, returning its stable ID on exact replay."""
    evidence_payload = evidence.as_dict()
    claimed_evidence_hash = evidence_payload.pop("evidence_hash")
    if payload_hash(evidence_payload) != claimed_evidence_hash:
        raise ValueError("website verification evidence hash mismatch")
    if classification.evidence_hash != claimed_evidence_hash:
        raise ValueError("website verification classification evidence mismatch")
    if evidence.evidence_version != WEBSITE_EVIDENCE_VERSION:
        raise ValueError("unsupported website evidence version")
    if classification.classifier_version != WEBSITE_VERIFICATION_CLASSIFIER_VERSION:
        raise ValueError("unsupported website verification classifier version")
    if not evidence.normalized_domain or len(evidence.normalized_domain) > 253:
        raise ValueError("website evidence requires a bounded normalized domain")
    if not evidence.source_url or len(evidence.source_url) > 1200:
        raise ValueError("website evidence requires a bounded source URL")
    reasons = tuple(classification.reason_codes)
    if not reasons or len(set(reasons)) != len(reasons) or any(not reason for reason in reasons):
        raise ValueError("website verification requires unique reason codes")
    reasons_json = canonical_json(reasons)
    evidence_json = canonical_json(evidence_payload)
    if len(reasons_json) > 2048 or len(evidence_json) > 262144:
        raise ValueError("website verification evidence exceeds schema-v11 bounds")
    observation_payload = {
        "verification_run_id": verification_run_id,
        "source_discovery_run_id": source_discovery_run_id,
        "query_index": query_index,
        "result_key": result_key,
        "source_url": evidence.source_url,
        "normalized_domain": evidence.normalized_domain,
        "evidence_version": evidence.evidence_version,
        "classifier_version": classification.classifier_version,
        "decision": classification.decision.value,
        "reason_codes": reasons,
        "evidence_hash": claimed_evidence_hash,
    }
    observation_hash = payload_hash(observation_payload)
    observation_id = stable_id(
        "website-verification-observation",
        f"{verification_run_id}|{query_index}|{result_key}",
    )
    existing = connection.execute(
        """SELECT observation_hash FROM website_verification_observations
           WHERE observation_id=?""",
        (observation_id,),
    ).fetchone()
    if existing is not None:
        if existing["observation_hash"] != observation_hash:
            raise ValueError("conflicting website verification evidence for candidate")
        return observation_id
    connection.execute(
        """INSERT INTO website_verification_observations
           (observation_id, verification_run_id, source_discovery_run_id,
            query_index, result_key, source_url, normalized_domain,
            evidence_version, classifier_version, decision, reason_codes_json,
            evidence_json, evidence_hash, observation_hash, observed_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            observation_id, verification_run_id, source_discovery_run_id,
            query_index, result_key, evidence.source_url,
            evidence.normalized_domain, evidence.evidence_version,
            classification.classifier_version, classification.decision.value,
            reasons_json, evidence_json, claimed_evidence_hash, observation_hash,
            observed_at, observed_at,
        ),
    )
    return observation_id
