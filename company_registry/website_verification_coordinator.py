"""Schema-v11 website verification between Search classification and resolution."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Mapping
from urllib.request import Request, urlopen

from company_registry.normalization import payload_hash
from company_registry.search_authoritative import AuthoritativeSearchSession, search_observation
from company_registry.storage import open_registry, open_registry_readonly
from company_registry.website_verification_evidence import (
    complete_website_verification_run,
    record_website_verification_observation,
    start_website_verification_run,
    website_verification_input_cohort_digest,
)
from utils.website_verification import (
    IDENTITY_HANDOFF_POLICY_VERSION,
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    CandidateIdentity,
    CandidateIdentityAuthority,
    CandidateIdentitySource,
    WebsiteVerificationDecision,
    classify_website_verification,
    extract_website_evidence,
)
from utils.website_verification_authorization import (
    validate_website_verification_authorization_document,
)
from utils.search_run_config import WEBSITE_VERIFICATION_POLICY_REQUIRED


WebsiteFetcher = Callable[[str], Mapping[str, object]]
_RESULT_OUTCOMES = {
    "new": "NEW", "known": "KNOWN", "same_run": "DUPLICATE",
    "updated": "UPDATED", "branch": "BRANCH", "ambiguous": "REVIEW",
    "quarantined": "REVIEW", "limit": "GLOBAL_LIMIT",
    "query_limit": "QUERY_LIMIT",
}


def fetch_website_bounded(url: str) -> Mapping[str, object]:
    """Retrieve one bounded page; transport failures remain REVIEW evidence."""
    try:
        request = Request(url, headers={"User-Agent": "GMapsScraper-WebsiteVerifier/1"})
        with urlopen(request, timeout=15) as response:
            body = response.read(1_000_001)
            if len(body) > 1_000_000:
                return {"html": "", "http_status": response.status,
                        "transport_error": "response size limit exceeded"}
            return {"html": body.decode("utf-8", errors="replace"),
                    "http_status": response.status, "transport_error": ""}
    except Exception as error:
        return {"html": "", "http_status": None,
                "transport_error": type(error).__name__}


def _set_result_outcome(session, candidate, outcome: str, reasons=()) -> None:
    outcome = _RESULT_OUTCOMES.get(outcome, outcome)
    connection = open_registry(session.database)
    try:
        with connection:
            row = connection.execute(
                "SELECT status, lease_owner FROM discovery_runs WHERE run_id=?",
                (session.run_id,),
            ).fetchone()
            if row is None or row["status"] != "RUNNING" or row["lease_owner"] != session.lease_owner:
                raise RuntimeError("website verification lost Search writer ownership")
            cursor = connection.execute(
                """UPDATE discovery_run_query_results
                      SET detail_inspected=1, rejected_observed=max(rejected_observed, ?),
                          outcome=?, rejection_reason=?, last_observed_at=?
                    WHERE run_id=? AND query_index=? AND result_key=?""",
                (int(outcome == "REJECTED"), outcome,
                 ";".join(reasons) or None, session._now().isoformat(),
                 session.run_id, candidate["query_index"], candidate["result_key"]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("website verification candidate result is missing")
    finally:
        connection.close()


def website_verification_operator_identities_digest(
    values: Mapping[str, str] | None,
) -> str:
    return payload_hash(normalize_website_verification_operator_identities(values))


def normalize_website_verification_operator_identities(
    values: Mapping[str, str] | None,
    *,
    eligible_result_keys: tuple[str, ...] | None = None,
) -> dict[str, str]:
    """Validate and normalize exact result-key to operator-name assertions."""
    if values is None:
        normalized: dict[str, str] = {}
    elif not isinstance(values, Mapping):
        raise ValueError("operator identities must be a JSON object mapping result keys to names")
    else:
        normalized = {}
        for result_key, value in values.items():
            if not isinstance(result_key, str) or not result_key.strip():
                raise ValueError("operator identity result keys must be non-empty strings")
            if not isinstance(value, str):
                raise ValueError("operator identity names must be strings")
            name = " ".join(value.split())
            if not name or len(name) > 300:
                raise ValueError(
                    "operator identity names must contain 1 to 300 normalized characters"
                )
            # Reuse the V3 source/authority and bounded-value contract.
            CandidateIdentity(
                value=name,
                source=CandidateIdentitySource.OPERATOR_PROVIDED,
                provenance=f"operator-provided/{result_key}",
                authority=CandidateIdentityAuthority.AUTHORITATIVE,
            )
            normalized[result_key] = name
        normalized = dict(sorted(normalized.items()))
    if eligible_result_keys is not None:
        unknown = set(normalized).difference(eligible_result_keys)
        if unknown:
            raise ValueError(
                "operator identities contain result keys outside the eligible cohort"
            )
    return normalized


def _eligible_candidates(
    database: Path,
    run_id: str,
    operator_identities: Mapping[str, str] | None = None,
) -> tuple[dict, ...]:
    connection = open_registry(database)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 11:
            raise RuntimeError("website verification coordination requires schema v11")
        rows = connection.execute(
            """SELECT c.query_index, c.result_key, c.classifier_version,
                       c.evidence_hash, c.evidence_json, q.query_text
                 FROM discovery_result_classifications AS c
                 JOIN discovery_run_queries AS q
                   ON q.run_id=c.run_id AND q.query_index=c.query_index
                WHERE c.run_id=? AND c.decision IN ('ACCEPT', 'REVIEW')
                ORDER BY c.query_index, c.result_key""",
            (run_id,),
        ).fetchall()
        result = []
        remaining_operator_identities = normalize_website_verification_operator_identities(
            operator_identities,
        )
        for row in rows:
            evidence = json.loads(row["evidence_json"])
            title = str(evidence.get("title") or "")
            candidate_identities = ()
            if title:
                candidate_identities = (CandidateIdentity(
                    value=title,
                    source=CandidateIdentitySource.SEARCH_RESULT_TITLE,
                    provenance=(
                        "discovery_result_classifications/"
                        f"{row['classifier_version']}/{row['evidence_hash']}/title"
                    ),
                    authority=CandidateIdentityAuthority.EVIDENCE_ONLY,
                ),)
            operator_value = remaining_operator_identities.pop(
                str(row["result_key"]), None,
            )
            if operator_value is not None:
                candidate_identities += (CandidateIdentity(
                    value=operator_value,
                    source=CandidateIdentitySource.OPERATOR_PROVIDED,
                    provenance=f"operator-provided/{row['result_key']}",
                    authority=CandidateIdentityAuthority.AUTHORITATIVE,
                ),)
            result.append({
                "query_index": int(row["query_index"]),
                "result_key": str(row["result_key"]),
                "query_text": str(row["query_text"]),
                "candidate_identities": candidate_identities,
                "source_url": str(evidence.get("resolved_url") or ""),
            })
        if remaining_operator_identities:
            raise ValueError(
                "operator identities contain result keys outside the eligible cohort"
            )
        return tuple(result)
    finally:
        connection.close()


def eligible_website_verification_candidate_count(
    database: str | Path, source_discovery_run_id: str,
) -> int:
    """Count the durable post-discovery cohort without fetching any website."""
    return len(_eligible_candidates(Path(database), source_discovery_run_id))


def inspect_website_verification_cohort(
    database: str | Path,
    source_discovery_run_id: str,
    *,
    verification_run_id: str,
    maximum_candidates: int,
    target_country: str = "Tunisia",
    target_city: str = "",
    operator_identities: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Read the exact frozen staged cohort and authorization scope."""
    if not verification_run_id.strip():
        raise ValueError("website verification run ID must be non-empty")
    if (
        isinstance(maximum_candidates, bool)
        or not isinstance(maximum_candidates, int)
        or maximum_candidates < 1
    ):
        raise ValueError("website verification maximum candidates must be >= 1")
    database = Path(database)
    connection = open_registry_readonly(database)
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 11:
            raise RuntimeError("website verification inspection requires schema v11")
        run = connection.execute(
            "SELECT status, lease_owner, lease_expires_at FROM discovery_runs WHERE run_id=?",
            (source_discovery_run_id,),
        ).fetchone()
        if run is None:
            raise RuntimeError("website verification source discovery run is missing")
        if run["status"] != "INTERRUPTED":
            raise RuntimeError(
                "website verification cohort inspection requires an INTERRUPTED staged run"
            )
        if run["lease_owner"] is not None or run["lease_expires_at"] is not None:
            raise RuntimeError("website verification staged run retains writer ownership")
        metadata = connection.execute(
            "SELECT configuration_json FROM discovery_run_metadata WHERE run_id=?",
            (source_discovery_run_id,),
        ).fetchone()
        if metadata is None:
            raise RuntimeError("website verification staged run has no Search metadata")
        configuration = json.loads(metadata["configuration_json"])
        if configuration.get("website_verification_policy") != WEBSITE_VERIFICATION_POLICY_REQUIRED:
            raise RuntimeError("source run does not require website verification")
        invalid_query = connection.execute(
            """SELECT query_index, query_status FROM discovery_run_queries
                WHERE run_id=? AND query_status NOT IN ('COMPLETED','NO_RESULTS')
                ORDER BY query_index LIMIT 1""",
            (source_discovery_run_id,),
        ).fetchone()
        if invalid_query is not None:
            raise RuntimeError(
                "website verification cohort is not frozen after complete discovery"
            )
    finally:
        connection.close()

    candidates = _eligible_candidates(
        database, source_discovery_run_id, operator_identities,
    )
    if len(candidates) > maximum_candidates:
        raise RuntimeError("eligible website verification cohort exceeds bounded limit")
    cohort = tuple(
        (item["query_index"], item["result_key"]) for item in candidates
    )
    verification_configuration = {
        "target_country": str(target_country).strip(),
        "target_city": str(target_city).strip(),
        "maximum_candidates": maximum_candidates,
        "identity_policy": IDENTITY_HANDOFF_POLICY_VERSION,
        "operator_identities_sha256": website_verification_operator_identities_digest(
            operator_identities
        ),
    }
    return {
        "verification_run_id": verification_run_id,
        "source_discovery_run_id": source_discovery_run_id,
        "configuration": verification_configuration,
        "configuration_sha256": payload_hash(verification_configuration),
        "input_cohort_sha256": website_verification_input_cohort_digest(
            source_discovery_run_id, cohort,
        ),
        "maximum_candidates": maximum_candidates,
        "evidence_version": WEBSITE_EVIDENCE_VERSION,
        "classifier_version": WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
        "candidate_count": len(candidates),
        "candidates": tuple({
            **item,
            "candidate_identities": tuple(
                asdict(identity) for identity in item["candidate_identities"]
            ),
        } for item in candidates),
    }


def verify_search_candidates(
    session: AuthoritativeSearchSession,
    *,
    verification_run_id: str,
    authorization_document: str | Path,
    maximum_candidates: int,
    fetcher: WebsiteFetcher,
    target_country: str = "Tunisia",
    target_city: str = "",
    operator_identities: Mapping[str, str] | None = None,
) -> dict[str, int]:
    """Verify the exact cohort and resolve only identity/geography ACCEPTs."""
    candidates = _eligible_candidates(
        session.database, session.run_id, operator_identities,
    )
    if not candidates:
        return {"accepted": 0, "review": 0, "rejected": 0}
    if maximum_candidates < 1 or len(candidates) > maximum_candidates:
        raise RuntimeError("eligible website verification cohort exceeds bounded limit")
    cohort = tuple((item["query_index"], item["result_key"]) for item in candidates)
    configuration = {
        "target_country": str(target_country).strip(),
        "target_city": str(target_city).strip(),
        "maximum_candidates": maximum_candidates,
        "identity_policy": IDENTITY_HANDOFF_POLICY_VERSION,
        "operator_identities_sha256": website_verification_operator_identities_digest(
            operator_identities
        ),
    }
    configuration_hash = payload_hash(configuration)
    cohort_digest = website_verification_input_cohort_digest(session.run_id, cohort)
    authorization = validate_website_verification_authorization_document(
        authorization_document,
        verification_run_id=verification_run_id,
        source_discovery_run_id=session.run_id,
        configuration_hash=configuration_hash,
        input_cohort_digest=cohort_digest,
        maximum_candidates=maximum_candidates,
        now=session._now(),
    )
    timestamp = session._now().isoformat()
    connection = open_registry(session.database)
    try:
        with connection:
            start_website_verification_run(
                connection, verification_run_id=verification_run_id,
                source_discovery_run_id=session.run_id, candidates=cohort,
                configuration=configuration, configuration_hash=configuration_hash,
                input_cohort_digest=cohort_digest, authorization=authorization,
                started_at=timestamp,
            )
    finally:
        connection.close()

    counts = {"accepted": 0, "review": 0, "rejected": 0}
    try:
        for candidate in candidates:
            session.assert_heartbeat_healthy()
            try:
                retrieved = dict(fetcher(candidate["source_url"]))
            except Exception as error:
                retrieved = {"html": "", "http_status": None,
                             "transport_error": type(error).__name__}
            evidence = extract_website_evidence(
                str(retrieved.get("html") or ""), source_url=candidate["source_url"],
                http_status=retrieved.get("http_status", 200),
                transport_error=str(retrieved.get("transport_error") or ""),
                candidate_identities=candidate["candidate_identities"],
            )
            classification = classify_website_verification(
                evidence,
                target_country=configuration["target_country"],
                target_city=configuration["target_city"],
            )
            observed_at = session._now().isoformat()
            connection = open_registry(session.database)
            try:
                with connection:
                    record_website_verification_observation(
                        connection, verification_run_id=verification_run_id,
                        source_discovery_run_id=session.run_id,
                        query_index=candidate["query_index"],
                        result_key=candidate["result_key"], evidence=evidence,
                        classification=classification, observed_at=observed_at,
                    )
            finally:
                connection.close()

            if classification.decision is WebsiteVerificationDecision.ACCEPT:
                observation_payload = {
                    "company_name": classification.matched_identity,
                    "source_url": candidate["source_url"],
                    "address": classification.matched_geography,
                    "verification_run_id": verification_run_id,
                    "verification_evidence_hash": classification.evidence_hash,
                }
                if (
                    session.run_configuration
                    and session.run_configuration.get("discovery_method")
                    == "MANUAL_SAVED_HTML"
                ):
                    observation_payload.update({
                        "source": "manual_google_search_html",
                        "manual_input_sha256": session.run_configuration.get(
                            "input_html_sha256", ""
                        ),
                        "manual_import_provider": session.run_configuration.get(
                            "provider", ""
                        ),
                    })
                observation = search_observation(
                    observation_payload,
                    query=candidate["query_text"], observed_at=observed_at,
                )
                outcome = session.resolve(observation, query_index=candidate["query_index"])
                _set_result_outcome(session, candidate, outcome.outcome)
                counts["accepted"] += 1
            else:
                outcome = (
                    "REVIEW" if classification.decision is WebsiteVerificationDecision.REVIEW
                    else "REJECTED"
                )
                _set_result_outcome(
                    session, candidate, outcome, classification.reason_codes,
                )
                counts["review" if outcome == "REVIEW" else "rejected"] += 1
        connection = open_registry(session.database)
        try:
            with connection:
                complete_website_verification_run(
                    connection, verification_run_id, status="SUCCESS",
                    finished_at=session._now().isoformat(),
                )
        finally:
            connection.close()
        return counts
    except BaseException:
        connection = open_registry(session.database)
        try:
            with connection:
                complete_website_verification_run(
                    connection, verification_run_id, status="FAILED",
                    finished_at=session._now().isoformat(),
                )
        finally:
            connection.close()
        raise
