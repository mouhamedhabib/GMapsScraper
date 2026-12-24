"""Pure extraction and classification of supplied company-website HTML.

This module performs no I/O.  Callers supply the retrieval outcome and HTML;
the returned evidence is bounded, provenance-bearing, and deterministic.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from hashlib import sha256
import json
import re
from typing import Iterable

from bs4 import BeautifulSoup

from company_registry.normalization import (
    canonical_json,
    normalize_address,
    normalize_domain,
    normalize_name,
)
from utils.geography import extract_address_geography, normalize_country


WEBSITE_EVIDENCE_VERSION = "website-evidence-v3"
WEBSITE_VERIFICATION_CLASSIFIER_VERSION = "website-verification-v3"
IDENTITY_HANDOFF_POLICY_VERSION = "provenance-aware-identity-v1"

_MAX_HTML = 1_000_000
_MAX_ITEMS_PER_KIND = 24
_MAX_VALUE = 500
_ORGANIZATION_TYPES = frozenset({
    "organization", "corporation", "localbusiness", "professionalservice",
    "store", "office", "branch",
})
_BRANCH_KEYS = frozenset({"suborganization", "department", "location"})
_BRANCH_MARKER = re.compile(
    r"\b(?:branch|office|agency|agence|bureau|succursale|tunisia|tunisie|tunis)\b",
    re.IGNORECASE,
)
_BRANCH_ROLE_MARKER = re.compile(
    r"\b(?:branch|office|agency|agence|bureau|succursale|implantation)\b",
    re.IGNORECASE,
)
_HEADQUARTERS_ROLE_MARKER = re.compile(
    r"\b(?:headquarters|head\s+office|hq|si[eè]ge(?:\s+social)?)\b",
    re.IGNORECASE,
)
_GENERIC_IDENTITIES = frozenset({
    "", "home", "homepage", "welcome", "official site", "site officiel",
    "contact", "about us", "accueil",
})
_TITLE_SEPARATOR = re.compile(r"\s+(?:\||[-–—:·])\s+")
_LEGAL_SUFFIXES = frozenset({
    "company", "co", "corp", "corporation", "inc", "incorporated", "llc",
    "limited", "ltd", "plc", "sa", "sarl", "sas", "spa", "group", "groupe",
})
_REASON_CODES = frozenset({
    "HTTP_ACCESS_FAILURE", "TLS_FAILURE", "TRANSPORT_FAILURE",
    "INSUFFICIENT_IDENTITY_EVIDENCE", "IDENTITY_CONFLICT", "IDENTITY_MATCH",
    "INSUFFICIENT_GEOGRAPHIC_EVIDENCE", "TARGET_GEOGRAPHY_MISMATCH",
    "TARGET_GEOGRAPHY_MATCH", "VERIFIED_TARGET_BRANCH",
    "FOREIGN_HEADQUARTERS_WITHOUT_VERIFIED_TARGET_BRANCH",
    "AMBIGUOUS_FIRST_PARTY_IDENTITY", "AMBIGUOUS_OPERATOR_IDENTITY",
    "EXPLICIT_OPERATOR_IDENTITY", "EXPLICIT_OPERATOR_IDENTITY_CONFLICT",
    "SEARCH_TITLE_IDENTITY", "BRANDED_TITLE_MATCH", "DOMAIN_BRAND_MATCH",
    "FIRST_PARTY_IDENTITY_MATCH", "STRUCTURED_ORGANIZATION_IDENTITY",
    "CANDIDATE_DOMAIN_MISMATCH",
})


class WebsiteVerificationDecision(str, Enum):
    ACCEPT = "ACCEPT"
    REVIEW = "REVIEW"
    REJECT = "REJECT"


class CandidateIdentitySource(str, Enum):
    SEARCH_RESULT_TITLE = "SEARCH_RESULT_TITLE"
    OPERATOR_PROVIDED = "OPERATOR_PROVIDED"


class CandidateIdentityAuthority(str, Enum):
    EVIDENCE_ONLY = "EVIDENCE_ONLY"
    AUTHORITATIVE = "AUTHORITATIVE"


@dataclass(frozen=True, slots=True)
class CandidateIdentity:
    """One bounded identity assertion with explicit origin and authority."""

    value: str
    source: CandidateIdentitySource
    provenance: str
    authority: CandidateIdentityAuthority

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> CandidateIdentity:
        if set(value) != {"value", "source", "provenance", "authority"}:
            raise ValueError("candidate identity fields do not match contract")
        return cls(
            value=str(value["value"]),
            source=CandidateIdentitySource(value["source"]),
            provenance=str(value["provenance"]),
            authority=CandidateIdentityAuthority(value["authority"]),
        )

    def __post_init__(self) -> None:
        value = _bounded(self.value, 300)
        provenance = _bounded(self.provenance, 300)
        if not value or not provenance:
            raise ValueError("candidate identity value and provenance must be non-empty")
        expected = {
            CandidateIdentitySource.SEARCH_RESULT_TITLE:
                CandidateIdentityAuthority.EVIDENCE_ONLY,
            CandidateIdentitySource.OPERATOR_PROVIDED:
                CandidateIdentityAuthority.AUTHORITATIVE,
        }
        if expected.get(self.source) is not self.authority:
            raise ValueError("candidate identity source and authority do not match")
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "provenance", provenance)


@dataclass(frozen=True, slots=True)
class WebsiteEvidenceItem:
    kind: str
    value: str
    source_path: str
    source_url: str
    name: str = ""
    country: str = ""
    city: str = ""


@dataclass(frozen=True, slots=True)
class WebsiteEvidence:
    evidence_version: str
    source_url: str
    normalized_domain: str
    http_status: int | None
    transport_error: str
    candidate_identities: tuple[CandidateIdentity, ...]
    identity: tuple[WebsiteEvidenceItem, ...]
    organizations: tuple[WebsiteEvidenceItem, ...]
    addresses: tuple[WebsiteEvidenceItem, ...]
    branches: tuple[WebsiteEvidenceItem, ...]
    evidence_hash: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class WebsiteVerificationClassification:
    classifier_version: str
    decision: WebsiteVerificationDecision
    reason_codes: tuple[str, ...]
    evidence_hash: str
    matched_identity: str = ""
    matched_geography: str = ""


def _bounded(value: object, limit: int = _MAX_VALUE) -> str:
    return " ".join(str(value or "").split())[:limit]


def _types(value: object) -> set[str]:
    values = value if isinstance(value, list) else [value]
    return {normalize_name(item).replace(" ", "") for item in values if item}


def _json_ld_values(soup: BeautifulSoup) -> Iterable[object]:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text(" ", strip=True)
        if not raw or len(raw) > _MAX_HTML:
            continue
        try:
            yield json.loads(raw)
        except (TypeError, ValueError):
            continue


def _walk_json(value: object, path: str = "$", branch_context: bool = False):
    if isinstance(value, list):
        for index, item in enumerate(value[:_MAX_ITEMS_PER_KIND]):
            yield from _walk_json(item, f"{path}[{index}]", branch_context)
        return
    if not isinstance(value, dict):
        return
    yield value, path, branch_context
    for key, child in value.items():
        if key.startswith("@"):
            continue
        child_branch = branch_context or normalize_name(key).replace(" ", "") in _BRANCH_KEYS
        yield from _walk_json(child, f"{path}.{key}", child_branch)


def _postal_address(value: object) -> tuple[str, str, str]:
    if isinstance(value, str):
        text = _bounded(value)
        geography = extract_address_geography(text)
        return text, geography["country"], geography["city"]
    if not isinstance(value, dict):
        return "", "", ""
    country_value = value.get("addressCountry", "")
    if isinstance(country_value, dict):
        country_value = country_value.get("name", "")
    country_raw = _bounded(country_value)
    country = normalize_country(country_raw) or country_raw
    city = _bounded(value.get("addressLocality") or value.get("addressRegion"))
    parts = [
        _bounded(value.get("streetAddress")),
        _bounded(value.get("postalCode")), city, country,
    ]
    text = _bounded(", ".join(part for part in parts if part))
    if text and not country:
        geography = extract_address_geography(text)
        country, city = geography["country"], geography["city"] or city
    return text, country, city


def _append(items: list[WebsiteEvidenceItem], item: WebsiteEvidenceItem) -> None:
    if not item.value or len(items) >= _MAX_ITEMS_PER_KIND:
        return
    key = (item.kind, normalize_name(item.value), item.source_path)
    if key not in {(old.kind, normalize_name(old.value), old.source_path) for old in items}:
        items.append(item)


def _visible_location_context(element) -> str:
    """Return bounded nearby text without merging distinct location blocks."""
    own_text = _bounded(element.get_text(" ", strip=True), 800)
    if _BRANCH_ROLE_MARKER.search(own_text) or _HEADQUARTERS_ROLE_MARKER.search(own_text):
        return own_text
    parent = element.parent
    if parent and getattr(parent, "name", "") not in {"body", "html"}:
        return _bounded(parent.get_text(" ", strip=True), 800)
    return own_text


def _visible_location_role(context: str) -> str:
    if _HEADQUARTERS_ROLE_MARKER.search(context):
        return "HEADQUARTERS"
    if _BRANCH_ROLE_MARKER.search(context):
        return "BRANCH"
    return ""


def _append_visible_address(
    addresses: list[WebsiteEvidenceItem],
    branches: list[WebsiteEvidenceItem],
    *,
    value: str,
    path: str,
    source_url: str,
    context: str,
) -> None:
    geography = extract_address_geography(value)
    if not geography["country"] and not geography["city"]:
        return
    role = _visible_location_role(context)
    address_item = WebsiteEvidenceItem(
        kind=("HEADQUARTERS_ADDRESS" if role == "HEADQUARTERS" else "VISIBLE_ADDRESS"),
        value=value, source_path=path, source_url=source_url,
        country=geography["country"], city=geography["city"],
    )
    _append(addresses, address_item)
    if role == "BRANCH":
        _append(branches, WebsiteEvidenceItem(
            kind="BRANCH", value=address_item.value,
            source_path=address_item.source_path, source_url=source_url,
            country=address_item.country, city=address_item.city,
        ))


def extract_website_evidence(
    html: str,
    *,
    source_url: str,
    http_status: int | None = 200,
    transport_error: str = "",
    candidate_identities: Iterable[CandidateIdentity] = (),
) -> WebsiteEvidence:
    """Extract bounded first-party identity and location evidence from HTML."""
    source_url = _bounded(source_url, 1200)
    error = _bounded(transport_error, 160)
    candidates = tuple(candidate_identities)
    if len(candidates) > 4 or any(not isinstance(value, CandidateIdentity) for value in candidates):
        raise ValueError("website evidence candidate identities are invalid")
    soup = BeautifulSoup(str(html or "")[:_MAX_HTML], "html.parser")
    identity: list[WebsiteEvidenceItem] = []
    organizations: list[WebsiteEvidenceItem] = []
    addresses: list[WebsiteEvidenceItem] = []
    branches: list[WebsiteEvidenceItem] = []

    def item(kind: str, value: object, path: str, **fields) -> WebsiteEvidenceItem:
        return WebsiteEvidenceItem(
            kind=kind, value=_bounded(value), source_path=path,
            source_url=source_url, **fields,
        )

    for selector, path in (
        ('meta[property="og:site_name"]', "html.head.meta[og:site_name]"),
        ('meta[name="application-name"]', "html.head.meta[application-name]"),
    ):
        element = soup.select_one(selector)
        if element:
            _append(identity, item("SITE_NAME", element.get("content"), path))
    if soup.title:
        title = _bounded(soup.title.get_text(" ", strip=True), 300)
        _append(identity, item("TITLE", title, "html.head.title"))
    heading = soup.find("h1")
    if heading:
        _append(identity, item("HEADING", heading.get_text(" ", strip=True), "html.body.h1"))

    for root_index, root in enumerate(_json_ld_values(soup)):
        for node, path, branch_context in _walk_json(root, f"jsonld[{root_index}]"):
            node_types = _types(node.get("@type"))
            if not node_types & _ORGANIZATION_TYPES:
                continue
            name = _bounded(node.get("legalName") or node.get("name"), 300)
            if name:
                organization = item("ORGANIZATION", name, f"{path}.name", name=name)
                _append(organizations, organization)
                _append(identity, item("ORGANIZATION_NAME", name, f"{path}.name"))
            address, country, city = _postal_address(node.get("address"))
            if address:
                address_item = item(
                    "POSTAL_ADDRESS", address, f"{path}.address", name=name,
                    country=_bounded(country, 100), city=_bounded(city, 100),
                )
                _append(addresses, address_item)
                explicit_branch = branch_context or "localbusiness" in node_types or bool(
                    _BRANCH_MARKER.search(name)
                )
                if explicit_branch:
                    _append(branches, WebsiteEvidenceItem(
                        kind="BRANCH", value=address_item.value,
                        source_path=address_item.source_path,
                        source_url=source_url, name=name,
                        country=address_item.country, city=address_item.city,
                    ))

    for index, element in enumerate(soup.find_all("address")[:_MAX_ITEMS_PER_KIND]):
        value = _bounded(element.get_text(" ", strip=True))
        _append_visible_address(
            addresses, branches, value=value, path=f"html.body.address[{index}]",
            source_url=source_url, context=_visible_location_context(element),
        )

    # Real company sites commonly use ordinary footer/contact blocks instead
    # of semantic address tags.  Inspect only bounded, leaf-like text blocks so
    # separate branches are not collapsed into one ambiguous page-wide value.
    visible_blocks = soup.find_all(("p", "li", "div", "section", "footer"))
    ordinary_index = 0
    for element in visible_blocks:
        if element.find_parent("address") or element.name == "address":
            continue
        if any(
            child.name in {"p", "li", "div", "section", "footer", "address"}
            and extract_address_geography(_bounded(child.get_text(" ", strip=True)))["country"]
            for child in element.find_all(recursive=False)
        ):
            continue
        value = _bounded(element.get_text(" ", strip=True))
        geography = extract_address_geography(value)
        if not geography["country"] and not geography["city"]:
            continue
        _append_visible_address(
            addresses, branches, value=value,
            path=f"html.body.visible_location[{ordinary_index}]",
            source_url=source_url, context=_visible_location_context(element),
        )
        ordinary_index += 1
        if ordinary_index >= _MAX_ITEMS_PER_KIND:
            break

    payload = {
        "evidence_version": WEBSITE_EVIDENCE_VERSION,
        "source_url": source_url,
        "normalized_domain": normalize_domain(source_url),
        "http_status": http_status,
        "transport_error": error,
        "candidate_identities": [asdict(value) for value in candidates],
        "identity": [asdict(value) for value in identity],
        "organizations": [asdict(value) for value in organizations],
        "addresses": [asdict(value) for value in addresses],
        "branches": [asdict(value) for value in branches],
    }
    return WebsiteEvidence(
        evidence_version=WEBSITE_EVIDENCE_VERSION,
        source_url=source_url,
        normalized_domain=normalize_domain(source_url),
        http_status=http_status,
        transport_error=error,
        candidate_identities=candidates,
        identity=tuple(identity), organizations=tuple(organizations),
        addresses=tuple(addresses), branches=tuple(branches),
        evidence_hash=sha256(canonical_json(payload).encode("utf-8")).hexdigest(),
    )


def _identity_key(value: object) -> str:
    words = re.findall(r"[^\W_]+", normalize_name(value), flags=re.UNICODE)
    while words and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return "".join(words)


def _identity_matches(expected: str, observed: str) -> bool:
    expected_key = _identity_key(expected)
    observed_key = _identity_key(observed)
    if not expected_key or not observed_key:
        return False
    if expected_key == observed_key:
        return True
    suffixes = ("tunisia", "tunisie", "tunis")
    return any(observed_key == expected_key + suffix for suffix in suffixes)


def _identities_compatible(first: str, second: str) -> bool:
    return _identity_matches(first, second) or _identity_matches(second, first)


def _domain_brand_key(domain: str) -> str:
    label = str(domain or "").split(".", 1)[0]
    try:
        label = label.encode("ascii").decode("idna")
    except (UnicodeError, UnicodeDecodeError):
        pass
    return _identity_key(label)


def _domain_matches_identity(domain: str, identity: str) -> bool:
    domain_key = _domain_brand_key(domain)
    identity_key = _identity_key(identity)
    return bool(domain_key and identity_key and domain_key == identity_key)


def _branded_title_matches(title: str, identity: str) -> bool:
    """Match only the full title or an explicit bounded title segment."""
    identity_key = _identity_key(identity)
    if not identity_key:
        return False
    segments = [title, *_TITLE_SEPARATOR.split(title)[:4]]
    return any(_identity_key(segment) == identity_key for segment in segments)


def _meaningful_identity_values(evidence: WebsiteEvidence) -> tuple[str, ...]:
    return tuple(
        item.value for item in evidence.identity
        if normalize_name(item.value) not in _GENERIC_IDENTITIES
        and _identity_key(item.value)
    )


def _incompatible_values(values: Iterable[str]) -> bool:
    unique: list[str] = []
    for value in values:
        if not any(_identities_compatible(value, old) for old in unique):
            unique.append(value)
    return len(unique) > 1


def _identity_classification(evidence: WebsiteEvidence):
    """Return an early classification or a corroborated identity and rules."""
    structured = tuple(item.value for item in evidence.organizations if _identity_key(item.value))
    first_party = structured or _meaningful_identity_values(evidence)
    operators = tuple(
        item.value for item in evidence.candidate_identities
        if item.source is CandidateIdentitySource.OPERATOR_PROVIDED
    )
    titles = tuple(
        item.value for item in evidence.candidate_identities
        if item.source is CandidateIdentitySource.SEARCH_RESULT_TITLE
    )

    if _incompatible_values(structured):
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW,
            ("AMBIGUOUS_FIRST_PARTY_IDENTITY",),
        )
    if _incompatible_values(operators):
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW,
            ("AMBIGUOUS_OPERATOR_IDENTITY",),
        )
    if not first_party:
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW,
            ("INSUFFICIENT_IDENTITY_EVIDENCE",),
        )

    if operators:
        operator = operators[0]
        matched = next(
            (value for value in first_party if _identities_compatible(operator, value)),
            "",
        )
        if not matched:
            return _classification(
                evidence, WebsiteVerificationDecision.REJECT,
                ("EXPLICIT_OPERATOR_IDENTITY_CONFLICT", "IDENTITY_CONFLICT"),
            )
        if not _domain_matches_identity(evidence.normalized_domain, operator):
            return _classification(
                evidence, WebsiteVerificationDecision.REVIEW,
                (
                    "EXPLICIT_OPERATOR_IDENTITY", "FIRST_PARTY_IDENTITY_MATCH",
                    "CANDIDATE_DOMAIN_MISMATCH",
                ), identity=matched,
            )
        reasons = [
            "EXPLICIT_OPERATOR_IDENTITY", "FIRST_PARTY_IDENTITY_MATCH",
            "DOMAIN_BRAND_MATCH", "IDENTITY_MATCH",
        ]
        if structured:
            reasons.insert(2, "STRUCTURED_ORGANIZATION_IDENTITY")
        return matched, tuple(reasons)

    for first_party_name in first_party:
        if not _domain_matches_identity(evidence.normalized_domain, first_party_name):
            continue
        if any(_branded_title_matches(title, first_party_name) for title in titles):
            reasons = [
                "SEARCH_TITLE_IDENTITY", "BRANDED_TITLE_MATCH",
                "FIRST_PARTY_IDENTITY_MATCH", "DOMAIN_BRAND_MATCH",
                "IDENTITY_MATCH",
            ]
            if structured:
                reasons.insert(3, "STRUCTURED_ORGANIZATION_IDENTITY")
            return first_party_name, tuple(reasons)

    domain_branded_titles = tuple(
        title for title in titles
        if any(
            _domain_brand_key(evidence.normalized_domain) == _identity_key(segment)
            for segment in [title, *_TITLE_SEPARATOR.split(title)[:4]]
        )
    )
    if domain_branded_titles and structured:
        return _classification(
            evidence, WebsiteVerificationDecision.REJECT,
            ("SEARCH_TITLE_IDENTITY", "DOMAIN_BRAND_MATCH", "IDENTITY_CONFLICT"),
        )
    return _classification(
        evidence, WebsiteVerificationDecision.REVIEW,
        ("INSUFFICIENT_IDENTITY_EVIDENCE",),
    )


def _country_key(value: object) -> str:
    return normalize_name(normalize_country(value) or value)


def _classification(
    evidence: WebsiteEvidence,
    decision: WebsiteVerificationDecision,
    reasons: tuple[str, ...],
    *,
    identity: str = "",
    geography: str = "",
) -> WebsiteVerificationClassification:
    if not reasons or any(reason not in _REASON_CODES for reason in reasons):
        raise ValueError("Website verification has invalid reason codes")
    return WebsiteVerificationClassification(
        classifier_version=WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
        decision=decision, reason_codes=reasons,
        evidence_hash=evidence.evidence_hash,
        matched_identity=identity, matched_geography=geography,
    )


def classify_website_verification(
    evidence: WebsiteEvidence,
    *,
    target_country: str = "Tunisia",
    target_city: str = "",
) -> WebsiteVerificationClassification:
    """Classify immutable extracted evidence without fetching or mutation."""
    error_key = normalize_name(evidence.transport_error)
    if "tls" in error_key or "ssl" in error_key or "certificate" in error_key:
        return _classification(evidence, WebsiteVerificationDecision.REVIEW, ("TLS_FAILURE",))
    if evidence.transport_error:
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW, ("TRANSPORT_FAILURE",),
        )
    if evidence.http_status is None or not 200 <= evidence.http_status < 300:
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW, ("HTTP_ACCESS_FAILURE",),
        )

    identity_result = _identity_classification(evidence)
    if isinstance(identity_result, WebsiteVerificationClassification):
        return identity_result
    matched_name, identity_reasons = identity_result

    target = _country_key(target_country)
    target_city_key = normalize_address(target_city)
    local_addresses = [
        value for value in evidence.addresses
        if _country_key(value.country) == target
        and (not target_city_key or normalize_address(value.city) == target_city_key)
    ]
    foreign_addresses = [
        value for value in evidence.addresses
        if value.country and _country_key(value.country) != target
    ]
    foreign_headquarters = [
        value for value in foreign_addresses if value.kind == "HEADQUARTERS_ADDRESS"
    ]
    foreign_non_headquarters = [
        value for value in foreign_addresses if value.kind != "HEADQUARTERS_ADDRESS"
    ]
    local_branches = [
        value for value in evidence.branches
        if _country_key(value.country) == target
        and (not target_city_key or normalize_address(value.city) == target_city_key)
    ]
    if not local_addresses:
        if foreign_non_headquarters:
            return _classification(
                evidence, WebsiteVerificationDecision.REJECT,
                (*identity_reasons, "TARGET_GEOGRAPHY_MISMATCH"), identity=matched_name,
            )
        if foreign_headquarters:
            return _classification(
                evidence, WebsiteVerificationDecision.REVIEW,
                (
                    *identity_reasons,
                    "FOREIGN_HEADQUARTERS_WITHOUT_VERIFIED_TARGET_BRANCH",
                ), identity=matched_name,
            )
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW,
            (*identity_reasons, "INSUFFICIENT_GEOGRAPHIC_EVIDENCE"),
            identity=matched_name,
        )
    if foreign_addresses and not local_branches:
        return _classification(
            evidence, WebsiteVerificationDecision.REVIEW,
            (
                *identity_reasons, "TARGET_GEOGRAPHY_MATCH",
                "FOREIGN_HEADQUARTERS_WITHOUT_VERIFIED_TARGET_BRANCH",
            ), identity=matched_name, geography=local_addresses[0].value,
        )

    reasons = [*identity_reasons, "TARGET_GEOGRAPHY_MATCH"]
    if foreign_addresses:
        reasons.append("VERIFIED_TARGET_BRANCH")
    return _classification(
        evidence, WebsiteVerificationDecision.ACCEPT, tuple(reasons),
        identity=matched_name, geography=local_addresses[0].value,
    )
