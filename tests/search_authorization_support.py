"""Offline fixtures for exact Search provider authorization documents."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from utils.provider_authorization import (
    AUTHORIZATION_FORMAT_VERSION,
    COMPANY_DISCOVERY_OPERATION,
    DISCOVERY_CLASSIFIER_VERSION,
    GOOGLE_SEARCH_PROVIDER,
    GOOGLE_SEARCH_URL_FAMILY,
    SUPPORTED_POLICY_REFERENCE,
)
from utils.search_run_config import build_search_run_configuration


def write_search_authorization(
    root: Path,
    *,
    query_file: Path,
    run_id: str,
    event_type: str = "START",
    discovery_mode: str = "authoritative-canary",
    limit: int = 20,
    max_new_per_query: int | None = None,
    max_pages_per_query: int | None = None,
    max_runtime_seconds: int = 300,
    delay: float = 3,
    timeout: float = 15,
    windowed: bool = False,
    incremental: bool = False,
    rebuild: bool = False,
    website_verification_policy: str | None = None,
) -> Path:
    configuration = build_search_run_configuration(
        query_file,
        discovery_mode=discovery_mode,
        new_company_limit=limit,
        max_new_per_query=max_new_per_query,
        maximum_pages_per_query=max_pages_per_query,
        maximum_runtime_seconds=max_runtime_seconds,
        query_delay_seconds=delay,
        result_timeout_seconds=timeout,
        windowed=windowed,
        incremental=incremental,
        rebuild=rebuild,
        website_verification_policy=website_verification_policy,
    )
    now = datetime.now(timezone.utc)
    document = {
        "authorization_id": f"offline-{event_type.lower()}-{run_id}",
        "format_version": AUTHORIZATION_FORMAT_VERSION,
        "approval_reference": "offline-test-approval",
        "policy_reference": SUPPORTED_POLICY_REFERENCE,
        "provider": GOOGLE_SEARCH_PROVIDER,
        "operation": COMPANY_DISCOVERY_OPERATION,
        "event_type": event_type,
        "run_id": run_id,
        "query_file_sha256": configuration.query_plan.query_file_sha256,
        "query_list_sha256": configuration.query_plan.query_list_sha256,
        "run_configuration_sha256": configuration.configuration_sha256,
        "classifier_version": DISCOVERY_CLASSIFIER_VERSION,
        "allowed_mode": configuration.discovery_mode.value,
        "windowed": windowed,
        "maximum_queries": configuration.query_plan.query_count,
        "maximum_pages_per_query": configuration.maximum_pages_per_query,
        "maximum_runtime_seconds": configuration.maximum_runtime_seconds,
        "new_company_limit": limit,
        "max_new_per_query": max_new_per_query,
        "issued_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "allowed_provider_url_family": GOOGLE_SEARCH_URL_FAMILY,
        "manual_verification_permitted": windowed,
    }
    path = root / f"authorization-{event_type.lower()}-{run_id}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path
