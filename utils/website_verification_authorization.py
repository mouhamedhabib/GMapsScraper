"""Fail-closed authorization for independently scoped website verification."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Mapping

from company_registry.normalization import payload_hash
from utils.website_verification import (
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
)


AUTHORIZATION_FORMAT_VERSION = "website-verification-authorization-v1"
SUPPORTED_POLICY_REFERENCE = "website-verification-provider-policy-v2"
OFFICIAL_WEBSITE_PROVIDER = "OFFICIAL_WEBSITE"
WEBSITE_VERIFICATION_OPERATION = "WEBSITE_VERIFICATION"


class WebsiteVerificationAuthorizationError(RuntimeError):
    """A website-verification authorization is invalid or mismatched."""


@dataclass(frozen=True)
class ValidatedWebsiteVerificationAuthorization:
    authorization_id: str
    verification_run_id: str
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
    maximum_candidates: int
    evidence_version: str
    classifier_version: str


_REQUIRED_FIELDS = frozenset({
    "authorization_id", "format_version", "approval_reference",
    "policy_reference", "provider", "operation", "event_type",
    "verification_run_id", "source_discovery_run_id", "configuration_sha256",
    "input_cohort_sha256", "maximum_candidates", "evidence_version",
    "classifier_version", "issued_at", "expires_at",
})


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise WebsiteVerificationAuthorizationError(
            f"{field} must be a non-empty timestamp"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise WebsiteVerificationAuthorizationError(
            f"{field} must be ISO-8601"
        ) from error
    if parsed.tzinfo is None:
        raise WebsiteVerificationAuthorizationError(
            f"{field} must be timezone-aware"
        )
    return parsed.astimezone(timezone.utc)


def _nonempty(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise WebsiteVerificationAuthorizationError(f"{field} must be non-empty")
    return value.strip()


def validate_website_verification_authorization_document(
    path: str | Path | None,
    *,
    verification_run_id: str,
    source_discovery_run_id: str,
    configuration_hash: str,
    input_cohort_digest: str,
    maximum_candidates: int,
    now: datetime | None = None,
) -> ValidatedWebsiteVerificationAuthorization:
    """Validate one exact START authorization without opening a registry."""
    if path is None:
        raise WebsiteVerificationAuthorizationError(
            "website verification requires authorization"
        )
    if maximum_candidates < 1:
        raise WebsiteVerificationAuthorizationError(
            "maximum_candidates must be one or greater"
        )
    if len(configuration_hash) != 64 or len(input_cohort_digest) != 64:
        raise WebsiteVerificationAuthorizationError(
            "configuration and cohort digests must be SHA-256"
        )
    try:
        raw = Path(path).read_bytes()
        document = json.loads(raw.decode("utf-8"))
    except (OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization is not readable valid UTF-8 JSON"
        ) from error
    if not isinstance(document, dict):
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization must be a JSON object"
        )
    fields = frozenset(document)
    if fields != _REQUIRED_FIELDS:
        missing = sorted(_REQUIRED_FIELDS - fields)
        unknown = sorted(fields - _REQUIRED_FIELDS)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unknown: " + ", ".join(unknown))
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization fields do not match format ("
            + "; ".join(details) + ")"
        )
    expected = {
        "format_version": AUTHORIZATION_FORMAT_VERSION,
        "policy_reference": SUPPORTED_POLICY_REFERENCE,
        "provider": OFFICIAL_WEBSITE_PROVIDER,
        "operation": WEBSITE_VERIFICATION_OPERATION,
        "event_type": "START",
        "verification_run_id": verification_run_id,
        "source_discovery_run_id": source_discovery_run_id,
        "configuration_sha256": configuration_hash,
        "input_cohort_sha256": input_cohort_digest,
        "maximum_candidates": maximum_candidates,
        "evidence_version": WEBSITE_EVIDENCE_VERSION,
        "classifier_version": WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    }
    mismatches = sorted(
        field for field, expected_value in expected.items()
        if document.get(field) != expected_value
    )
    if mismatches:
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization scope mismatch: "
            + ", ".join(mismatches)
        )
    issued = _timestamp(document.get("issued_at"), "issued_at")
    expires = _timestamp(document.get("expires_at"), "expires_at")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("authorization validation time must be timezone-aware")
    current = current.astimezone(timezone.utc)
    if expires <= issued:
        raise WebsiteVerificationAuthorizationError(
            "authorization expiry must follow issue time"
        )
    if current < issued:
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization is not yet valid"
        )
    if current >= expires:
        raise WebsiteVerificationAuthorizationError(
            "website verification authorization has expired"
        )
    scope = {
        field: document[field]
        for field in sorted(_REQUIRED_FIELDS - {
            "authorization_id", "approval_reference", "issued_at", "expires_at",
        })
    }
    return ValidatedWebsiteVerificationAuthorization(
        authorization_id=_nonempty(document, "authorization_id"),
        verification_run_id=verification_run_id,
        source_discovery_run_id=source_discovery_run_id,
        document_hash=payload_hash(document),
        scope_hash=payload_hash(scope),
        approval_reference=_nonempty(document, "approval_reference"),
        policy_reference=SUPPORTED_POLICY_REFERENCE,
        issued_at=issued.isoformat(),
        expires_at=expires.isoformat(),
        provider=OFFICIAL_WEBSITE_PROVIDER,
        operation=WEBSITE_VERIFICATION_OPERATION,
        configuration_hash=configuration_hash,
        input_cohort_digest=input_cohort_digest,
        maximum_candidates=maximum_candidates,
        evidence_version=WEBSITE_EVIDENCE_VERSION,
        classifier_version=WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
    )
