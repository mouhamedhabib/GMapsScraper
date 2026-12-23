"""Pure, versioned classification of company Search result evidence."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import re
import unicodedata
from urllib.parse import unquote_plus, urlsplit

from company_registry.normalization import canonical_json, normalize_domain


OFFICIAL_SITE_CLASSIFIER_VERSION = "official-site-v1"
CLASSIFICATION_EVIDENCE_POLICY = "search-result-evidence-only-v1"

_BLOCKED_DOMAINS = frozenset({
    "linkedin.com", "facebook.com", "instagram.com", "youtube.com",
    "wikipedia.org", "reddit.com", "x.com", "twitter.com",
    "doubleclick.net", "googleadservices.com", "monster.com",
    "ziprecruiter.com", "wellfound.com", "trabajo.org", "meetfrank.com",
    "reuters.com", "bloomberg.com", "forbes.com", "medium.com",
    "clutch.co", "goodfirms.co", "sortlist.com", "crunchbase.com",
    "yellowpages.com", "yelp.com", "techbehemoths.com", "elioplus.com",
    "f6s.com", "saasdatabase.net", "africashore.com", "designrush.com",
    "upwork.com",
})
_BLOCKED_DOMAIN_LABELS = frozenset({
    "optioncarriere", "indeed", "glassdoor", "jooble", "sortlist",
    "freelancer",
})
_ARTICLE_PATH_SEGMENTS = frozenset({
    "article", "articles", "blog", "blogs", "category", "companies",
    "compare", "comparison", "directory", "emploi", "jobs", "listing",
    "listings", "news", "search",
})
_ARTICLE_SLUG_MARKERS = ("quelle entreprise",)
_AGGREGATOR_TITLES = (
    re.compile(r"^top\s+\d+\b", re.IGNORECASE),
    re.compile(
        r"^top(?:\s+\d+)?\b.*\b(?:companies|firms|agencies|developers)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^best\b.*\b(?:companies|firms|agencies|developers)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\d+\b.*\bsoftware\s+companies\s+in\b", re.IGNORECASE),
    re.compile(
        r"^(?:\d+\s+)?(?:software\s+)?companies\s+in\b", re.IGNORECASE,
    ),
    re.compile(r"^freelancers?\s+in\b", re.IGNORECASE),
    re.compile(r"^jobs?\s+in\b", re.IGNORECASE),
    re.compile(r"^offres?\s+d['’]emploi\b", re.IGNORECASE),
    re.compile(r"\bhire\s+(?:a\s+|the\s+)?developers?\b", re.IGNORECASE),
    re.compile(r"^(?:the\s+)?directory\b|\bdirectory\s+of\b", re.IGNORECASE),
    re.compile(r"^list\s+of\b", re.IGNORECASE),
)
_TITLE_SEPARATOR = re.compile(r"\s+(?:\||[-–—])\s+", re.IGNORECASE)
_VERSIONED_REASON_CODES = frozenset({
    "MISSING_URL", "UNSUPPORTED_URL_SCHEME", "MALFORMED_URL",
    "OPAQUE_GOOGLE_REDIRECT", "GOOGLE_PROVIDER_URL", "DOCUMENT_RESULT",
    "BLOCKED_DOMAIN", "AGGREGATOR_TITLE", "KNOWN_ARTICLE_SLUG",
    "ARTICLE_PATH", "MISSING_TITLE", "TITLE_DOMAIN_BRAND_MATCH",
    "PLAUSIBLE_COMPANY_ORIGIN", "SEARCH_RESULT_EVIDENCE_ONLY",
    "INSUFFICIENT_OFFICIAL_SITE_EVIDENCE",
})


class OfficialSiteDecision(str, Enum):
    ACCEPT = "ACCEPT"
    REVIEW = "REVIEW"
    REJECT = "REJECT"


@dataclass(frozen=True)
class OfficialSiteClassification:
    classifier_version: str
    decision: OfficialSiteDecision
    reason_codes: tuple[str, ...]
    evidence: dict[str, object]
    evidence_hash: str


def _bounded(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _domain_matches(domain: str, blocked: str) -> bool:
    return domain == blocked or domain.endswith("." + blocked)


def _google_domain(domain: str) -> bool:
    return "google" in domain.split(".") or _domain_matches(
        domain, "googleusercontent.com",
    )


def _opaque_google_redirect(url: str, raw_url: str, error: str) -> bool:
    candidate = raw_url or url
    parsed = urlsplit(candidate if "://" in candidate else "//" + candidate)
    domain = normalize_domain(candidate)
    return bool(
        error
        and _google_domain(domain)
        and parsed.path.casefold() in {"/goto", "/url"}
    )


def _article_path(url: str) -> bool:
    path = unquote_plus(urlsplit(url).path).casefold()
    return bool({part for part in path.split("/") if part} & _ARTICLE_PATH_SEGMENTS)


def _normalized_brand(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _title_matches_domain(domain: str, title: str) -> bool:
    label = domain.split(".", 1)[0]
    try:
        label = label.encode("ascii").decode("idna")
    except (UnicodeError, UnicodeDecodeError):
        pass
    brand = _normalized_brand(label)
    title_lead = _TITLE_SEPARATOR.split(title, maxsplit=1)[0]
    return len(brand) >= 2 and brand == _normalized_brand(title_lead)


def _evidence(row: dict, domain: str) -> dict[str, object]:
    snippet = _bounded(row.get("result_snippet"), 1000)
    evidence = {
        "evidence_policy": CLASSIFICATION_EVIDENCE_POLICY,
        "title": _bounded(row.get("company_name") or row.get("title"), 300),
        "resolved_url": _bounded(
            row.get("source_url") or row.get("url") or row.get("website"), 1200,
        ),
        "raw_url": _bounded(row.get("raw_url"), 1200),
        "normalized_domain": domain[:255],
        "displayed_domain": normalize_domain(row.get("displayed_domain"))[:255],
        "resolution_error": _bounded(row.get("resolution_error"), 160),
        "snippet_sha256": sha256(snippet.encode("utf-8")).hexdigest() if snippet else "",
    }
    provenance = _bounded(row.get("candidate_provenance"), 80)
    if provenance:
        evidence["candidate_provenance"] = provenance
    return evidence


def _result(
    decision: OfficialSiteDecision,
    reasons: tuple[str, ...],
    evidence: dict[str, object],
) -> OfficialSiteClassification:
    if not reasons or any(reason not in _VERSIONED_REASON_CODES for reason in reasons):
        raise ValueError("Official-site classification has invalid reason codes")
    return OfficialSiteClassification(
        classifier_version=OFFICIAL_SITE_CLASSIFIER_VERSION,
        decision=decision,
        reason_codes=reasons,
        evidence=evidence,
        evidence_hash=sha256(canonical_json(evidence).encode("utf-8")).hexdigest(),
    )


def classify_official_site(row: dict) -> OfficialSiteClassification:
    """Classify only supplied Search-result evidence; never navigate a website."""
    title = _bounded(row.get("company_name") or row.get("title"), 300)
    url = _bounded(
        row.get("source_url") or row.get("url") or row.get("website"), 1200,
    )
    raw_url = _bounded(row.get("raw_url"), 1200)
    error = _bounded(row.get("resolution_error"), 160)
    displayed_domain_fallback = (
        _bounded(row.get("candidate_provenance"), 80)
        == "displayed-domain-fallback"
    )
    domain = normalize_domain(url)
    evidence = _evidence(row, domain)

    if not url:
        return _result(OfficialSiteDecision.REJECT, ("MISSING_URL",), evidence)
    parsed = urlsplit(url if "://" in url else "//" + url)
    if parsed.scheme and parsed.scheme.casefold() not in {"http", "https"}:
        return _result(
            OfficialSiteDecision.REJECT, ("UNSUPPORTED_URL_SCHEME",), evidence,
        )
    if not domain or "." not in domain:
        return _result(OfficialSiteDecision.REJECT, ("MALFORMED_URL",), evidence)
    if (
        not displayed_domain_fallback
        and _opaque_google_redirect(url, raw_url, error)
    ):
        return _result(
            OfficialSiteDecision.REVIEW,
            ("OPAQUE_GOOGLE_REDIRECT", "SEARCH_RESULT_EVIDENCE_ONLY"),
            evidence,
        )
    if _google_domain(domain):
        return _result(
            OfficialSiteDecision.REJECT, ("GOOGLE_PROVIDER_URL",), evidence,
        )
    if re.search(r"\.pdf(?:$|[?#])", url, re.IGNORECASE):
        return _result(OfficialSiteDecision.REJECT, ("DOCUMENT_RESULT",), evidence)
    if any(_domain_matches(domain, blocked) for blocked in _BLOCKED_DOMAINS) or any(
        label in domain.split(".")[:-1] for label in _BLOCKED_DOMAIN_LABELS
    ):
        return _result(OfficialSiteDecision.REJECT, ("BLOCKED_DOMAIN",), evidence)
    if any(pattern.search(title) for pattern in _AGGREGATOR_TITLES):
        return _result(OfficialSiteDecision.REJECT, ("AGGREGATOR_TITLE",), evidence)
    path = unquote_plus(parsed.path).casefold()
    if any(marker in path for marker in _ARTICLE_SLUG_MARKERS):
        return _result(
            OfficialSiteDecision.REJECT, ("KNOWN_ARTICLE_SLUG",), evidence,
        )
    if _article_path(url) and not _title_matches_domain(domain, title):
        return _result(OfficialSiteDecision.REJECT, ("ARTICLE_PATH",), evidence)
    if not title:
        return _result(
            OfficialSiteDecision.REVIEW,
            ("MISSING_TITLE", "SEARCH_RESULT_EVIDENCE_ONLY"),
            evidence,
        )
    if _title_matches_domain(domain, title):
        if displayed_domain_fallback:
            return _result(
                OfficialSiteDecision.REVIEW,
                (
                    "INSUFFICIENT_OFFICIAL_SITE_EVIDENCE",
                    "SEARCH_RESULT_EVIDENCE_ONLY",
                ),
                evidence,
            )
        return _result(
            OfficialSiteDecision.ACCEPT,
            (
                "TITLE_DOMAIN_BRAND_MATCH",
                "PLAUSIBLE_COMPANY_ORIGIN",
                "SEARCH_RESULT_EVIDENCE_ONLY",
            ),
            evidence,
        )
    return _result(
        OfficialSiteDecision.REVIEW,
        (
            "INSUFFICIENT_OFFICIAL_SITE_EVIDENCE",
            "SEARCH_RESULT_EVIDENCE_ONLY",
        ),
        evidence,
    )
