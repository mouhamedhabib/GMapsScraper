"""Fail-closed authorization for independently scoped contact enrichment."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Mapping

from company_registry.normalization import payload_hash


AUTHORIZATION_FORMAT_VERSION = "contact-enrichment-authorization-v1"
SUPPORTED_POLICY_REFERENCE = "contact-enrichment-provider-policy-v1"
WEBSITE_CONTACT_ENRICHMENT = "WEBSITE_CONTACT_ENRICHMENT"
GOOGLE_EMAIL_FALLBACK = "GOOGLE_EMAIL_FALLBACK"
DIRECT_WEBSITE_PROVIDER = "OFFICIAL_WEBSITE"
GOOGLE_SEARCH_PROVIDER = "GOOGLE_SEARCH"

OPERATION_PROVIDERS = {
    WEBSITE_CONTACT_ENRICHMENT: DIRECT_WEBSITE_PROVIDER,
    GOOGLE_EMAIL_FALLBACK: GOOGLE_SEARCH_PROVIDER,
}


class ContactAuthorizationError(RuntimeError):
    """A contact-enrichment authorization is invalid or mismatched."""


@dataclass(frozen=True)
class ValidatedContactAuthorization:
    authorization_id: str
    enrichment_run_id: str
    source_discovery_run_id: str
    document_hash: str
    scope_hash: str
    approval_reference: str
    policy_reference: str
    issued_at: str
    expires_at: str
    provider: str
    operation: str
    configuration_hash: str
    input_cohort_digest: str
    maximum_companies: int


_REQUIRED_FIELDS = frozenset({
    "authorization_id", "format_version", "approval_reference",
    "policy_reference", "provider", "operation", "event_type",
    "enrichment_run_id", "source_discovery_run_id", "configuration_sha256",
    "input_cohort_sha256", "maximum_companies", "issued_at", "expires_at",
})


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ContactAuthorizationError(f"{field} must be a non-empty timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ContactAuthorizationError(f"{field} must be ISO-8601") from error
    if parsed.tzinfo is None:
        raise ContactAuthorizationError(f"{field} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _nonempty(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ContactAuthorizationError(f"{field} must be non-empty")
    return value.strip()


def validate_contact_authorization_document(
    path: str | Path | None,
    *,
    enrichment_run_id: str,
    source_discovery_run_id: str,
    operation: str,
    configuration_hash: str,
    input_cohort_digest: str,
    maximum_companies: int,
    now: datetime | None = None,
) -> ValidatedContactAuthorization:
    """Validate one exact START authorization without performing any I/O work."""
    if path is None:
        raise ContactAuthorizationError("contact enrichment requires authorization")
    if operation not in OPERATION_PROVIDERS:
        raise ContactAuthorizationError("unsupported contact enrichment operation")
    if maximum_companies < 0:
        raise ContactAuthorizationError("maximum_companies must be zero or greater")
    if len(configuration_hash) != 64 or len(input_cohort_digest) != 64:
        raise ContactAuthorizationError("configuration and cohort digests must be SHA-256")
    try:
        raw = Path(path).read_bytes()
        document = json.loads(raw.decode("utf-8"))
    except (OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ContactAuthorizationError(
            "contact authorization document is not readable valid UTF-8 JSON"
        ) from error
    if not isinstance(document, dict):
        raise ContactAuthorizationError("contact authorization must be a JSON object")
    fields = frozenset(document)
    if fields != _REQUIRED_FIELDS:
        missing = sorted(_REQUIRED_FIELDS - fields)
        unknown = sorted(fields - _REQUIRED_FIELDS)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unknown: " + ", ".join(unknown))
        raise ContactAuthorizationError(
            "contact authorization fields do not match format ("
            + "; ".join(details) + ")"
        )
    expected = {
        "format_version": AUTHORIZATION_FORMAT_VERSION,
        "policy_reference": SUPPORTED_POLICY_REFERENCE,
        "provider": OPERATION_PROVIDERS[operation],
        "operation": operation,
        "event_type": "START",
        "enrichment_run_id": enrichment_run_id,
        "source_discovery_run_id": source_discovery_run_id,
        "configuration_sha256": configuration_hash,
        "input_cohort_sha256": input_cohort_digest,
        "maximum_companies": maximum_companies,
    }
    mismatches = sorted(
        field for field, expected_value in expected.items()
        if document.get(field) != expected_value
    )
    if mismatches:
        raise ContactAuthorizationError(
            "contact authorization scope mismatch: " + ", ".join(mismatches)
        )
    issued = _timestamp(document.get("issued_at"), "issued_at")
    expires = _timestamp(document.get("expires_at"), "expires_at")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("authorization validation time must be timezone-aware")
    current = current.astimezone(timezone.utc)
    if expires <= issued:
        raise ContactAuthorizationError("authorization expiry must follow issue time")
    if current < issued:
        raise ContactAuthorizationError("contact authorization is not yet valid")
    if current >= expires:
        raise ContactAuthorizationError("contact authorization has expired")
    scope = {
        field: document[field]
        for field in sorted(_REQUIRED_FIELDS - {
            "authorization_id", "approval_reference", "issued_at", "expires_at",
        })
    }
    return ValidatedContactAuthorization(
        authorization_id=_nonempty(document, "authorization_id"),
        enrichment_run_id=enrichment_run_id,
        source_discovery_run_id=source_discovery_run_id,
        document_hash=payload_hash(document),
        scope_hash=payload_hash(scope),
        approval_reference=_nonempty(document, "approval_reference"),
        policy_reference=SUPPORTED_POLICY_REFERENCE,
        issued_at=issued.isoformat(),
        expires_at=expires.isoformat(),
        provider=OPERATION_PROVIDERS[operation],
        operation=operation,
        configuration_hash=configuration_hash,
        input_cohort_digest=input_cohort_digest,
        maximum_companies=maximum_companies,
    )
