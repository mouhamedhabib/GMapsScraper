"""
Google Search Company Discovery
===============================

Purpose:
    Discover likely official company websites from ordinary Google results
    while excluding directories, social networks, job boards, and articles.

Pipeline:
    search_company_queries.txt -> google_search_discovery.py
                       -> google_search_companies.csv -> build_leads.py

Input:
    One search query per line plus result-limit, delay, and browser settings.

Output:
    A resumable CSV of company name, normalized website, source query, URL,
    and deterministic query-derived geographic metadata.

Previous / next:
    This is an optional discovery entry point; ``build_leads.py`` normally follows.
"""

from argparse import ArgumentParser
from csv import DictReader, DictWriter
import json
from os import replace
from pathlib import Path
from re import IGNORECASE, compile
from select import select
import sys
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from urllib.parse import quote_plus, unquote_plus, urlsplit

if __package__ in {None, ""}:  # Preserve the documented direct-script CLI.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from company_registry.discovery_adapter import (
    DiscoveryMode,
    RegistryUnavailableError,
    parse_discovery_mode,
)
from company_registry.normalization import canonical_json
from company_registry.storage import open_registry_readonly
from company_registry.search_authoritative import (
    AuthoritativeSearchSession,
    DEFAULT_AUTHORITATIVE_SEARCH_EXPORT_DIRECTORY,
    search_observation,
)
from company_registry.shadow import DEFAULT_REPORT_DIRECTORY, DEFAULT_SHADOW_DATABASE
from utils.search_run_config import (
    DEFAULT_COMPANY_SEARCH_QUERY_FILE,
    CompanySearchQueryPlan,
    WEBSITE_VERIFICATION_POLICY_REQUIRED,
    build_search_run_configuration,
    load_company_search_query_plan,
)
from utils.search_query_outcomes import (
    SearchDiscoveryExecutionError,
    SearchDiscoveryIncompleteError,
    SearchDiscoveryResult,
    SearchQueryOutcome,
    SearchQueryResult,
    SearchTerminationReason,
    classify_query_exception,
)
from utils.provider_authorization import (
    DISCOVERY_CLASSIFIER_VERSION,
    LEGACY_DISCOVERY_CLASSIFIER_VERSION,
    validate_provider_authorization_document,
)
from utils.official_site_classifier import (
    OfficialSiteDecision,
    classify_official_site,
)
from utils.search_browser import (
    SearchBrowserCleanupError,
    SearchBrowserConfig,
    SearchBrowserError,
    SearchBrowserReadinessError,
    SearchBrowserSession,
    SearchBrowserUnavailableError,
    build_search_chrome_driver,
    config_with_windowed,
    preflight_search_browser,
)


class SearchRuntimeDeadlineExceeded(TimeoutError):
    """The exact authorized Search invocation runtime has been exhausted."""


def _read_console_input_before_deadline(prompt: str, timeout: float) -> str:
    """Read one console line without waiting beyond the authorized deadline."""
    if timeout <= 0:
        raise SearchRuntimeDeadlineExceeded("Search runtime limit exhausted")
    print(prompt, end="", flush=True)
    readable, _, _ = select([sys.stdin], [], [], timeout)
    if not readable:
        raise SearchRuntimeDeadlineExceeded("Search runtime limit exhausted")
    value = sys.stdin.readline()
    if value == "":
        raise EOFError
    return value.rstrip("\n")

try:
    from utils.build_leads import clean_value, website_domain
    from utils.discovery_timestamps import discovery_timestamp, earliest_added_at
    from utils.geography import extract_queries_geography
    from utils.known_companies import KnownCompanies
    from utils.google_search_client import extract_organic_results as extract_raw_organic_results
except ModuleNotFoundError:  # Support direct execution from the utils directory.
    from build_leads import clean_value, website_domain
    from discovery_timestamps import discovery_timestamp, earliest_added_at
    from geography import extract_queries_geography
    from known_companies import KnownCompanies
    from google_search_client import extract_organic_results as extract_raw_organic_results


# Maps retains ``queries.txt`` and job discovery retains ``google_queries.txt``.
# Company Search has an independent default under ADR-01 Phase I.
DEFAULT_QUERY_FILE = DEFAULT_COMPANY_SEARCH_QUERY_FILE
DEFAULT_OUTPUT = Path("./CSV_FILES/google_search_companies.csv")
DISCOVERY_FIELDS = (
    "company_name",
    "website",
    "source",
    "source_query",
    "source_url",
    "country",
    "city",
    "location",
    "added_at",
)

# ---------------------------------------------------------------------------
# OFFICIAL-WEBSITE FILTERS
# ---------------------------------------------------------------------------
# Keep this list explicit and conservative. Entries match the domain itself and
# any of its subdomains.
BLOCKED_DOMAINS = {
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "wikipedia.org",
    "reddit.com",
    "x.com",
    "twitter.com",
    "doubleclick.net",
    "googleadservices.com",
    # Job boards.
    "monster.com",
    "ziprecruiter.com",
    "wellfound.com",
    "trabajo.org",
    "meetfrank.com",
    # News and publishing platforms.
    "reuters.com",
    "bloomberg.com",
    "forbes.com",
    "medium.com",
    # Generic directories and review/aggregation sites.
    "clutch.co",
    "goodfirms.co",
    "sortlist.com",
    "crunchbase.com",
    "yellowpages.com",
    "yelp.com",
    "techbehemoths.com",
    "elioplus.com",
    "f6s.com",
    "saasdatabase.net",
    "africashore.com",
    "designrush.com",
    "upwork.com",
}

# Match these as whole domain labels so rules such as ``indeed.*`` cover
# indeed.com, indeed.fr, and their subdomains without matching a name such as
# indeedsoftware.com.
BLOCKED_DOMAIN_WILDCARDS = {
    # Job boards.
    "optioncarriere",
    "indeed",
    "glassdoor",
    "jooble",
    # Directories and marketplaces.
    "sortlist",
    "freelancer",
}

BLOCKED_PAGE_MARKERS = (
    "our systems have detected unusual traffic",
    "unusual traffic from your computer network",
    "verify you are human",
    "verify that you're not a robot",
    "recaptcha",
    "before you continue to google",
    "consent.google.com",
)

TITLE_SEPARATOR = compile(r"\s+(?:\||[-–—])\s+", flags=IGNORECASE)
PDF_PATH = compile(r"\.pdf(?:$|[?#])", flags=IGNORECASE)
AGGREGATOR_TITLE_PATTERNS = (
    compile(r"^top\s+\d+\b", IGNORECASE),
    compile(r"^top(?:\s+\d+)?\b.*\b(?:companies|firms|agencies|developers)\b", IGNORECASE),
    compile(r"^best\b.*\b(?:companies|firms|agencies|developers)\b", IGNORECASE),
    compile(r"^\d+\b.*\bsoftware\s+companies\s+in\b", IGNORECASE),
    compile(r"^(?:\d+\s+)?(?:software\s+)?companies\s+in\b", IGNORECASE),
    compile(r"^freelancers?\s+in\b", IGNORECASE),
    compile(r"^jobs?\s+in\b", IGNORECASE),
    compile(r"^offres?\s+d['’]emploi\b", IGNORECASE),
    compile(r"\bhire\s+(?:a\s+|the\s+)?developers?\b", IGNORECASE),
    compile(r"^(?:the\s+)?directory\b|\bdirectory\s+of\b", IGNORECASE),
    compile(r"^list\s+of\b", IGNORECASE),
)
ARTICLE_PATH_SEGMENTS = {
    "article",
    "articles",
    "blog",
    "blogs",
    "category",
    "companies",
    "compare",
    "comparison",
    "directory",
    "emploi",
    "jobs",
    "listing",
    "listings",
    "news",
    "search",
}
ARTICLE_SLUG_MARKERS = {
    "quelle entreprise",
}


def domain_matches(domain, blocked_domain):
    return domain == blocked_domain or domain.endswith("." + blocked_domain)


def wildcard_domain_matches(domain, blocked_label):
    return blocked_label in domain.split(".")[:-1]


def is_google_domain(domain):
    labels = domain.split(".")
    return "google" in labels or domain_matches(domain, "googleusercontent.com")


def is_suitable_company_url(url):
    """Return whether a result URL can plausibly be an official website."""
    value = clean_value(url)
    if not value or PDF_PATH.search(value):
        return False
    parsed = urlsplit(value if "://" in value else "//" + value)
    if parsed.scheme and parsed.scheme.casefold() not in {"http", "https"}:
        return False
    domain = website_domain(value)
    if not domain or is_google_domain(domain):
        return False
    if any(domain_matches(domain, blocked) for blocked in BLOCKED_DOMAINS):
        return False
    if any(
        wildcard_domain_matches(domain, blocked)
        for blocked in BLOCKED_DOMAIN_WILDCARDS
    ):
        return False
    return True


def has_aggregator_title(title):
    title = clean_value(title)
    return any(pattern.search(title) for pattern in AGGREGATOR_TITLE_PATTERNS)


def has_article_path(url):
    parsed = urlsplit(url if "://" in url else "//" + url)
    path = unquote_plus(parsed.path).casefold()
    segments = {segment for segment in path.split("/") if segment}
    return bool(segments & ARTICLE_PATH_SEGMENTS)


def has_known_article_slug(url):
    parsed = urlsplit(url if "://" in url else "//" + url)
    path = unquote_plus(parsed.path).casefold()
    return any(marker in path for marker in ARTICLE_SLUG_MARKERS)


def domain_is_represented_by_title(domain, title):
    """Conservatively recognize a publisher's own branded result title."""
    brand = domain.split(".", 1)[0]
    normalized_brand = "".join(character for character in brand if character.isalnum())
    title_lead = TITLE_SEPARATOR.split(clean_value(title), maxsplit=1)[0]
    normalized_title = "".join(
        character for character in title_lead.casefold() if character.isalnum()
    )
    return (
        len(normalized_brand) >= 2
        and normalized_brand == normalized_title
    )


def is_suitable_company_result(title, url):
    """Return whether URL and title evidence suggest an official company site."""
    if not is_suitable_company_url(url) or has_aggregator_title(title):
        return False
    domain = website_domain(url)
    if has_known_article_slug(url):
        return False
    if has_article_path(url) and not domain_is_represented_by_title(domain, title):
        return False
    return True


def normalized_website(url):
    """Return a deterministic origin URL using build_leads' domain identity."""
    domain = website_domain(url)
    return f"https://{domain}/" if domain else ""


def company_name_from_title(title):
    """Remove only a clear title suffix; otherwise retain the visible title."""
    cleaned = clean_value(title)
    if not cleaned:
        return ""
    first_part = TITLE_SEPARATOR.split(cleaned, maxsplit=1)[0].strip()
    return first_part if len(first_part) >= 2 else cleaned


def split_provenance(value):
    return [item.strip() for item in (value or "").split(";") if item.strip()]


def add_unique(values, value):
    if value and value.casefold() not in {item.casefold() for item in values}:
        values.append(value)


def normalize_discovery(row):
    source_url = clean_value(row.get("source_url") or row.get("website"))
    company_name = clean_value(row.get("company_name"))
    if not is_suitable_company_result(company_name, source_url):
        return None
    source_query = ";".join(split_provenance(row.get("source_query")))
    geography = extract_queries_geography(source_query)
    return {
        "company_name": company_name_from_title(company_name),
        "website": normalized_website(source_url),
        "source": "google_search",
        "source_query": source_query,
        "source_url": source_url,
        **geography,
        "added_at": clean_value(row.get("added_at")),
    }


def normalize_classified_discovery(row):
    """Normalize a classifier-accepted row without reapplying legacy policy."""
    source_url = clean_value(row.get("source_url") or row.get("website"))
    source_query = ";".join(split_provenance(row.get("source_query")))
    return {
        "company_name": company_name_from_title(row.get("company_name")),
        "website": normalized_website(source_url),
        "source": "google_search",
        "source_query": source_query,
        "source_url": source_url,
        **extract_queries_geography(source_query),
        "added_at": clean_value(row.get("added_at")),
    }


def merge_discoveries(existing_rows, new_rows):
    """Merge discoveries by normalized domain while preserving query evidence."""
    merged = []
    domain_indexes = {}
    for candidate in [*existing_rows, *new_rows]:
        row = normalize_discovery(candidate)
        if row is None:
            continue
        domain = website_domain(row["website"])
        index = domain_indexes.get(domain)
        if index is None:
            domain_indexes[domain] = len(merged)
            merged.append(row)
            continue
        current = merged[index]
        queries = split_provenance(current["source_query"])
        for query in split_provenance(row["source_query"]):
            add_unique(queries, query)
        current["source_query"] = ";".join(queries)
        # Re-resolve after merging provenance: compatible queries can supply a
        # missing city, while conflicting markets must remain visibly blank.
        current.update(extract_queries_geography(current["source_query"]))
        if not current["company_name"] and row["company_name"]:
            current["company_name"] = row["company_name"]
        if not current["source_url"] and row["source_url"]:
            current["source_url"] = row["source_url"]
        current["added_at"] = earliest_added_at(
            (current.get("added_at"), row.get("added_at"))
        )
    return merged


def merge_accepted_discoveries(existing_rows, candidate_rows):
    """Timestamp only domains that are absent from the durable checkpoint."""
    discoveries = merge_discoveries(existing_rows, [])
    known_domains = {website_domain(row.get("website")) for row in discoveries}
    prepared = []
    for candidate in candidate_rows:
        row = dict(candidate)
        normalized = normalize_discovery(row)
        domain = website_domain(normalized.get("website")) if normalized else ""
        if domain and domain not in known_domains:
            row["added_at"] = discovery_timestamp()
            known_domains.add(domain)
        prepared.append(row)
    return merge_discoveries(discoveries, prepared)


def read_discoveries(path):
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as file_handler:
        return list(DictReader(file_handler))


def atomic_write_discoveries(path, rows):
    """Replace the CSV atomically so an interrupted run retains prior progress."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            "w",
            newline="",
            encoding="utf-8-sig",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as file_handler:
            temporary_path = Path(file_handler.name)
            writer = DictWriter(file_handler, fieldnames=DISCOVERY_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def load_queries(path):
    """Load user-authored queries, preserving the first spelling verbatim.

    Surrounding whitespace is not part of a query. Internal whitespace and
    case are preserved for execution/provenance, but collapsed case-insensitive
    whitespace is used to identify duplicates.
    """
    queries = []
    seen = set()
    with path.open("r", encoding="utf-8-sig") as file_handler:
        for line in file_handler:
            original = line.strip()
            if not original or original.startswith("#"):
                continue
            normalized = " ".join(original.split()).casefold()
            if normalized in seen:
                continue
            seen.add(normalized)
            queries.append(original)
    return queries


def create_chrome_driver(
    windowed=False,
    *,
    browser_config: SearchBrowserConfig | None = None,
    profile_directory: Path,
):
    """Create Search Chrome from explicit preflighted local components."""
    config = config_with_windowed(browser_config, windowed=windowed)
    readiness = preflight_search_browser(config)
    return build_search_chrome_driver(config, readiness, Path(profile_directory))


def blocked_search_page(driver):
    current_url = clean_value(getattr(driver, "current_url", "")).casefold()
    title = clean_value(getattr(driver, "title", "")).casefold()
    try:
        body = driver.find_element("tag name", "body").text.casefold()
    except Exception:
        body = ""
    page_text = " ".join((current_url, title, body))
    return next((marker for marker in BLOCKED_PAGE_MARKERS if marker in page_text), "")


def extract_organic_results(
    driver, limit, verbose=False, resolution_timeout=3.0,
    resolution_cache=None, open_request=None,
):
    """Extract title/link pairs from rendered organic result containers."""
    classify_candidates = (
        getattr(driver, "_official_site_classification_enabled", False) is True
    )
    rows = extract_raw_organic_results(
        driver,
        limit,
        verbose=verbose,
        accept_result=(None if classify_candidates else is_suitable_company_result),
        include_incomplete=classify_candidates,
        include_diagnostics=classify_candidates,
        resolution_timeout=resolution_timeout,
        resolution_cache=resolution_cache,
        open_request=open_request,
        displayed_domain_fallback=True,
    )
    normalized = []
    for row in rows:
        candidate = {
            "company_name": row["title"],
            "source_url": row["url"],
        }
        if classify_candidates:
            candidate.update({
                key: value for key, value in row.items()
                if key not in {"title", "url", "outer_html", "href_attribute",
                               "href_property"}
            })
        normalized.append(candidate)
    return normalized


def read_current_search_results(
    driver, query, limit, timeout, verbose=False, resolution_cache=None,
):
    """Read results from the current page without navigating or refreshing it."""
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.support.ui import WebDriverWait

    WebDriverWait(driver, timeout).until(
        lambda current: current.find_elements("tag name", "body")
    )
    try:
        WebDriverWait(driver, timeout).until(
            lambda current: (
                blocked_search_page(current)
                or current.find_elements("css selector", "div.MjjYud h3, div.g h3")
            )
        )
    except TimeoutException:
        if verbose:
            print("[-] No organic result entries appeared before the timeout")
        raise
    blocked_marker = blocked_search_page(driver)
    if blocked_marker:
        return [], blocked_marker
    if resolution_cache is None:
        resolution_cache = getattr(driver, "_google_result_url_cache", None)
    rows = extract_organic_results(
        driver, limit, verbose=verbose,
        resolution_timeout=min(3.0, max(0.5, timeout)),
        resolution_cache=resolution_cache,
    )
    for row in rows:
        row.update({"source": "google_search", "source_query": query})
    return rows, ""


def search_query(
    driver, query, limit, timeout, verbose=False, start=0,
    resolution_cache=None,
):
    driver.set_page_load_timeout(timeout)
    url = "https://www.google.com/search?q=" + quote_plus(query)
    if start:
        url += f"&start={start}"
    driver.get(url)
    return read_current_search_results(
        driver,
        query,
        limit,
        timeout,
        verbose=verbose,
        resolution_cache=resolution_cache,
    )


def has_next_search_page(driver):
    """Return whether rendered Search controls advertise another result page."""
    try:
        return bool(driver.find_elements(
            "css selector",
            "a#pnnext, a[aria-label='Next page'], a[aria-label='Next']",
        ))
    except Exception:
        return False


def search_result_identity(row: dict) -> str:
    """Return stable in-run result identity; v8 stores only its SHA-256."""
    url = row.get("source_url") or row.get("website")
    if str(url or "").strip():
        return f"url:{str(url).strip()}"
    return "result:" + canonical_json({
        "name": row.get("company_name") or row.get("title") or row.get("name") or "",
        "source_query": row.get("source_query") or "",
    })


def wait_for_manual_verification(
    driver,
    query,
    limit,
    timeout,
    output_path,
    discoveries,
    verbose=False,
    input_function=None,
    checkpoint_function=None,
    result_reader=None,
    deadline_checker=None,
    deadline_remaining=None,
):
    """Wait for explicit confirmation while a person clears verification."""
    supplied_input_function = input_function
    input_function = input_function or input
    checkpoint_function = checkpoint_function or (
        lambda: atomic_write_discoveries(output_path, discoveries)
    )
    result_reader = result_reader or read_current_search_results
    deadline_checker = deadline_checker or (lambda: None)
    deadline_checker()
    checkpoint_function()
    print("[!] Google verification required.")
    print("[!] Solve the CAPTCHA / verification manually in the Chrome window.")
    print("[!] When normal Google Search results are visible again, return here and press ENTER.")
    print("[!] Type q then ENTER to abort safely.")

    while True:
        deadline_checker()
        try:
            prompt = "Press ENTER to continue, or q to quit: "
            choice = (
                _read_console_input_before_deadline(prompt, deadline_remaining())
                if supplied_input_function is None and deadline_remaining is not None
                else input_function(prompt)
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n[!] Manual verification aborted; saved current progress.")
            checkpoint_function()
            return [], True

        if choice == "q":
            checkpoint_function()
            print("[!] Discovery stopped safely; saved current progress.")
            return [], True
        if choice:
            print("[!] Enter q to quit, or press ENTER after completing verification.")
            continue

        deadline_checker()
        blocked_marker = blocked_search_page(driver)
        if blocked_marker:
            checkpoint_function()
            print(f"[!] Google verification is still present ({blocked_marker}).")
            continue

        rows, blocked_marker = result_reader(
            driver,
            query,
            limit,
            timeout,
            verbose=verbose,
        )
        deadline_checker()
        if blocked_marker:
            checkpoint_function()
            print(f"[!] Google verification is still present ({blocked_marker}).")
            continue
        print("[+] Google verification cleared; resuming the current query.")
        return rows, False


def discover_companies(
    query_file=DEFAULT_QUERY_FILE,
    output_path=DEFAULT_OUTPUT,
    limit=20,
    delay=3,
    timeout=15,
    windowed=False,
    verbose=False,
    driver_factory=None,
    input_function=None,
    rebuild=False,
    incremental=False,
    shadow_observer=None,
    authoritative_session=None,
    acceptance_budget=None,
    max_new_per_query=None,
    query_plan: CompanySearchQueryPlan | None = None,
    browser_config: SearchBrowserConfig | None = None,
    max_pages_per_query=None,
    max_runtime_seconds=300,
    monotonic_clock=monotonic,
    sleep_function=sleep,
    defer_resolution_for_verification=False,
):
    """Run all queries, merge unique domains, and checkpoint after each query."""
    query_file = Path(query_file)
    output_path = Path(output_path)
    query_plan = query_plan or load_company_search_query_plan(query_file)
    queries = list(query_plan.queries)
    authoritative = authoritative_session is not None
    effective_max_pages = (
        max_pages_per_query
        if max_pages_per_query is not None
        else max(10, limit or 0)
    )
    if (
        isinstance(effective_max_pages, bool)
        or not isinstance(effective_max_pages, int)
        or effective_max_pages < 1
    ):
        raise ValueError("max_pages_per_query must be at least one")
    if (
        isinstance(max_runtime_seconds, bool)
        or not isinstance(max_runtime_seconds, int)
        or max_runtime_seconds < 1
    ):
        raise ValueError("max_runtime_seconds must be a positive integer")
    runtime_deadline = monotonic_clock() + max_runtime_seconds

    def check_runtime_deadline() -> None:
        if monotonic_clock() >= runtime_deadline:
            raise SearchRuntimeDeadlineExceeded(
                f"Search runtime limit of {max_runtime_seconds} seconds exhausted"
            )

    def remaining_runtime() -> float:
        check_runtime_deadline()
        return runtime_deadline - monotonic_clock()
    classifier_version = (
        authoritative_session.provider_authorization.classifier_version
        if authoritative else None
    )
    discoveries = (
        [] if authoritative or rebuild
        else merge_discoveries(read_discoveries(output_path), [])
    )
    known_companies = (
        KnownCompanies.from_directory(output_path.parent)
        if incremental and not authoritative else None
    )
    overall = {
        "queries": 0, "inspected": 0, "known": 0, "same_run": 0,
        "new": 0, "updated": 0, "branch": 0, "ambiguous": 0,
        "quarantined": 0, "limit": 0, "query_limit": 0,
    }
    query_results: list[SearchQueryResult] = []
    if not queries or limit == 0:
        if not authoritative:
            atomic_write_discoveries(output_path, discoveries)
            return discoveries
        return SearchDiscoveryResult(discoveries, tuple(query_results))
    scheduled_queries = list(enumerate(queries))
    if authoritative:
        if authoritative_session.budget_snapshot().exhausted:
            return SearchDiscoveryResult(discoveries, tuple(query_results))
        durable_statuses = authoritative_session.query_status_snapshot()
        scheduled_queries = [
            (query_index, query)
            for query_index, query in scheduled_queries
            if durable_statuses[query_index] not in {"COMPLETED", "NO_RESULTS"}
        ]
        if not scheduled_queries:
            return SearchDiscoveryResult(discoveries, tuple(query_results))
    if driver_factory is not None:
        browser = SearchBrowserSession.for_injected_driver(
            windowed=windowed,
            driver_factory=driver_factory,
            deadline_checker=check_runtime_deadline,
        )
    else:
        browser = SearchBrowserSession(
            config_with_windowed(browser_config, windowed=windowed),
            deadline_checker=check_runtime_deadline,
        )
    driver = None
    live_stop: SearchDiscoveryExecutionError | None = None
    resolution_cache = {}
    try:
        try:
            browser.__enter__()
            driver = browser.driver
        except Exception as error:
            if authoritative:
                raise
            raise SearchDiscoveryExecutionError(
                (
                    SearchTerminationReason.BROWSER_UNAVAILABLE
                    if isinstance(error, SearchBrowserError)
                    else SearchTerminationReason.FATAL_FAILURE
                ),
                discoveries,
                exit_code=(3 if isinstance(error, SearchBrowserError) else 1),
                error_type=type(error).__name__,
            ) from error
        try:
            driver._google_result_url_cache = resolution_cache
            driver._official_site_classification_enabled = (
                authoritative
                and classifier_version == DISCOVERY_CLASSIFIER_VERSION
            )
        except Exception:
            pass
        for scheduled_index, (query_index, query) in enumerate(scheduled_queries):
            if authoritative:
                authoritative_session.assert_heartbeat_healthy()
                authoritative_session.start_query(query_index)
            if verbose:
                print(f"[+] Searching: {query}")
            propagating_failure = False
            query_outcome = None
            query_error_type = None
            durable_result_identities: set[str] = set()
            try:
                check_runtime_deadline()
                query_stats = {
                    "inspected": 0, "known": 0, "same_run": 0, "new": 0,
                    "updated": 0, "branch": 0, "ambiguous": 0,
                    "quarantined": 0, "limit": 0, "query_limit": 0,
                    "review": 0, "rejected": 0,
                }
                page_start = 0
                page_attempts = 0
                inspection_limit = (
                    max(100, limit * 10) if incremental or authoritative else limit
                )
                should_stop_all = False
                should_stop_query = False
                while (
                    query_stats["inspected"] < inspection_limit
                    and (not incremental or page_attempts * 10 < inspection_limit)
                    and page_attempts < effective_max_pages
                ):
                    check_runtime_deadline()
                    page_attempts += 1
                    page_limit = (
                        min(10, inspection_limit - query_stats["inspected"])
                        if incremental or authoritative else limit
                    )
                    page_timeout = min(timeout, remaining_runtime())
                    rows, blocked_marker = search_query(
                        driver, query, page_limit,
                        page_timeout, verbose=verbose, start=page_start,
                    )
                    check_runtime_deadline()
                    if blocked_marker:
                        if not authoritative:
                            atomic_write_discoveries(output_path, discoveries)
                        if not windowed:
                            print(
                                "[!] Google verification detected; manual verification "
                                "requires --windowed. Saved progress and stopped safely."
                            )
                            if authoritative:
                                query_outcome = SearchQueryOutcome.VERIFICATION_ABORTED
                            else:
                                live_stop = SearchDiscoveryExecutionError(
                                    SearchTerminationReason.VERIFICATION_ABORTED,
                                    discoveries,
                                    exit_code=2,
                                )
                            should_stop_all = True
                            break
                        rows, should_stop = wait_for_manual_verification(
                            driver, query, page_limit, page_timeout,
                            output_path, discoveries, verbose=verbose,
                            input_function=input_function,
                            checkpoint_function=(
                                (lambda: None) if authoritative else None
                            ),
                            deadline_checker=check_runtime_deadline,
                            deadline_remaining=remaining_runtime,
                        )
                        if should_stop:
                            if authoritative:
                                query_outcome = SearchQueryOutcome.CONSENT_ABORTED
                            else:
                                live_stop = SearchDiscoveryExecutionError(
                                    SearchTerminationReason.CONSENT_ABORTED,
                                    discoveries,
                                    exit_code=2,
                                )
                            should_stop_all = True
                            break

                    if authoritative:
                        page_identities = [search_result_identity(row) for row in rows]
                        authoritative_session.record_discovered_results(
                            query_index, page_identities,
                        )
                        durable_result_identities.update(page_identities)
                        if not rows:
                            if has_next_search_page(driver):
                                page_start += 10
                                continue
                            break
                        for row in rows:
                            check_runtime_deadline()
                            if query_stats["inspected"] >= inspection_limit:
                                break
                            query_stats["inspected"] += 1
                            result_identity = search_result_identity(row)
                            if classifier_version == DISCOVERY_CLASSIFIER_VERSION:
                                classification = classify_official_site(row)
                                authoritative_session.record_result_classification(
                                    query_index, result_identity, classification,
                                )
                                if (
                                    classification.decision is OfficialSiteDecision.REVIEW
                                    or (
                                        defer_resolution_for_verification
                                        and classification.decision is OfficialSiteDecision.ACCEPT
                                    )
                                ):
                                    authoritative_session.record_result_outcome(
                                        query_index,
                                        result_identity,
                                        inspected=True,
                                        outcome="REVIEW",
                                        rejection_reason=";".join(
                                            classification.reason_codes
                                        ),
                                    )
                                    query_stats["review"] += 1
                                    continue
                                if classification.decision is OfficialSiteDecision.REJECT:
                                    authoritative_session.record_result_outcome(
                                        query_index,
                                        result_identity,
                                        inspected=True,
                                        outcome="REJECTED",
                                        rejection_reason=";".join(
                                            classification.reason_codes
                                        ),
                                    )
                                    query_stats["rejected"] += 1
                                    continue
                            elif classifier_version != LEGACY_DISCOVERY_CLASSIFIER_VERSION:
                                raise RuntimeError(
                                    "Unsupported persisted Search classifier version"
                                )
                            authoritative_session.record_result_outcome(
                                query_index, result_identity, inspected=True,
                            )
                            observation = search_observation(
                                row, query=query, observed_at=discovery_timestamp(),
                            )
                            outcome = authoritative_session.resolve(
                                observation,
                                query_index=query_index,
                            )
                            authoritative_session.record_result_outcome(
                                query_index,
                                result_identity,
                                inspected=True,
                                outcome=outcome.outcome,
                            )
                            query_stats[outcome.outcome] += 1
                            if outcome.outcome == "new":
                                normalizer = (
                                    normalize_classified_discovery
                                    if classifier_version == DISCOVERY_CLASSIFIER_VERSION
                                    else normalize_discovery
                                )
                                normalized = normalizer({
                                    **dict(row), "added_at": observation.observed_at,
                                })
                                if normalized is not None:
                                    discoveries.append(normalized)
                            if outcome.outcome == "limit":
                                should_stop_all = True
                                break
                            if outcome.outcome == "query_limit":
                                should_stop_query = True
                                break
                            if outcome.outcome == "new":
                                if authoritative_session.budget_snapshot().exhausted:
                                    should_stop_all = True
                                    break
                                if (
                                    authoritative_session.max_new_per_query is not None
                                    and authoritative_session.query_budget_snapshot(
                                        query_index
                                    ).exhausted
                                ):
                                    should_stop_query = True
                                    break
                        if should_stop_all:
                            break
                        if should_stop_query:
                            break
                        if (
                            len(rows) < min(10, inspection_limit)
                            and not has_next_search_page(driver)
                        ):
                            break
                        page_start += 10
                        continue

                    if not incremental:
                        if shadow_observer is not None:
                            for row in rows:
                                try:
                                    shadow_observer.observe(
                                        dict(row), duplicate_kind="", query=query,
                                    )
                                except BaseException:
                                    pass
                        discoveries = merge_accepted_discoveries(discoveries, rows)
                        atomic_write_discoveries(output_path, discoveries)
                        query_stats["inspected"] += len(rows)
                        query_stats["new"] += len(rows)
                        break

                    if not rows:
                        if has_next_search_page(driver):
                            page_start += 10
                            continue
                        break
                    for row in rows:
                        check_runtime_deadline()
                        if query_stats["inspected"] >= inspection_limit:
                            break
                        query_stats["inspected"] += 1
                        duplicate_kind = known_companies.duplicate_kind(row)
                        if duplicate_kind:
                            if shadow_observer is not None:
                                try:
                                    shadow_observer.observe(
                                        dict(row), duplicate_kind=duplicate_kind,
                                        query=query,
                                    )
                                except BaseException:
                                    pass
                            query_stats[duplicate_kind] += 1
                            continue
                        if query_stats["new"] >= limit:
                            break
                        accepted_row = dict(row)
                        accepted_row["added_at"] = discovery_timestamp()
                        updated = merge_discoveries(discoveries, [accepted_row])
                        if len(updated) == len(discoveries):
                            if shadow_observer is not None:
                                try:
                                    shadow_observer.observe(
                                        dict(row), duplicate_kind="same_run",
                                        query=query,
                                    )
                                except BaseException:
                                    pass
                            query_stats["same_run"] += 1
                            known_companies.add(row)
                            continue
                        # Checkpoint every accepted company. Only after the
                        # atomic replace succeeds does it become known in memory.
                        atomic_write_discoveries(output_path, updated)
                        discoveries = updated
                        known_companies.add(row)
                        if shadow_observer is not None:
                            try:
                                shadow_observer.observe(
                                    dict(row), duplicate_kind="", query=query,
                                    observed_at=accepted_row["added_at"],
                                )
                            except BaseException:
                                pass
                        query_stats["new"] += 1
                    if query_stats["new"] >= limit:
                        break
                    if len(rows) < min(10, inspection_limit) and not has_next_search_page(driver):
                        break
                    page_start += 10

                if incremental or authoritative:
                    overall["queries"] += 1
                    for key in overall:
                        if key != "queries":
                            overall[key] += query_stats.get(key, 0)
                    if incremental:
                        print(f"Query: {query}")
                        print(f"Inspected results: {query_stats['inspected']}")
                        print(f"Already known skipped: {query_stats['known']}")
                        print(f"Same-run duplicates skipped: {query_stats['same_run']}")
                        print(f"New companies added: {query_stats['new']}")
                if authoritative:
                    if query_outcome is None:
                        query_outcome = (
                            SearchQueryOutcome.COMPLETED
                            if durable_result_identities
                            else SearchQueryOutcome.NO_RESULTS
                        )
                    authoritative_session.finish_query(
                        query_index, query_outcome.value,
                    )
                    query_results.append(SearchQueryResult(
                        query_index=query_index,
                        query_text=query,
                        outcome=query_outcome,
                        results_discovered=len(durable_result_identities),
                        results_inspected=query_stats["inspected"],
                        new_companies=query_stats["new"],
                        error_type=query_error_type,
                    ))
                if should_stop_all:
                    break
                if verbose:
                    print(f"[+] Stored {len(discoveries)} unique company domains")
            except RegistryUnavailableError:
                propagating_failure = True
                if authoritative:
                    try:
                        authoritative_session.finish_query(
                            query_index, SearchQueryOutcome.FAILED.value,
                        )
                    except BaseException:
                        pass
                raise
            except Exception as error:
                if not authoritative:
                    if isinstance(error, SearchRuntimeDeadlineExceeded):
                        raise SearchDiscoveryExecutionError(
                            SearchTerminationReason.SEARCH_TIMEOUT,
                            discoveries,
                            exit_code=3,
                            error_type=type(error).__name__,
                        ) from error
                    raise SearchDiscoveryExecutionError(
                        SearchTerminationReason.FATAL_FAILURE,
                        discoveries,
                        exit_code=1,
                        error_type=type(error).__name__,
                    ) from error
                else:
                    query_outcome = classify_query_exception(error)
                    query_error_type = type(error).__name__
                    authoritative_session.finish_query(
                        query_index, query_outcome.value,
                    )
                    query_results.append(SearchQueryResult(
                        query_index=query_index,
                        query_text=query,
                        outcome=query_outcome,
                        results_discovered=len(durable_result_identities),
                        results_inspected=query_stats["inspected"],
                        new_companies=query_stats["new"],
                        error_type=query_error_type,
                    ))
                    should_stop_all = True
            except BaseException as error:
                propagating_failure = True
                if authoritative:
                    query_outcome = classify_query_exception(error)
                    try:
                        authoritative_session.finish_query(
                            query_index, query_outcome.value,
                        )
                    except BaseException:
                        pass
                raise
            finally:
                if authoritative and not propagating_failure:
                    authoritative_session.assert_heartbeat_healthy()
            if should_stop_all:
                break
            if scheduled_index + 1 < len(scheduled_queries) and delay:
                remaining = runtime_deadline - monotonic_clock()
                if remaining <= 0:
                    check_runtime_deadline()
                sleep_function(min(delay, remaining))
                check_runtime_deadline()
    finally:
        browser.__exit__(*sys.exc_info())
    if incremental:
        print("Overall:")
        print(f"Queries processed: {overall['queries']}")
        print(f"Results inspected: {overall['inspected']}")
        print(f"Known duplicates skipped: {overall['known']}")
        print(f"Same-run duplicates skipped: {overall['same_run']}")
        print(f"New companies added: {overall['new']}")
    if authoritative:
        return SearchDiscoveryResult(discoveries, tuple(query_results))
    if live_stop is not None:
        raise live_stop
    return discoveries


def run_search_discovery(
    *,
    discovery_mode="legacy",
    company_registry_shadow=False,
    registry_database=None,
    registry_run_id=None,
    registry_resume_run_id=None,
    provider_authorization_document=None,
    website_verification_run_id=None,
    website_verification_authorization_document=None,
    website_verification_max_candidates=None,
    website_verification_fetcher=None,
    website_verification_target_country="Tunisia",
    website_verification_target_city="",
    pause_before_website_verification=False,
    authoritative_export_directory=DEFAULT_AUTHORITATIVE_SEARCH_EXPORT_DIRECTORY,
    shadow_database=DEFAULT_SHADOW_DATABASE,
    shadow_report_directory=DEFAULT_REPORT_DIRECTORY,
    **discovery_options,
):
    """Select one Search authority mode and finalize its owned resources."""
    mode = parse_discovery_mode(discovery_mode)
    if company_registry_shadow:
        if mode not in {DiscoveryMode.LEGACY, DiscoveryMode.SHADOW}:
            raise ValueError("passive shadow and authoritative modes are mutually exclusive")
        mode = DiscoveryMode.SHADOW
    if mode.is_authoritative and registry_database is None:
        raise ValueError("authoritative modes require --registry-database")
    if registry_run_id is not None and registry_resume_run_id is not None:
        raise ValueError(
            "registry_run_id and registry_resume_run_id are mutually exclusive"
        )

    query_file = discovery_options.get("query_file", DEFAULT_QUERY_FILE)
    load_company_search_query_plan(query_file)
    if mode.is_authoritative and not (registry_resume_run_id or registry_run_id):
        raise ValueError(
            "authorized Search requires an explicit --registry-run-id or "
            "--registry-resume-run-id"
        )

    schema_version = None
    website_verification_policy = None
    expected_classifier_version = DISCOVERY_CLASSIFIER_VERSION
    if mode.is_authoritative:
        try:
            connection = open_registry_readonly(registry_database)
            try:
                schema_version = int(connection.execute(
                    "PRAGMA user_version"
                ).fetchone()[0])
                if registry_resume_run_id:
                    metadata = connection.execute(
                        "SELECT classifier_version, configuration_json "
                        "FROM discovery_run_metadata WHERE run_id=?",
                        (registry_resume_run_id,),
                    ).fetchone()
                    if metadata is None:
                        raise ValueError(
                            "resumed Search run has no persisted classifier identity"
                        )
                    expected_classifier_version = metadata["classifier_version"]
                    persisted_configuration = json.loads(
                        metadata["configuration_json"]
                    )
                    website_verification_policy = persisted_configuration.get(
                        "website_verification_policy"
                    )
                elif schema_version >= 11:
                    website_verification_policy = WEBSITE_VERIFICATION_POLICY_REQUIRED
            finally:
                connection.close()
        except (OSError, RuntimeError) as error:
            raise RegistryUnavailableError(
                "Authoritative Search registry preflight failed closed: "
                f"{type(error).__name__}: {error}"
            ) from error
        if (
            pause_before_website_verification
            and website_verification_policy != WEBSITE_VERIFICATION_POLICY_REQUIRED
        ):
            raise ValueError(
                "website verification discovery pause requires a fresh schema-v11 run"
            )
        if website_verification_policy == WEBSITE_VERIFICATION_POLICY_REQUIRED:
            if pause_before_website_verification:
                if registry_resume_run_id:
                    raise ValueError(
                        "website verification discovery pause is only valid for a fresh run"
                    )
                if any((
                    website_verification_run_id,
                    website_verification_authorization_document,
                    website_verification_max_candidates,
                )):
                    raise ValueError(
                        "website verification discovery pause must not include authorization scope"
                    )
            else:
                if not all((
                    website_verification_run_id,
                    website_verification_authorization_document,
                    website_verification_max_candidates,
                )):
                    raise RuntimeError(
                        "website-verification policy requires exact verification scope"
                    )
                if (
                    isinstance(website_verification_max_candidates, bool)
                    or not isinstance(website_verification_max_candidates, int)
                    or website_verification_max_candidates < 1
                ):
                    raise ValueError(
                        "website verification maximum candidates must be >= 1"
                    )

    configuration = build_search_run_configuration(
        query_file,
        discovery_mode=mode,
        new_company_limit=discovery_options.get("limit", 20),
        max_new_per_query=discovery_options.get("max_new_per_query"),
        maximum_pages_per_query=discovery_options.get("max_pages_per_query"),
        maximum_runtime_seconds=discovery_options.get("max_runtime_seconds", 300),
        query_delay_seconds=discovery_options.get("delay", 3),
        result_timeout_seconds=discovery_options.get("timeout", 15),
        windowed=discovery_options.get("windowed", False),
        incremental=discovery_options.get("incremental", False),
        rebuild=discovery_options.get("rebuild", False),
        website_verification_policy=website_verification_policy,
    )
    discovery_options["query_plan"] = configuration.query_plan

    session = None
    shadow = None
    if mode.is_authoritative:
        effective_run_id = registry_resume_run_id or registry_run_id
        if not effective_run_id:
            raise ValueError(
                "authorized Search requires an explicit --registry-run-id or "
                "--registry-resume-run-id"
            )
        authorization = validate_provider_authorization_document(
            provider_authorization_document,
            configuration=configuration,
            run_id=effective_run_id,
            event_type=("RESUME" if registry_resume_run_id else "START"),
            expected_classifier_version=expected_classifier_version,
        )
        session = AuthoritativeSearchSession(
            registry_database,
            authoritative_export_directory,
            mode=mode,
            run_id=registry_run_id,
            resume_run_id=registry_resume_run_id,
            run_configuration_hash=configuration.configuration_sha256,
            queries=configuration.query_plan.queries,
            new_company_limit=configuration.new_company_limit,
            max_new_per_query=configuration.max_new_per_query,
            run_configuration=configuration.canonical_payload,
            provider_authorization=authorization,
        )
    else:
        from company_registry.shadow import open_shadow_observer
        shadow = open_shadow_observer(
            mode is DiscoveryMode.SHADOW,
            source_system="GOOGLE_SEARCH",
            database=Path(shadow_database),
            report_directory=Path(shadow_report_directory),
        )
    try:
        if session is not None:
            session.start_heartbeat()
        if session is not None:
            verification_required = (
                website_verification_policy
                == WEBSITE_VERIFICATION_POLICY_REQUIRED
            )
            discovery_options["defer_resolution_for_verification"] = verification_required
        discovery_result = discover_companies(
            shadow_observer=shadow,
            authoritative_session=session,
            **discovery_options,
        )
        run_outcome = None
        if session is not None:
            if not isinstance(discovery_result, SearchDiscoveryResult):
                raise RuntimeError("Authoritative Search returned an untyped result")
            discoveries = discovery_result.discoveries
            query_results = discovery_result.query_results
            verification_result = None
            if verification_required:
                from company_registry.website_verification_coordinator import (
                    eligible_website_verification_candidate_count,
                    fetch_website_bounded,
                    verify_search_candidates,
                )
                candidate_count = eligible_website_verification_candidate_count(
                    session.database, session.run_id,
                )
                if pause_before_website_verification and candidate_count:
                    run_outcome = session.derive_run_outcome()
                    if not run_outcome.is_successful:
                        raise SearchDiscoveryIncompleteError(
                            discovery_result, run_outcome,
                        )
                    session.fail("INTERRUPTED")
                    return {
                        "discoveries": discoveries,
                        "authoritative_export": None,
                        "run_configuration": configuration.canonical_payload,
                        "run_configuration_hash": configuration.configuration_sha256,
                        "query_results": query_results,
                        "run_outcome": None,
                        "website_verification": None,
                        "awaiting_website_verification": True,
                        "website_verification_candidate_count": candidate_count,
                    }
                if candidate_count:
                    verification_result = verify_search_candidates(
                        session,
                        verification_run_id=website_verification_run_id,
                        authorization_document=website_verification_authorization_document,
                        maximum_candidates=website_verification_max_candidates,
                        fetcher=website_verification_fetcher or fetch_website_bounded,
                        target_country=website_verification_target_country,
                        target_city=website_verification_target_city,
                    )
                else:
                    verification_result = {
                        "accepted": 0, "review": 0, "rejected": 0,
                    }
            run_outcome = session.derive_run_outcome()
            export = session.finalize_outcome(run_outcome)
            if not run_outcome.is_successful:
                raise SearchDiscoveryIncompleteError(
                    discovery_result, run_outcome,
                )
        else:
            discoveries = discovery_result
            query_results = ()
            export = None
            verification_result = None
        return {
            "discoveries": discoveries,
            "authoritative_export": export,
            "run_configuration": configuration.canonical_payload,
            "run_configuration_hash": configuration.configuration_sha256,
            "query_results": query_results,
            "run_outcome": run_outcome,
            "website_verification": verification_result,
        }
    except BaseException as error:
        if session is not None and not session.closed:
            try:
                fatal_error = not isinstance(
                    error,
                    (
                        KeyboardInterrupt,
                        SystemExit,
                        SearchBrowserReadinessError,
                        SearchBrowserUnavailableError,
                        SearchRuntimeDeadlineExceeded,
                    ),
                )
                session.finalize_outcome(
                    session.derive_run_outcome(fatal_error=fatal_error)
                )
            except BaseException:
                pass
        raise
    finally:
        if shadow is not None:
            shadow.close()


def parse_arguments():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("-q", "--query-file", type=Path, default=DEFAULT_QUERY_FILE)
    parser.add_argument("-l", "--limit", type=int, default=20)
    parser.add_argument(
        "--max-new-per-query", type=int,
        help="Maximum newly committed companies accepted for each query",
    )
    parser.add_argument("--delay", type=float, default=3)
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--max-pages-per-query", type=int)
    parser.add_argument("--max-runtime-seconds", type=int, default=300)
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--windowed", action="store_true")
    parser.add_argument(
        "--chrome-binary", type=Path,
        default=SearchBrowserConfig().chrome_binary,
        help="Explicit existing Chrome executable for company Search",
    )
    parser.add_argument(
        "--chromedriver", type=Path,
        default=SearchBrowserConfig().chromedriver,
        help="Explicit existing ChromeDriver executable for company Search",
    )
    parser.add_argument(
        "--search-profile", type=Path,
        help=("Protected persistent Search-only profile; omitted uses one "
              "isolated temporary profile per run"),
    )
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--incremental", action="store_true",
        help="Make --limit count only new domains and continue through result pages",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Ignore existing discoveries and rebuild the output from this run",
    )
    parser.add_argument(
        "--company-registry-shadow", action="store_true",
        help="Record passive registry comparisons; CSV decisions remain authoritative",
    )
    parser.add_argument(
        "--discovery-mode", choices=[mode.value for mode in DiscoveryMode],
        default=None,
        help=("Identity authority mode: legacy (default), shadow, "
              "authoritative-canary, or authoritative"),
    )
    parser.add_argument(
        "--registry-database", type=Path,
        help=("Explicit existing schema-v9-or-newer SQLite registry for "
              "authorized company Search"),
    )
    parser.add_argument(
        "--registry-run-id",
        help="New durable Search run ID; existing IDs are rejected",
    )
    parser.add_argument(
        "--registry-resume-run-id",
        help="Explicit eligible INTERRUPTED Search run ID to resume",
    )
    parser.add_argument(
        "--provider-authorization", type=Path,
        help="Operator-approved exact-scope Google Search authorization JSON",
    )
    parser.add_argument("--website-verification-run-id")
    parser.add_argument("--website-verification-authorization", type=Path)
    parser.add_argument("--website-verification-max-candidates", type=int)
    parser.add_argument("--website-verification-target-country", default="Tunisia")
    parser.add_argument("--website-verification-target-city", default="")
    parser.add_argument(
        "--pause-before-website-verification", action="store_true",
        help=("Finish and freeze discovery, release the writer lease, and pause "
              "before any website fetch"),
    )
    parser.add_argument(
        "--authoritative-export-dir", type=Path,
        default=DEFAULT_AUTHORITATIVE_SEARCH_EXPORT_DIRECTORY,
        help="Isolated directory for SQLite-derived authoritative exports",
    )
    parser.add_argument(
        "--shadow-database", type=Path,
        default=Path("data/company_registry_shadow.db"),
    )
    parser.add_argument(
        "--shadow-report-dir", type=Path,
        default=Path("data/reports/company_registry_shadow"),
    )
    arguments = parser.parse_args()
    if arguments.limit < 0:
        parser.error("--limit must be zero or greater")
    if arguments.delay < 0:
        parser.error("--delay must be zero or greater")
    if arguments.timeout <= 0:
        parser.error("--timeout must be greater than zero")
    if arguments.max_pages_per_query is not None and arguments.max_pages_per_query < 1:
        parser.error("--max-pages-per-query must be greater than zero")
    if arguments.max_runtime_seconds < 1:
        parser.error("--max-runtime-seconds must be greater than zero")
    if arguments.search_profile is not None and not arguments.windowed:
        parser.error("--search-profile requires --windowed")
    if arguments.max_new_per_query is not None and arguments.max_new_per_query < 1:
        parser.error("--max-new-per-query must be greater than zero")
    if not arguments.query_file.is_file():
        parser.error(f"query file not found: {arguments.query_file}")
    selected = arguments.discovery_mode or "legacy"
    if arguments.company_registry_shadow:
        if arguments.discovery_mode not in (None, "shadow"):
            parser.error(
                "--company-registry-shadow cannot be combined with a non-shadow "
                "--discovery-mode"
            )
        selected = "shadow"
    arguments.discovery_mode = parse_discovery_mode(selected)
    if arguments.discovery_mode.is_authoritative and not arguments.registry_database:
        parser.error("authoritative modes require --registry-database")
    if arguments.discovery_mode.is_authoritative and not arguments.provider_authorization:
        parser.error("authoritative modes require --provider-authorization")
    if arguments.discovery_mode.is_authoritative and not (
        arguments.registry_run_id or arguments.registry_resume_run_id
    ):
        parser.error(
            "authoritative modes require an explicit --registry-run-id or "
            "--registry-resume-run-id"
        )
    if arguments.registry_run_id and arguments.registry_resume_run_id:
        parser.error(
            "--registry-run-id and --registry-resume-run-id are mutually exclusive"
        )
    return arguments


def main():
    arguments = parse_arguments()
    try:
        result = run_search_discovery(
            discovery_mode=arguments.discovery_mode,
            company_registry_shadow=arguments.company_registry_shadow,
            registry_database=arguments.registry_database,
            registry_run_id=arguments.registry_run_id,
            registry_resume_run_id=getattr(
                arguments, "registry_resume_run_id", None,
            ),
            provider_authorization_document=getattr(
                arguments, "provider_authorization", None,
            ),
            website_verification_run_id=getattr(
                arguments, "website_verification_run_id", None,
            ),
            website_verification_authorization_document=getattr(
                arguments, "website_verification_authorization", None,
            ),
            website_verification_max_candidates=getattr(
                arguments, "website_verification_max_candidates", None,
            ),
            website_verification_target_country=getattr(
                arguments, "website_verification_target_country", "Tunisia",
            ),
            website_verification_target_city=getattr(
                arguments, "website_verification_target_city", "",
            ),
            pause_before_website_verification=getattr(
                arguments, "pause_before_website_verification", False,
            ),
            authoritative_export_directory=arguments.authoritative_export_dir,
            shadow_database=arguments.shadow_database,
            shadow_report_directory=arguments.shadow_report_dir,
            query_file=arguments.query_file,
            output_path=arguments.output,
            limit=arguments.limit,
            max_new_per_query=arguments.max_new_per_query,
            delay=arguments.delay,
            timeout=arguments.timeout,
            max_pages_per_query=getattr(arguments, "max_pages_per_query", None),
            max_runtime_seconds=getattr(arguments, "max_runtime_seconds", 300),
            windowed=arguments.windowed,
            verbose=arguments.verbose,
            rebuild=arguments.rebuild,
            incremental=arguments.incremental,
            browser_config=SearchBrowserConfig(
                chrome_binary=getattr(
                    arguments, "chrome_binary", SearchBrowserConfig().chrome_binary,
                ),
                chromedriver=getattr(
                    arguments, "chromedriver", SearchBrowserConfig().chromedriver,
                ),
                windowed=arguments.windowed,
                profile_directory=getattr(arguments, "search_profile", None),
            ),
        )
    except SearchDiscoveryIncompleteError as error:
        if error.run_outcome is None:
            raise
        print(str(error), file=sys.stderr)
        return error.run_outcome.exit_code
    except SearchDiscoveryExecutionError as error:
        print(str(error), file=sys.stderr)
        return error.exit_code
    except SearchBrowserError as error:
        print(f"Google Search browser interrupted: {error}", file=sys.stderr)
        return 1 if isinstance(error, SearchBrowserCleanupError) else 3
    except SearchRuntimeDeadlineExceeded as error:
        print(f"Google Search runtime interrupted: {error}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("Authoritative Search interrupted by operator.", file=sys.stderr)
        return 130
    discoveries = result["discoveries"]
    print(f"Unique company domains: {len(discoveries)}")
    if result["authoritative_export"] is not None:
        print(f"Authoritative Search CSV: {result['authoritative_export']['csv']}")
        print(f"Manifest: {result['authoritative_export']['manifest']}")
    else:
        print(f"Output: {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
