"""Fail-closed, non-secret provider authorization document validation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Mapping

from company_registry.normalization import payload_hash
from utils.search_run_config import SearchRunConfiguration
from utils.official_site_classifier import OFFICIAL_SITE_CLASSIFIER_VERSION


AUTHORIZATION_FORMAT_VERSION = "google-search-authorization-v1"
SUPPORTED_POLICY_REFERENCE = "google-search-provider-policy-v1"
GOOGLE_SEARCH_PROVIDER = "GOOGLE_SEARCH"
COMPANY_DISCOVERY_OPERATION = "COMPANY_DISCOVERY"
DISCOVERY_CLASSIFIER_VERSION = OFFICIAL_SITE_CLASSIFIER_VERSION
LEGACY_DISCOVERY_CLASSIFIER_VERSION = "legacy-search-filter-v0"
GOOGLE_SEARCH_URL_FAMILY = "https://www.google.com/search"
AUTHORIZATION_EVENT_TYPES = frozenset({"START", "RESUME", "RECOVER"})


class ProviderAuthorizationError(RuntimeError):
    """A supplied provider authorization is missing, invalid, or mismatched."""


@dataclass(frozen=True)
class ValidatedProviderAuthorization:
    authorization_id: str
    event_type: str
    run_id: str
    document_hash: str
    scope_hash: str
    approval_reference: str
    policy_reference: str
    issued_at: str
    expires_at: str
    provider: str
    operation: str
    classifier_version: str
    configuration_hash: str


_REQUIRED_FIELDS = frozenset({
    "authorization_id", "format_version", "approval_reference",
    "policy_reference", "provider", "operation", "event_type", "run_id",
    "query_file_sha256", "query_list_sha256", "run_configuration_sha256",
    "classifier_version", "allowed_mode", "windowed", "maximum_queries",
    "maximum_pages_per_query", "maximum_runtime_seconds",
    "new_company_limit", "max_new_per_query", "issued_at", "expires_at",
    "allowed_provider_url_family", "manual_verification_permitted",
})


def _timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ProviderAuthorizationError(f"{field} must be a non-empty timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ProviderAuthorizationError(f"{field} must be ISO-8601") from error
    if parsed.tzinfo is None:
        raise ProviderAuthorizationError(f"{field} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _nonempty(document: Mapping[str, object], field: str) -> str:
    value = document.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ProviderAuthorizationError(f"{field} must be non-empty")
    return value.strip()


def _expected_pages(configuration: SearchRunConfiguration) -> int:
    # Current authoritative discovery inspects at most max(100, limit * 10)
    # results in ten-result pages. IMP-08 owns a stronger runtime lifecycle cap.
    limit = configuration.new_company_limit or 0
    return max(10, limit)


def validate_provider_authorization_document(
    path: str | Path | None,
    *,
    configuration: SearchRunConfiguration,
    run_id: str,
    event_type: str,
    now: datetime | None = None,
    expected_classifier_version: str = DISCOVERY_CLASSIFIER_VERSION,
) -> ValidatedProviderAuthorization:
    """Validate exact Google Search company-discovery authorization scope."""
    if path is None:
        raise ProviderAuthorizationError(
            "authoritative Google Search requires an authorization document"
        )
    if event_type not in AUTHORIZATION_EVENT_TYPES:
        raise ProviderAuthorizationError("unsupported authorization event type")
    if not run_id or not run_id.strip():
        raise ProviderAuthorizationError("an explicit run ID is required")
    try:
        raw = Path(path).read_bytes()
    except (OSError, TypeError) as error:
        raise ProviderAuthorizationError(
            "provider authorization document is not readable"
        ) from error
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProviderAuthorizationError(
            "provider authorization document must be valid UTF-8 JSON"
        ) from error
    if not isinstance(document, dict):
        raise ProviderAuthorizationError("provider authorization must be a JSON object")
    fields = frozenset(document)
    if fields != _REQUIRED_FIELDS:
        missing = sorted(_REQUIRED_FIELDS - fields)
        unknown = sorted(fields - _REQUIRED_FIELDS)
        detail = []
        if missing:
            detail.append("missing: " + ", ".join(missing))
        if unknown:
            detail.append("unknown: " + ", ".join(unknown))
        raise ProviderAuthorizationError(
            "provider authorization fields do not match format (" + "; ".join(detail) + ")"
        )

    if expected_classifier_version not in {
        DISCOVERY_CLASSIFIER_VERSION, LEGACY_DISCOVERY_CLASSIFIER_VERSION,
    }:
        raise ProviderAuthorizationError("unsupported Search classifier version")
    exact = {
        "format_version": AUTHORIZATION_FORMAT_VERSION,
        "policy_reference": SUPPORTED_POLICY_REFERENCE,
        "provider": GOOGLE_SEARCH_PROVIDER,
        "operation": COMPANY_DISCOVERY_OPERATION,
        "event_type": event_type,
        "run_id": run_id,
        "query_file_sha256": configuration.query_plan.query_file_sha256,
        "query_list_sha256": configuration.query_plan.query_list_sha256,
        "run_configuration_sha256": configuration.configuration_sha256,
        "classifier_version": expected_classifier_version,
        "allowed_mode": configuration.discovery_mode.value,
        "windowed": configuration.windowed,
        "maximum_queries": configuration.query_plan.query_count,
        "maximum_pages_per_query": _expected_pages(configuration),
        "new_company_limit": configuration.new_company_limit,
        "max_new_per_query": configuration.max_new_per_query,
        "allowed_provider_url_family": GOOGLE_SEARCH_URL_FAMILY,
        "manual_verification_permitted": configuration.windowed,
    }
    mismatches = sorted(
        field for field, expected in exact.items()
        if document.get(field) != expected
    )
    if mismatches:
        raise ProviderAuthorizationError(
            "provider authorization scope mismatch: " + ", ".join(mismatches)
        )
    authorization_id = _nonempty(document, "authorization_id")
    approval_reference = _nonempty(document, "approval_reference")
    policy_reference = _nonempty(document, "policy_reference")
    runtime_limit = document.get("maximum_runtime_seconds")
    if isinstance(runtime_limit, bool) or not isinstance(runtime_limit, int) or runtime_limit < 1:
        raise ProviderAuthorizationError("maximum_runtime_seconds must be a positive integer")

    issued = _timestamp(document.get("issued_at"), "issued_at")
    expires = _timestamp(document.get("expires_at"), "expires_at")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("authorization validation time must be timezone-aware")
    current = current.astimezone(timezone.utc)
    if expires <= issued:
        raise ProviderAuthorizationError("authorization expiry must follow issue time")
    if current < issued:
        raise ProviderAuthorizationError("provider authorization is not yet valid")
    if current >= expires:
        raise ProviderAuthorizationError("provider authorization has expired")

    scope = {field: document[field] for field in sorted(
        _REQUIRED_FIELDS - {
            "authorization_id", "approval_reference", "issued_at", "expires_at",
        }
    )}
    return ValidatedProviderAuthorization(
        authorization_id=authorization_id,
        event_type=event_type,
        run_id=run_id,
        document_hash=payload_hash(document),
        scope_hash=payload_hash(scope),
        approval_reference=approval_reference,
        policy_reference=policy_reference,
        issued_at=issued.isoformat(),
        expires_at=expires.isoformat(),
        provider=GOOGLE_SEARCH_PROVIDER,
        operation=COMPANY_DISCOVERY_OPERATION,
        classifier_version=expected_classifier_version,
        configuration_hash=configuration.configuration_sha256,
    )
