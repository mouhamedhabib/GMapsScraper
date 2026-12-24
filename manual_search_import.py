"""Offline authoritative import of a manually saved Google Search HTML page."""

from __future__ import annotations

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Mapping

from bs4 import BeautifulSoup

from company_registry.normalization import canonical_json, normalize_domain, payload_hash
from company_registry.query_observability import stable_result_key
from company_registry.search_authoritative import AuthoritativeSearchSession
from company_registry.search_run_metadata import MANUAL_SEARCH_IMPORT_PROVIDER
from company_registry.storage import open_registry_readonly
from company_registry.website_verification_coordinator import (
    fetch_website_bounded,
    normalize_website_verification_operator_identities,
    verify_search_candidates,
    website_verification_operator_identities_digest,
)
from company_registry.website_verification_evidence import (
    website_verification_input_cohort_digest,
)
from utils.google_search_discovery import (
    extract_organic_results,
    search_result_identity,
)
from utils.official_site_classifier import (
    OFFICIAL_SITE_CLASSIFIER_VERSION,
    OfficialSiteDecision,
    classify_official_site,
)
from utils.search_run_config import WEBSITE_VERIFICATION_POLICY_REQUIRED
from utils.website_verification import IDENTITY_HANDOFF_POLICY_VERSION


MANUAL_IMPORT_FORMAT = "manual-google-search-html-import-v1"
MAX_INPUT_HTML_BYTES = 10_000_000


class ManualSearchImportError(RuntimeError):
    """A local manual-import input or execution contract is invalid."""


class _SoupElement:
    def __init__(self, node):
        self.node = node

    @property
    def text(self) -> str:
        return self.node.get_text(" ", strip=True)

    def find_elements(self, by: str, selector: str):
        if by == "css selector":
            return [_SoupElement(node) for node in self.node.select(selector)]
        if by == "xpath" and selector == "ancestor::a[1]":
            anchor = self.node.find_parent("a")
            return [] if anchor is None else [_SoupElement(anchor)]
        return []

    def get_attribute(self, name: str):
        if name == "outerHTML":
            return str(self.node)
        return self.node.get(name, "")

    def get_dom_attribute(self, name: str):
        return self.node.get(name, "")


class _SoupDriver:
    _official_site_classification_enabled = True

    def __init__(self, html: str):
        self.soup = BeautifulSoup(html, "html.parser")

    def find_elements(self, by: str, selector: str):
        if by != "css selector":
            return []
        return [_SoupElement(node) for node in self.soup.select(selector)]


def _deny_google_redirect_request(*_args, **_kwargs):
    raise PermissionError("manual import does not authorize external URL resolution")


def _read_html(path: str | Path) -> tuple[Path, bytes, str]:
    source = Path(path).expanduser().resolve()
    if source.suffix.casefold() not in {".html", ".htm"}:
        raise ManualSearchImportError("input must be a local .html or .htm file")
    try:
        if not source.is_file():
            raise ManualSearchImportError(f"HTML input is not a regular file: {source}")
        raw = source.read_bytes()
    except OSError as error:
        raise ManualSearchImportError(f"HTML input is unreadable: {source}") from error
    if not raw:
        raise ManualSearchImportError("HTML input must not be empty")
    if len(raw) > MAX_INPUT_HTML_BYTES:
        raise ManualSearchImportError(
            f"HTML input exceeds the {MAX_INPUT_HTML_BYTES}-byte limit"
        )
    return source, raw, raw.decode("utf-8-sig", errors="replace")


def extract_manual_search_results(
    html_path: str | Path,
    *,
    query: str,
    maximum_results: int,
) -> dict[str, object]:
    """Extract a saved page through the production organic-result extractor."""
    if not isinstance(query, str) or not query.strip():
        raise ManualSearchImportError("original search query must be non-empty")
    if isinstance(maximum_results, bool) or maximum_results < 1:
        raise ManualSearchImportError("maximum results must be >= 1")
    source, raw, html = _read_html(html_path)
    rows = extract_organic_results(
        _SoupDriver(html),
        maximum_results,
        resolution_timeout=0.1,
        resolution_cache={},
        open_request=_deny_google_redirect_request,
    )
    if not rows:
        raise ManualSearchImportError("saved HTML contains no extractable organic results")
    digest = sha256(raw).hexdigest()
    normalized_query = query.strip()
    for row in rows:
        row.update({
            "source": "manual_google_search_html",
            "source_query": normalized_query,
            "manual_input_sha256": digest,
        })
    classifications = tuple(classify_official_site(row) for row in rows)
    return {
        "path": source,
        "input_html_sha256": digest,
        "input_byte_count": len(raw),
        "original_query": query,
        "query": normalized_query,
        "rows": tuple(rows),
        "classifications": classifications,
    }


def _candidate_cohort(extraction: Mapping[str, object]) -> tuple[tuple[int, str], ...]:
    cohort = []
    for row, classification in zip(
        extraction["rows"], extraction["classifications"], strict=True,
    ):
        if classification.decision in {
            OfficialSiteDecision.ACCEPT, OfficialSiteDecision.REVIEW,
        }:
            cohort.append((0, stable_result_key(search_result_identity(row))))
    return tuple(sorted(cohort))


def inspect_manual_search_import(
    html_path: str | Path,
    *,
    query: str,
    run_id: str,
    verification_run_id: str,
    maximum_results: int = 20,
    maximum_candidates: int = 20,
    target_country: str = "Tunisia",
    target_city: str = "",
    operator_identities: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Return extraction diagnostics and exact website-authorization scope."""
    if not str(run_id).strip() or not str(verification_run_id).strip():
        raise ManualSearchImportError("run IDs must be non-empty")
    if isinstance(maximum_candidates, bool) or maximum_candidates < 1:
        raise ManualSearchImportError("maximum candidates must be >= 1")
    extraction = extract_manual_search_results(
        html_path, query=query, maximum_results=maximum_results,
    )
    cohort = _candidate_cohort(extraction)
    if len(cohort) > maximum_candidates:
        raise ManualSearchImportError(
            "eligible website-verification cohort exceeds maximum candidates"
        )
    normalized_operator_identities = (
        normalize_website_verification_operator_identities(
            operator_identities,
            eligible_result_keys=tuple(result_key for _, result_key in cohort),
        )
    )
    verification_configuration = {
        "target_country": str(target_country).strip(),
        "target_city": str(target_city).strip(),
        "maximum_candidates": maximum_candidates,
        "identity_policy": IDENTITY_HANDOFF_POLICY_VERSION,
        "operator_identities_sha256": website_verification_operator_identities_digest(
            normalized_operator_identities
        ),
    }
    decisions: dict[str, int] = {}
    for classification in extraction["classifications"]:
        decision = classification.decision.value
        decisions[decision] = decisions.get(decision, 0) + 1
    return {
        "format": MANUAL_IMPORT_FORMAT,
        "run_id": run_id,
        "verification_run_id": verification_run_id,
        "provider": MANUAL_SEARCH_IMPORT_PROVIDER,
        "discovery_method": "MANUAL_SAVED_HTML",
        "input_path": str(extraction["path"]),
        "input_html_sha256": extraction["input_html_sha256"],
        "input_byte_count": extraction["input_byte_count"],
        "original_search_query": extraction["original_query"],
        "normalized_search_query": extraction["query"],
        "extracted_result_count": len(extraction["rows"]),
        "classification_counts": decisions,
        "candidate_count": len(cohort),
        "verification_configuration": verification_configuration,
        "verification_configuration_sha256": payload_hash(
            verification_configuration
        ),
        "input_cohort_sha256": website_verification_input_cohort_digest(
            run_id, cohort,
        ),
        "results": [
            {
                "result_index": row.get("result_index"),
                "title": row.get("company_name", ""),
                "resolved_url": row.get("source_url", ""),
                "raw_url": row.get("raw_url", ""),
                "displayed_domain": row.get("displayed_domain", ""),
                "resolution_error": row.get("resolution_error", ""),
                "decision": classification.decision.value,
                "reason_codes": list(classification.reason_codes),
                "result_key": stable_result_key(search_result_identity(row)),
            }
            for row, classification in zip(
                extraction["rows"], extraction["classifications"], strict=True,
            )
        ],
        "candidates": [
            {"query_index": query_index, "result_key": result_key}
            for query_index, result_key in cohort
        ],
    }


def _local_website_fetcher(
    website_html: Mapping[str, str | Path] | None,
    *,
    allow_external_requests: bool,
):
    evidence: dict[str, dict[str, object]] = {}
    for url, path in (website_html or {}).items():
        domain = normalize_domain(url)
        if not domain:
            raise ManualSearchImportError(
                f"website HTML key is not an HTTP(S) website: {url!r}"
            )
        if domain in evidence:
            raise ManualSearchImportError(
                f"website HTML mapping repeats domain {domain!r}"
            )
        source, raw, html = _read_html(path)
        evidence[domain] = {
            "html": html,
            "http_status": 200,
            "transport_error": "",
            "local_path": str(source),
            "local_html_sha256": sha256(raw).hexdigest(),
        }

    def fetch(url: str) -> Mapping[str, object]:
        local = evidence.get(normalize_domain(url))
        if local is not None:
            return local
        if allow_external_requests:
            return fetch_website_bounded(url)
        return {
            "html": "",
            "http_status": None,
            "transport_error": "LOCAL_WEBSITE_HTML_NOT_SUPPLIED",
        }

    return fetch, evidence


def _manual_configuration(
    extraction: Mapping[str, object],
    *,
    maximum_results: int,
    maximum_candidates: int,
    maximum_new_companies: int,
    target_country: str,
    target_city: str,
    local_evidence: Mapping[str, Mapping[str, object]],
    allow_external_requests: bool,
    operator_identities_sha256: str,
) -> dict[str, object]:
    decisions: dict[str, int] = {}
    resolution_errors: dict[str, int] = {}
    for row, classification in zip(
        extraction["rows"], extraction["classifications"], strict=True,
    ):
        decisions[classification.decision.value] = (
            decisions.get(classification.decision.value, 0) + 1
        )
        error = str(row.get("resolution_error") or "")
        if error:
            resolution_errors[error] = resolution_errors.get(error, 0) + 1
    return {
        "format": MANUAL_IMPORT_FORMAT,
        "discovery_method": "MANUAL_SAVED_HTML",
        "provider": MANUAL_SEARCH_IMPORT_PROVIDER,
        "original_search_query": extraction["original_query"],
        "normalized_search_query": extraction["query"],
        "input_path": str(extraction["path"]),
        "input_html_sha256": extraction["input_html_sha256"],
        "input_byte_count": extraction["input_byte_count"],
        "maximum_results": maximum_results,
        "maximum_candidates": maximum_candidates,
        "maximum_new_companies": maximum_new_companies,
        "website_verification_policy": WEBSITE_VERIFICATION_POLICY_REQUIRED,
        "website_verification_target_country": target_country,
        "website_verification_target_city": target_city,
        "operator_identities_sha256": operator_identities_sha256,
        "external_website_requests_enabled": allow_external_requests,
        "local_website_html": {
            domain: {
                "path": item["local_path"],
                "sha256": item["local_html_sha256"],
            }
            for domain, item in sorted(local_evidence.items())
        },
        "extraction_diagnostics": {
            "extractor": "utils.google_search_discovery.extract_organic_results",
            "extracted_result_count": len(extraction["rows"]),
            "classification_counts": decisions,
            "resolution_error_counts": resolution_errors,
        },
    }


def _require_schema_v11(database: str | Path) -> Path:
    path = Path(database).expanduser().resolve()
    connection = open_registry_readonly(path)
    try:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    finally:
        connection.close()
    if version != 11:
        raise ManualSearchImportError(
            f"manual Search import requires an existing schema-v11 registry, got v{version}"
        )
    return path


def run_manual_search_import(
    html_path: str | Path,
    *,
    query: str,
    run_id: str,
    verification_run_id: str,
    registry_path: str | Path,
    export_directory: str | Path,
    website_verification_authorization: str | Path | None,
    website_html: Mapping[str, str | Path] | None = None,
    maximum_results: int = 20,
    maximum_candidates: int = 20,
    maximum_new_companies: int = 20,
    target_country: str = "Tunisia",
    target_city: str = "",
    allow_external_website_requests: bool = False,
    operator_identities: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Import one saved result page and publish only verified registry evidence."""
    if not str(run_id).strip() or not str(verification_run_id).strip():
        raise ManualSearchImportError("run IDs must be non-empty")
    if isinstance(maximum_new_companies, bool) or maximum_new_companies < 1:
        raise ManualSearchImportError("maximum new companies must be >= 1")
    normalized_operator_identities = (
        normalize_website_verification_operator_identities(operator_identities)
    )
    inspection = inspect_manual_search_import(
        html_path,
        query=query,
        run_id=run_id,
        verification_run_id=verification_run_id,
        maximum_results=maximum_results,
        maximum_candidates=maximum_candidates,
        target_country=target_country,
        target_city=target_city,
        operator_identities=normalized_operator_identities,
    )
    extraction = extract_manual_search_results(
        html_path, query=query, maximum_results=maximum_results,
    )
    fetcher, local_evidence = _local_website_fetcher(
        website_html,
        allow_external_requests=allow_external_website_requests,
    )
    configuration = _manual_configuration(
        extraction,
        maximum_results=maximum_results,
        maximum_candidates=maximum_candidates,
        maximum_new_companies=maximum_new_companies,
        target_country=str(target_country).strip(),
        target_city=str(target_city).strip(),
        local_evidence=local_evidence,
        allow_external_requests=allow_external_website_requests,
        operator_identities_sha256=website_verification_operator_identities_digest(
            normalized_operator_identities
        ),
    )
    database = _require_schema_v11(registry_path)
    session = AuthoritativeSearchSession(
        database,
        export_directory,
        run_id=run_id,
        run_configuration_hash=payload_hash(configuration),
        run_configuration=configuration,
        queries=(extraction["query"],),
        new_company_limit=maximum_new_companies,
        max_new_per_query=maximum_new_companies,
        manual_search_import=True,
    )
    try:
        session.start_heartbeat()
        session.start_query(0)
        identities = [search_result_identity(row) for row in extraction["rows"]]
        session.record_discovered_results(0, identities)
        for row, identity, classification in zip(
            extraction["rows"], identities, extraction["classifications"], strict=True,
        ):
            session.record_result_classification(0, identity, classification)
            if classification.decision is OfficialSiteDecision.REJECT:
                session.record_result_outcome(
                    0, identity, inspected=True, outcome="REJECTED",
                    rejection_reason=";".join(classification.reason_codes),
                )
        session.finish_query(0, "COMPLETED")
        verification = verify_search_candidates(
            session,
            verification_run_id=verification_run_id,
            authorization_document=website_verification_authorization,
            maximum_candidates=maximum_candidates,
            fetcher=fetcher,
            target_country=str(target_country).strip(),
            target_city=str(target_city).strip(),
            operator_identities=normalized_operator_identities,
        )
        outcome = session.derive_run_outcome()
        publication = session.finalize_outcome(outcome)
        if publication is None or outcome.status.value != "SUCCESS":
            raise ManualSearchImportError(
                f"manual Search import ended with {outcome.status.value}"
            )
        return {
            "status": "SUCCESS",
            "run_id": run_id,
            "verification_run_id": verification_run_id,
            "provider": MANUAL_SEARCH_IMPORT_PROVIDER,
            "input_html_sha256": extraction["input_html_sha256"],
            "query": extraction["original_query"],
            "extracted_result_count": len(extraction["rows"]),
            "website_verification": verification,
            "publication": publication,
            "authorization_scope": inspection,
        }
    except BaseException:
        if not session.closed:
            try:
                session.fail("FAILED")
            except BaseException:
                pass
        raise


def _website_mapping(values: list[str]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for value in values:
        url, separator, path = value.partition("=")
        if not separator or not url.strip() or not path.strip():
            raise ManualSearchImportError(
                "--website-html must use URL=/absolute/path.html"
            )
        if url in result:
            raise ManualSearchImportError(f"duplicate --website-html URL: {url}")
        result[url] = Path(path)
    return result


def _operator_identity_mapping(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    source = path.expanduser().resolve()
    try:
        if not source.is_file():
            raise ManualSearchImportError(
                f"operator identity JSON is not a regular file: {source}"
            )
        raw = source.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise ManualSearchImportError(
            f"operator identity JSON is unreadable: {source}"
        ) from error

    def reject_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ManualSearchImportError(
                    f"operator identity JSON contains conflicting entries for {key!r}"
                )
            result[key] = value
        return result

    try:
        values = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
    except ManualSearchImportError:
        raise
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ManualSearchImportError("operator identity JSON is invalid") from error
    try:
        return normalize_website_verification_operator_identities(values)
    except ValueError as error:
        raise ManualSearchImportError(str(error)) from error


def _parser() -> ArgumentParser:
    parser = ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("inspect", "run"):
        child = subparsers.add_parser(command)
        child.add_argument("--html", required=True, type=Path)
        child.add_argument("--query", required=True)
        child.add_argument("--run-id", required=True)
        child.add_argument("--verification-run-id", required=True)
        child.add_argument("--maximum-results", type=int, default=20)
        child.add_argument("--maximum-candidates", type=int, default=20)
        child.add_argument("--target-country", default="Tunisia")
        child.add_argument("--target-city", default="")
        child.add_argument("--operator-identities-json", type=Path)
    run = subparsers.choices["run"]
    run.add_argument("--registry-path", required=True, type=Path)
    run.add_argument("--export-directory", required=True, type=Path)
    run.add_argument("--website-verification-authorization", type=Path)
    run.add_argument("--website-html", action="append", default=[], metavar="URL=PATH")
    run.add_argument("--maximum-new-companies", type=int, default=20)
    run.add_argument("--allow-external-website-requests", action="store_true")
    return parser


def _json_safe(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    common = {
        "html_path": args.html,
        "query": args.query,
        "run_id": args.run_id,
        "verification_run_id": args.verification_run_id,
        "maximum_results": args.maximum_results,
        "maximum_candidates": args.maximum_candidates,
        "target_country": args.target_country,
        "target_city": args.target_city,
    }
    try:
        common["operator_identities"] = _operator_identity_mapping(
            args.operator_identities_json
        )
        if args.command == "inspect":
            result = inspect_manual_search_import(**common)
        else:
            result = run_manual_search_import(
                **common,
                registry_path=args.registry_path,
                export_directory=args.export_directory,
                website_verification_authorization=(
                    args.website_verification_authorization
                ),
                website_html=_website_mapping(args.website_html),
                maximum_new_companies=args.maximum_new_companies,
                allow_external_website_requests=(
                    args.allow_external_website_requests
                ),
            )
        print(canonical_json(_json_safe(result)))
        return 0
    except Exception as error:
        print(canonical_json({
            "status": "FAILED",
            "error_type": type(error).__name__,
            "error": str(error),
        }), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
