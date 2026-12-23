"""Schema-v10 contact-enrichment runs and append-only observations."""

from __future__ import annotations

from dataclasses import dataclass
import sqlite3
from typing import Iterable, Mapping
from urllib.parse import urlsplit

from company_registry.normalization import canonical_json, payload_hash
from company_registry.repository import stable_id
from utils.build_leads import email_matches_website, is_valid_email, website_domain
from utils.contact_authorization import (
    GOOGLE_EMAIL_FALLBACK,
    OPERATION_PROVIDERS,
    WEBSITE_CONTACT_ENRICHMENT,
    ValidatedContactAuthorization,
)


DIRECT_WEBSITE_METHOD = "DIRECT_WEBSITE"
GOOGLE_EMAIL_FALLBACK_METHOD = "GOOGLE_EMAIL_FALLBACK"
TERMINAL_ENRICHMENT_STATUSES = frozenset({
    "SUCCESS", "PARTIAL", "FAILED", "INTERRUPTED",
})
OPERATION_METHODS = {
    WEBSITE_CONTACT_ENRICHMENT: DIRECT_WEBSITE_METHOD,
    GOOGLE_EMAIL_FALLBACK: GOOGLE_EMAIL_FALLBACK_METHOD,
}


@dataclass(frozen=True)
class ContactObservation:
    company_id: str
    source_discovery_run_id: str
    method: str
    source_url: str
    contact_value: str
    classification: str
    reason_codes: tuple[str, ...]
    observed_at: str


def contact_input_cohort_digest(
    source_discovery_run_id: str,
    company_ids: Iterable[str],
) -> str:
    """Return the order-independent identity of an explicitly selected cohort."""
    selected = sorted(set(company_ids))
    if not source_discovery_run_id.strip() or any(not value.strip() for value in selected):
        raise ValueError("source run and company IDs must be non-empty")
    return payload_hash({
        "source_discovery_run_id": source_discovery_run_id,
        "company_ids": selected,
    })


def start_contact_enrichment_run(
    connection: sqlite3.Connection,
    *,
    enrichment_run_id: str,
    source_discovery_run_id: str,
    configuration: Mapping[str, object],
    configuration_hash: str,
    input_cohort_digest: str,
    authorization: ValidatedContactAuthorization,
    started_at: str,
) -> None:
    """Create one authorized enrichment run in the caller's transaction."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version < 10:
        raise RuntimeError("contact enrichment requires company-registry schema v10")
    if (
        authorization.enrichment_run_id != enrichment_run_id
        or authorization.source_discovery_run_id != source_discovery_run_id
        or authorization.configuration_hash != configuration_hash
        or authorization.input_cohort_digest != input_cohort_digest
        or authorization.provider != OPERATION_PROVIDERS.get(authorization.operation)
    ):
        raise ValueError("contact authorization does not match enrichment run inputs")
    if authorization.operation not in OPERATION_METHODS:
        raise ValueError("unsupported contact enrichment operation")
    configuration_json = canonical_json(dict(configuration))
    if payload_hash(dict(configuration)) != configuration_hash:
        raise ValueError("contact enrichment configuration hash mismatch")
    if configuration.get("maximum_companies") != authorization.maximum_companies:
        raise ValueError("contact authorization company limit mismatch")
    if len(configuration_json) > 8192:
        raise ValueError("contact enrichment configuration exceeds schema-v10 bounds")
    source = connection.execute(
        "SELECT status FROM discovery_runs WHERE run_id=?",
        (source_discovery_run_id,),
    ).fetchone()
    if source is None or source["status"] not in {"SUCCESS", "PARTIAL"}:
        raise ValueError("source discovery run must be terminal SUCCESS or PARTIAL")
    connection.execute(
        """INSERT INTO contact_enrichment_runs
           (enrichment_run_id, source_discovery_run_id, provider, operation,
            status, configuration_json, configuration_hash, input_cohort_digest,
            authorization_id, authorization_document_hash,
            authorization_scope_hash, approval_reference, policy_reference,
            authorization_issued_at, authorization_expires_at, started_at,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, 'RUNNING', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            enrichment_run_id, source_discovery_run_id, authorization.provider,
            authorization.operation, configuration_json, configuration_hash,
            input_cohort_digest, authorization.authorization_id,
            authorization.document_hash, authorization.scope_hash,
            authorization.approval_reference, authorization.policy_reference,
            authorization.issued_at, authorization.expires_at, started_at,
            started_at, started_at,
        ),
    )


def complete_contact_enrichment_run(
    connection: sqlite3.Connection,
    enrichment_run_id: str,
    *,
    status: str,
    finished_at: str,
) -> None:
    """Terminalize an active enrichment run without changing discovery state."""
    if status not in TERMINAL_ENRICHMENT_STATUSES:
        raise ValueError("invalid terminal contact enrichment status")
    cursor = connection.execute(
        """UPDATE contact_enrichment_runs
              SET status=?, finished_at=?, updated_at=?
            WHERE enrichment_run_id=? AND status='RUNNING'""",
        (status, finished_at, finished_at, enrichment_run_id),
    )
    if cursor.rowcount != 1:
        raise RuntimeError("contact enrichment run is missing or already terminal")


def _source_domain(source_url: str) -> str:
    if not source_url.strip() or len(source_url) > 2048:
        raise ValueError("contact source URL must be non-empty and bounded")
    parsed = urlsplit(source_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("contact source URL must be absolute HTTP(S)")
    domain = website_domain(source_url)
    if not domain:
        raise ValueError("contact source URL has no valid domain")
    return domain


def record_contact_observation(
    connection: sqlite3.Connection,
    *,
    enrichment_run_id: str,
    observation: ContactObservation,
) -> str:
    """Append immutable evidence, returning the stable ID on exact retries."""
    if observation.method not in OPERATION_METHODS.values():
        raise ValueError("unsupported contact observation method")
    if observation.classification not in {"ACCEPT", "REVIEW", "REJECT"}:
        raise ValueError("invalid contact classification")
    normalized = observation.contact_value.strip().casefold()
    if not (3 <= len(normalized) <= 320):
        raise ValueError("contact value must be non-empty and bounded")
    if observation.classification != "REJECT" and not is_valid_email(normalized):
        raise ValueError("accepted or review contact value must be a valid email")
    reasons = tuple(sorted(set(reason.strip() for reason in observation.reason_codes)))
    if not reasons or any(not reason for reason in reasons):
        raise ValueError("contact observation requires reason codes")
    reasons_json = canonical_json(reasons)
    if len(reasons_json) > 2048:
        raise ValueError("contact reason codes exceed schema-v10 bounds")
    source_domain = _source_domain(observation.source_url)
    identity_evidence = {
        "company_id": observation.company_id,
        "source_discovery_run_id": observation.source_discovery_run_id,
        "method": observation.method,
        "source_url": observation.source_url,
        "source_domain": source_domain,
        "normalized_contact_value": normalized,
        "classification": observation.classification,
        "reason_codes": reasons,
    }
    evidence = {
        **identity_evidence,
        "observed_at": observation.observed_at,
    }
    evidence_hash = payload_hash(evidence)
    observation_id = stable_id(
        "contact-observation",
        f"{enrichment_run_id}|{canonical_json(identity_evidence)}",
    )
    existing = connection.execute(
        "SELECT evidence_hash FROM contact_observations WHERE observation_id=?",
        (observation_id,),
    ).fetchone()
    if existing is not None:
        # The first observation time remains authoritative. A retry of the same
        # evidence is idempotent even when its caller supplies a later clock.
        return observation_id
    connection.execute(
        """INSERT INTO contact_observations
           (observation_id, enrichment_run_id, source_discovery_run_id,
            company_id, method, source_url, source_domain,
            normalized_contact_value, classification, reason_codes_json,
            evidence_hash, observed_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            observation_id, enrichment_run_id,
            observation.source_discovery_run_id, observation.company_id,
            observation.method, observation.source_url, source_domain,
            normalized, observation.classification, reasons_json,
            evidence_hash, observation.observed_at, observation.observed_at,
        ),
    )
    return observation_id


class RegistryContactEvidenceAdapter:
    """Translate enrichment outcomes into v10 evidence with explicit identity."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        enrichment_run_id: str,
        source_discovery_run_id: str,
        company_id_for_record,
        observed_at,
    ) -> None:
        self.connection = connection
        self.enrichment_run_id = enrichment_run_id
        self.source_discovery_run_id = source_discovery_run_id
        self.company_id_for_record = company_id_for_record
        self.observed_at = observed_at

    def _record(
        self,
        record: Mapping[str, object],
        *,
        method: str,
        source_url: str,
        contacts: Iterable[str],
        classification_for_contact,
        reason_for_contact,
    ) -> tuple[str, ...]:
        company_id = self.company_id_for_record(record)
        if not isinstance(company_id, str) or not company_id.strip():
            raise ValueError("contact adapter requires an explicit company ID")
        created = []
        for contact in contacts:
            created.append(record_contact_observation(
                self.connection,
                enrichment_run_id=self.enrichment_run_id,
                observation=ContactObservation(
                    company_id=company_id,
                    source_discovery_run_id=self.source_discovery_run_id,
                    method=method,
                    source_url=source_url,
                    contact_value=contact,
                    classification=classification_for_contact(contact),
                    reason_codes=tuple(reason_for_contact(contact)),
                    observed_at=self.observed_at(),
                ),
            ))
        return tuple(created)

    def record_direct_result(
        self,
        record: Mapping[str, object],
        *,
        source_url: str,
        contacts: Iterable[str],
    ) -> tuple[str, ...]:
        domain = website_domain(record.get("website"))
        return self._record(
            record, method=DIRECT_WEBSITE_METHOD, source_url=source_url,
            contacts=contacts,
            classification_for_contact=lambda contact: (
                "ACCEPT" if email_matches_website(
                    contact.rsplit("@", 1)[-1].casefold(), domain,
                )
                else "REVIEW"
            ),
            reason_for_contact=lambda contact: (
                ("email-domain-matches-website",)
                if email_matches_website(
                    contact.rsplit("@", 1)[-1].casefold(), domain,
                )
                else ("email-domain-differs-from-website",)
            ),
        )

    def record_google_fallback_result(
        self,
        record: Mapping[str, object],
        *,
        source_url: str,
        contact: str,
    ) -> tuple[str, ...]:
        domain = website_domain(record.get("website")) or str(record.get("normalized_domain") or "")
        matches = email_matches_website(
            contact.rsplit("@", 1)[-1].casefold(), domain.casefold(),
        )
        return self._record(
            record, method=GOOGLE_EMAIL_FALLBACK_METHOD, source_url=source_url,
            contacts=(contact,),
            classification_for_contact=lambda _contact: "ACCEPT" if matches else "REVIEW",
            reason_for_contact=lambda _contact: (
                ("email-domain-matches-website",)
                if matches else ("fallback-multi-signal-review",)
            ),
        )
