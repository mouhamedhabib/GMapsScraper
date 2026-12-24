"""Pure Google company Search query and run-configuration contracts."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import unicodedata

from company_registry.discovery_adapter import DiscoveryMode, parse_discovery_mode
from company_registry.normalization import payload_hash


DEFAULT_COMPANY_SEARCH_QUERY_FILE = Path("./search_company_queries.txt")
SEARCH_RUN_CONFIGURATION_VERSION = "company-search-run-v1"
DEFAULT_SEARCH_MAX_RUNTIME_SECONDS = 300
WEBSITE_VERIFICATION_POLICY_REQUIRED = "website-verification-required-v1"


class SearchQueryFileError(ValueError):
    """The company Search query file is not a valid exact query plan."""


def normalize_company_search_query(value: str) -> str:
    """Return the stable query text used for execution, hashing, and ledgers."""
    normalized = unicodedata.normalize("NFKC", str(value))
    return " ".join(normalized.split())


@dataclass(frozen=True)
class CompanySearchQueryPlan:
    """Ordered normalized company Search queries and their exact digests."""

    source_path: Path
    queries: tuple[str, ...]
    query_file_sha256: str
    query_list_sha256: str

    @property
    def query_count(self) -> int:
        return len(self.queries)


def load_company_search_query_plan(path: str | Path) -> CompanySearchQueryPlan:
    """Load one independent company Search query plan, failing on ambiguity."""
    source_path = Path(path)
    raw = source_path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise SearchQueryFileError(
            "Company Search query file must be valid UTF-8"
        ) from error
    queries: list[str] = []
    first_line_by_identity: dict[str, int] = {}

    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        query = normalize_company_search_query(stripped)
        if not query:
            continue
        if "\x00" in query:
            raise SearchQueryFileError(
                f"Line {line_number} contains a NUL character"
            )
        identity = query.casefold()
        first_line = first_line_by_identity.get(identity)
        if first_line is not None:
            raise SearchQueryFileError(
                f"Line {line_number} duplicates line {first_line} after "
                "Unicode/whitespace normalization"
            )
        first_line_by_identity[identity] = line_number
        queries.append(query)

    if not queries:
        raise SearchQueryFileError(
            "Company Search query file must contain at least one query"
        )

    ordered_queries = tuple(queries)
    return CompanySearchQueryPlan(
        source_path=source_path,
        queries=ordered_queries,
        query_file_sha256=sha256(raw).hexdigest(),
        query_list_sha256=payload_hash(list(ordered_queries)),
    )


@dataclass(frozen=True)
class SearchRunConfiguration:
    """Exact schema-free identity for one company Search discovery run."""

    query_plan: CompanySearchQueryPlan
    discovery_mode: DiscoveryMode | str
    new_company_limit: int | None
    query_delay_seconds: float
    result_timeout_seconds: float
    windowed: bool
    incremental: bool
    rebuild: bool
    max_new_per_query: int | None = None
    maximum_pages_per_query: int | None = None
    maximum_runtime_seconds: int = DEFAULT_SEARCH_MAX_RUNTIME_SECONDS
    website_verification_policy: str | None = None

    def __post_init__(self) -> None:
        mode = parse_discovery_mode(self.discovery_mode)
        object.__setattr__(self, "discovery_mode", mode)
        object.__setattr__(
            self, "query_delay_seconds", float(self.query_delay_seconds),
        )
        object.__setattr__(
            self, "result_timeout_seconds", float(self.result_timeout_seconds),
        )
        if self.maximum_pages_per_query is None:
            object.__setattr__(
                self,
                "maximum_pages_per_query",
                max(10, self.new_company_limit or 0),
            )
        if not self.query_plan.queries:
            raise ValueError("query_plan must contain at least one query")
        if self.new_company_limit is not None and self.new_company_limit < 0:
            raise ValueError("new_company_limit must be zero or greater")
        if self.max_new_per_query is not None and self.max_new_per_query < 1:
            raise ValueError("max_new_per_query must be at least one")
        if self.query_delay_seconds < 0:
            raise ValueError("query_delay_seconds must be zero or greater")
        if self.result_timeout_seconds <= 0:
            raise ValueError("result_timeout_seconds must be greater than zero")
        if (
            isinstance(self.maximum_pages_per_query, bool)
            or not isinstance(self.maximum_pages_per_query, int)
            or self.maximum_pages_per_query < 1
        ):
            raise ValueError("maximum_pages_per_query must be at least one")
        if (
            isinstance(self.maximum_runtime_seconds, bool)
            or not isinstance(self.maximum_runtime_seconds, int)
            or self.maximum_runtime_seconds < 1
        ):
            raise ValueError("maximum_runtime_seconds must be a positive integer")
        if self.website_verification_policy not in {
            None, WEBSITE_VERIFICATION_POLICY_REQUIRED,
        }:
            raise ValueError("unsupported website verification policy")

    @property
    def canonical_payload(self) -> dict[str, object]:
        payload = {
            "configuration_version": SEARCH_RUN_CONFIGURATION_VERSION,
            "source_system": "GOOGLE_SEARCH",
            "queries": list(self.query_plan.queries),
            "query_count": self.query_plan.query_count,
            "query_file_sha256": self.query_plan.query_file_sha256,
            "query_list_sha256": self.query_plan.query_list_sha256,
            "discovery_mode": self.discovery_mode.value,
            "new_company_limit": self.new_company_limit,
            "max_new_per_query": self.max_new_per_query,
            "maximum_pages_per_query": self.maximum_pages_per_query,
            "maximum_runtime_seconds": self.maximum_runtime_seconds,
            "query_delay_seconds": self.query_delay_seconds,
            "result_timeout_seconds": self.result_timeout_seconds,
            "windowed": bool(self.windowed),
            "incremental": bool(self.incremental),
            "rebuild": bool(self.rebuild),
        }
        if self.website_verification_policy is not None:
            payload["website_verification_policy"] = self.website_verification_policy
        return payload

    @property
    def configuration_sha256(self) -> str:
        return payload_hash(self.canonical_payload)


def build_search_run_configuration(
    query_file: str | Path,
    *,
    discovery_mode: DiscoveryMode | str,
    new_company_limit: int | None,
    query_delay_seconds: float,
    result_timeout_seconds: float,
    windowed: bool,
    incremental: bool,
    rebuild: bool,
    max_new_per_query: int | None = None,
    maximum_pages_per_query: int | None = None,
    maximum_runtime_seconds: int = DEFAULT_SEARCH_MAX_RUNTIME_SECONDS,
    website_verification_policy: str | None = None,
) -> SearchRunConfiguration:
    """Parse and bind the exact current company Search run inputs."""
    return SearchRunConfiguration(
        query_plan=load_company_search_query_plan(query_file),
        discovery_mode=discovery_mode,
        new_company_limit=new_company_limit,
        max_new_per_query=max_new_per_query,
        maximum_pages_per_query=maximum_pages_per_query,
        maximum_runtime_seconds=maximum_runtime_seconds,
        website_verification_policy=website_verification_policy,
        query_delay_seconds=query_delay_seconds,
        result_timeout_seconds=result_timeout_seconds,
        windowed=windowed,
        incremental=incremental,
        rebuild=rebuild,
    )
