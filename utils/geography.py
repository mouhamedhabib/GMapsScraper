"""Small deterministic geography helpers for Maps and prospecting pipelines.

The pipeline deliberately uses address and query text already collected by the
scrapers.  It does not geocode, call an external service, or infer geography
from company website content.
"""

from dataclasses import dataclass
from pathlib import Path
from re import IGNORECASE, compile, escape, sub
from unicodedata import category as unicode_category
from unicodedata import normalize as unicode_normalize


UNAVAILABLE_VALUES = {"", "n/a", "none", "not available", "null", "unknown"}
GEOGRAPHY_VALIDATION_STATUSES = (
    "MATCH", "MISMATCH", "UNKNOWN", "AMBIGUOUS", "UNDECLARED",
)
GEOGRAPHY_EVIDENCE_VERSION = "maps-geography-evidence-v1"


class QuerySpecificationError(ValueError):
    """A Maps query-file entry is malformed or duplicates another entry."""


def _normalized_query_component(value):
    """Return a stable Unicode-aware comparison form without transliteration."""
    return " ".join(unicode_normalize("NFKC", str(value or "")).split()).casefold()


def _validate_query_text(value, *, field, line_number=None, allow_empty=False):
    prefix = f"Line {line_number}: " if line_number is not None else ""
    if not value and not allow_empty:
        raise QuerySpecificationError(f"{prefix}{field} must not be empty")
    if any(unicode_category(character) == "Cc" for character in value):
        raise QuerySpecificationError(
            f"{prefix}{field} contains a prohibited control character"
        )


@dataclass(frozen=True, slots=True)
class MapsQuerySpec:
    """One exact Maps search plus optional operator-declared geography.

    ``search_text`` is the only value sent to Google Maps.  Explicit target
    values are metadata and deliberately accept arbitrary Unicode country and
    city names; they are not checked against ``COUNTRY_ALIASES``.
    """

    search_text: str
    target_city: str = ""
    target_country: str = ""
    geography_source: str = "UNDECLARED"

    @property
    def is_explicit(self):
        return self.geography_source == "EXPLICIT"

    @property
    def target_location(self):
        if self.target_city and self.target_country:
            return f"{self.target_city}, {self.target_country}"
        return self.target_country or self.target_city

    @property
    def canonical_text(self):
        """Return the durable query representation used for hashing/resume."""
        if self.is_explicit:
            return "\t".join((self.search_text, self.target_city, self.target_country))
        return self.search_text

    @property
    def canonical_key(self):
        """Return the Unicode-safe identity used for duplicate detection."""
        return tuple(_normalized_query_component(value) for value in (
            self.search_text, self.target_city, self.target_country,
        ))

# Long aliases are checked first so ``United Kingdom`` is consumed as one
# country rather than leaving a word behind that could be mistaken for a city.
COUNTRY_ALIASES = (
    ("United Kingdom", ("united kingdom", "royaume-uni", "royaume uni", "u.k.", "uk")),
    ("Switzerland", ("switzerland", "suisse")),
    ("Belgium", ("belgium", "belgique")),
    ("Tunisia", ("tunisia", "tunisie", "tn")),
    ("Ireland", ("ireland", "irlande")),
    ("Malta", ("malta",)),
    ("France", ("france",)),
    ("Canada", ("canada",)),
)

QUERY_NOISE_WORDS = {
    "agency", "agence", "business", "businesses", "company", "companies",
    "consulting", "development", "développement", "developer", "developers",
    "digital", "entreprise", "entreprises", "firm", "firms", "marketing",
    "saas", "service", "services", "software", "web",
}

# These are deliberately limited to the Tunisian markets used by the current
# query files. A known city can establish Tunisia; a four-digit number alone
# never can. Postal codes only strengthen which city occurrence is preferred.
TUNISIAN_CITIES = (
    "Ben Arous",
    "Monastir",
    "Ariana",
    "Sousse",
    "Tunis",
    "Sfax",
)
TUNISIAN_CITY_PATTERNS = tuple(
    (city, compile(rf"(?<!\w){escape(city).replace(r'\ ', r'\s+')}(?!\w)", IGNORECASE))
    for city in TUNISIAN_CITIES
)
TUNISIAN_POSTAL_CODE = compile(r"(?<!\d)\d{4}(?!\d)")


def clean_geo_value(value):
    cleaned = " ".join(str(value or "").split()).strip(" ,")
    return "" if cleaned.casefold() in UNAVAILABLE_VALUES else cleaned


def _alias_pattern(alias):
    escaped = sub(r"\\[ -]", r"[\\s-]", escape(alias))
    return compile(rf"(?<!\w){escaped}(?!\w)", IGNORECASE)


COUNTRY_PATTERNS = tuple(
    (canonical, alias, _alias_pattern(alias))
    for canonical, aliases in COUNTRY_ALIASES
    for alias in aliases
)


def normalize_country(value):
    """Return a supported canonical English country name or an empty string."""
    cleaned = clean_geo_value(value)
    for canonical, alias, _ in COUNTRY_PATTERNS:
        if cleaned.casefold().replace("-", " ") == alias.casefold().replace("-", " "):
            return canonical
    return ""


def format_location(city, country):
    city = clean_geo_value(city)
    country = normalize_country(country)
    if city and country:
        return f"{city}, {country}"
    return country or city


def _country_matches(text):
    matches = []
    for canonical, _, pattern in COUNTRY_PATTERNS:
        for match in pattern.finditer(text):
            matches.append((match.start(), match.end(), canonical))
    # Prefer the longest match at a position and suppress aliases contained in
    # it (for example, none of the short aliases can fragment a full name).
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    filtered = []
    for candidate in matches:
        if any(candidate[0] >= kept[0] and candidate[1] <= kept[1] for kept in filtered):
            continue
        filtered.append(candidate)
    return filtered


def extract_query_geography(query):
    """Extract a country and conservative preceding city from one search query."""
    query = clean_geo_value(query)
    if query.casefold().startswith(("http://", "https://")):
        return {"country": "", "city": "", "location": ""}
    matches = _country_matches(query)
    countries = {match[2] for match in matches}
    if len(countries) != 1:
        return {"country": "", "city": "", "location": ""}

    country = next(iter(countries))
    match = next(match for match in matches if match[2] == country)
    prefix = query[:match[0]].strip(" ,;:-")
    words = compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", IGNORECASE).findall(prefix)
    city = words[-1] if words and words[-1].casefold() not in QUERY_NOISE_WORDS else ""
    return {
        "country": country,
        "city": city,
        "location": format_location(city, country),
    }


def parse_maps_query_spec(line, *, line_number=None):
    """Parse one legacy or explicit Maps query-file line.

    Legacy lines contain only search text.  Explicit lines contain exactly
    ``search text<TAB>target city<TAB>target country``.  Target names are
    normalized for Unicode and whitespace but are never allowlist-validated.
    """
    raw = str(line).rstrip("\r\n")
    if not raw.strip():
        raise QuerySpecificationError(
            f"Line {line_number}: query must not be empty"
            if line_number is not None else "Query must not be empty"
        )

    if "\t" in raw:
        fields = raw.split("\t")
        prefix = f"Line {line_number}: " if line_number is not None else ""
        if len(fields) != 3:
            raise QuerySpecificationError(
                f"{prefix}explicit query specifications require exactly three "
                "tab-separated fields: search text, target city, target country"
            )
        search_text, target_city, target_country = fields
        for field_name, value in (
            ("search text", search_text),
            ("target country", target_country),
        ):
            if value != value.strip():
                raise QuerySpecificationError(
                    f"{prefix}{field_name} must not have leading or trailing whitespace"
                )
            _validate_query_text(
                value, field=field_name, line_number=line_number,
            )
        if target_city != target_city.strip():
            raise QuerySpecificationError(
                f"{prefix}target city must not have leading or trailing whitespace"
            )
        _validate_query_text(
            target_city, field="target city", line_number=line_number,
            allow_empty=True,
        )
        return MapsQuerySpec(
            search_text=search_text,
            target_city=" ".join(unicode_normalize("NFKC", target_city).split()),
            target_country=" ".join(
                unicode_normalize("NFKC", target_country).split()
            ),
            geography_source="EXPLICIT",
        )

    # Preserve historical behavior for one-column files by trimming only the
    # outer whitespace. Internal spacing remains part of the exact search.
    search_text = raw.strip()
    _validate_query_text(
        search_text, field="search text", line_number=line_number,
    )
    inferred = extract_query_geography(search_text)
    return MapsQuerySpec(
        search_text=search_text,
        target_city=inferred["city"],
        target_country=inferred["country"],
        geography_source=("LEGACY_INFERRED" if inferred["country"] else "UNDECLARED"),
    )


def load_maps_query_specs(file_name):
    """Load, validate, and de-duplicate a UTF-8 Maps query file."""
    path = Path(file_name)
    specs = []
    first_lines = {}
    with path.open("r", encoding="utf-8") as query_file:
        for line_number, line in enumerate(query_file, start=1):
            if not line.strip():
                continue
            spec = parse_maps_query_spec(line, line_number=line_number)
            first_line = first_lines.get(spec.canonical_key)
            if first_line is not None:
                raise QuerySpecificationError(
                    f"Line {line_number}: duplicate canonical query specification "
                    f"(first declared on line {first_line})"
                )
            first_lines[spec.canonical_key] = line_number
            specs.append(spec)
    return specs


def coerce_maps_query_spec(value):
    """Return a query specification for an API caller's string or spec."""
    if isinstance(value, MapsQuerySpec):
        return value
    return parse_maps_query_spec(value)


def _display_geo_value(value):
    return " ".join(unicode_normalize("NFKC", str(value or "")).split()).strip(" ,")


def _country_display(value):
    cleaned = _display_geo_value(value)
    return normalize_country(cleaned) or cleaned


def _geo_comparison_key(value, *, country=False):
    cleaned = _country_display(value) if country else _display_geo_value(value)
    return " ".join(
        sub(r"[^\w]+", " ", unicode_normalize("NFKC", cleaned).casefold()).split()
    )


def _format_observed_location(city, country):
    city = _display_geo_value(city)
    country = _country_display(country)
    if city and country:
        return f"{city}, {country}"
    return country or city


def _plausible_terminal_country(value):
    cleaned = _display_geo_value(value)
    if not cleaned or any(character.isdigit() for character in cleaned):
        return False
    words = compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", IGNORECASE).findall(cleaned)
    return 1 <= len(words) <= 5


def _clean_address_city_component(value):
    candidate = _display_geo_value(value)
    candidate = sub(r"^\s*\d[\d\s-]*\s+", "", candidate)
    candidate = sub(r"\s+[A-Z]{2,4}\s+\d{3,10}\s*$", "", candidate).strip()
    candidate = sub(r"\s+\d{3,10}\s*$", "", candidate).strip()
    if not candidate or candidate.casefold() in UNAVAILABLE_VALUES:
        return ""
    if any(character.isdigit() for character in candidate):
        return ""
    if 2 <= len(candidate) <= 3 and candidate.isupper():
        return ""
    words = candidate.split()
    return candidate if 1 <= len(words) <= 6 else ""


def _maps_address_evidence(address):
    """Extract only evidence present in a Maps address, with confidence data."""
    original = clean_geo_value(address)
    result = {
        "address": original,
        "country": "",
        "city": "",
        "country_confidence": "NONE",
        "city_confidence": "NONE",
        "source": "none",
        "conflicts": [],
    }
    if not original:
        return result

    parts = [_display_geo_value(part) for part in original.split(",")]
    parts = [part for part in parts if part]
    result["source"] = "maps_address"
    known_countries = {match[2] for match in _country_matches(original)}
    if len(known_countries) > 1:
        result["conflicts"].append("multiple_country_names_in_address")

    country_index = None
    if len(parts) >= 2 and _plausible_terminal_country(parts[-1]):
        terminal_parts = [
            part.strip() for part in compile(r"[/|]").split(parts[-1]) if part.strip()
        ]
        if len(terminal_parts) > 1 and all(
            _plausible_terminal_country(part) for part in terminal_parts
        ):
            result["conflicts"].append("multiple_terminal_country_candidates")
        else:
            result["country"] = _country_display(parts[-1])
            result["country_confidence"] = "HIGH"
            country_index = len(parts) - 1

    if country_index is not None:
        city_index = country_index - 1
        city = _clean_address_city_component(parts[city_index])
        if city:
            result["city"] = city
            # A preceding street/building component makes a differing locality
            # strong enough to prove a city conflict. A bare "district, country"
            # remains medium-confidence and cannot prove mismatch by itself.
            street_context = parts[:city_index]
            result["city_confidence"] = (
                "HIGH"
                if street_context and any(
                    any(character.isdigit() for character in part)
                    for part in street_context
                )
                else "MEDIUM"
            )
        return result

    # Preserve the existing conservative known-city fallback for Maps addresses
    # which omit a country, while retaining the address as the sole evidence.
    legacy = extract_address_geography(original)
    if legacy["country"] and legacy["city"]:
        result.update({
            "country": legacy["country"],
            "city": legacy["city"],
            "country_confidence": "MEDIUM",
            "city_confidence": "MEDIUM",
        })
    return result


def build_maps_geography_evidence(
    query_spec,
    *,
    address="",
    country="",
    city="",
):
    """Build observed-only location fields and compare them with query intent."""
    spec = coerce_maps_query_spec(query_spec)
    address_evidence = _maps_address_evidence(address)
    structured_country = _country_display(country)
    structured_city = _display_geo_value(city)
    sources = []
    if address_evidence["address"]:
        sources.append("maps_address")
    if structured_country or structured_city:
        sources.append("maps_structured_location")

    conflicts = list(address_evidence["conflicts"])
    address_country = address_evidence["country"]
    address_city = address_evidence["city"]
    if structured_country and address_country and (
        _geo_comparison_key(structured_country, country=True)
        != _geo_comparison_key(address_country, country=True)
    ):
        conflicts.append("structured_country_conflicts_with_address")
    if structured_city and address_city and (
        _geo_comparison_key(structured_city)
        != _geo_comparison_key(address_city)
    ):
        conflicts.append("structured_city_conflicts_with_address")

    observed_country = "" if any("country" in item for item in conflicts) else (
        structured_country or address_country
    )
    observed_city = "" if any("city" in item for item in conflicts) else (
        structured_city or address_city
    )
    country_confidence = (
        "HIGH" if structured_country else address_evidence["country_confidence"]
    )
    city_confidence = "HIGH" if structured_city else address_evidence["city_confidence"]
    # Preserve the operator's declared spelling in raw target metadata. Alias
    # canonicalization is comparison-only and never rewrites query intent.
    target_country = _display_geo_value(spec.target_country)
    target_city = _display_geo_value(spec.target_city)

    if spec.geography_source == "UNDECLARED" or not (target_country or target_city):
        status = "UNDECLARED"
        reason = "target_geography_not_declared"
    elif conflicts:
        status = "AMBIGUOUS"
        reason = "observed_geography_has_conflicting_evidence"
    elif target_country and not observed_country:
        status = "UNKNOWN"
        reason = "observed_country_missing"
    elif target_country and (
        _geo_comparison_key(target_country, country=True)
        != _geo_comparison_key(observed_country, country=True)
    ):
        status = "MISMATCH"
        reason = "observed_country_conflicts_with_target"
    elif target_city and not observed_city:
        status = "UNKNOWN"
        reason = "observed_city_missing"
    elif target_city and _geo_comparison_key(target_city) != _geo_comparison_key(observed_city):
        if city_confidence == "HIGH":
            status = "MISMATCH"
            reason = "observed_city_conflicts_with_target"
        else:
            status = "UNKNOWN"
            reason = "observed_locality_cannot_prove_city_conflict"
    else:
        status = "MATCH"
        reason = "all_declared_target_components_match_observed_evidence"

    original_address = address_evidence["address"]
    observed_location = original_address or _format_observed_location(
        observed_city, observed_country,
    )
    return {
        "country": observed_country,
        "city": observed_city,
        "location": observed_location,
        "query_target_country": target_country,
        "query_target_city": target_city,
        "query_target_location": spec.target_location,
        "query_geography_source": spec.geography_source,
        "observed_country": observed_country,
        "observed_city": observed_city,
        "observed_location": observed_location,
        "observed_address": original_address,
        "observed_country_confidence": country_confidence,
        "observed_city_confidence": city_confidence,
        "geography_validation": status,
        "geography_evidence_source": "+".join(sources) if sources else "none",
        "geography_validation_reason": reason,
        "geography_evidence_version": GEOGRAPHY_EVIDENCE_VERSION,
    }


def extract_queries_geography(source_queries):
    """Resolve compatible semicolon-separated queries without hiding conflicts."""
    candidates = [
        extract_query_geography(query)
        for query in str(source_queries or "").split(";")
        if clean_geo_value(query)
    ]
    countries = {candidate["country"] for candidate in candidates if candidate["country"]}
    if len(countries) != 1:
        return {"country": "", "city": "", "location": ""}
    country = next(iter(countries))
    cities = {
        candidate["city"] for candidate in candidates
        if candidate["country"] == country and candidate["city"]
    }
    city = next(iter(cities)) if len(cities) == 1 else ""
    return {"country": country, "city": city, "location": format_location(city, country)}


def extract_address_geography(address):
    """Extract conservative geography while retaining the full Maps address."""
    original = clean_geo_value(address)
    parts = [clean_geo_value(part) for part in original.split(",")]
    parts = [part for part in parts if part]
    if not parts:
        return {"country": "", "city": "", "location": ""}

    country_index = next(
        (index for index in range(len(parts) - 1, -1, -1) if normalize_country(parts[index])),
        None,
    )
    if country_index is not None:
        country = normalize_country(parts[country_index])
        city = ""
        # Region abbreviations such as QC are useful address components but are
        # not cities. Walk backward to the nearest plausible city component.
        for part in reversed(parts[:country_index]):
            candidate = sub(r"^\s*\d[\d\s-]*\s+", "", part)
            candidate = sub(r"\s+[A-Z]{2,4}\s+\d{3,6}\s*$", "", candidate).strip()
            candidate = sub(r"\s+\d{3,6}\s*$", "", candidate).strip()
            if not candidate or any(character.isdigit() for character in candidate):
                continue
            if 2 <= len(candidate) <= 3 and candidate.isupper():
                continue
            if 1 <= len(candidate.split()) <= 4:
                city = candidate
                break
        return {"country": country, "city": city, "location": original}

    tunisian_matches = []
    for part_index, part in enumerate(parts):
        has_postal_code = bool(TUNISIAN_POSTAL_CODE.search(part))
        for city, pattern in TUNISIAN_CITY_PATTERNS:
            if pattern.search(part):
                tunisian_matches.append((has_postal_code, part_index, city))
    if tunisian_matches:
        # Later address components usually represent the locality; a city and
        # postal code in the same component is stronger supporting evidence.
        _, _, city = max(tunisian_matches)
        return {"country": "Tunisia", "city": city, "location": original}

    return {"country": "", "city": "", "location": original}


def resolve_maps_geography(
    address="", source_query="", country="", city="", *, query_spec=None,
):
    """Return observed-only Maps geography plus target-validation metadata.

    ``source_query`` is retained for API compatibility and can establish target
    intent, but it is never used to populate observed fields.
    """
    if query_spec is None:
        query_spec = (
            coerce_maps_query_spec(source_query)
            if str(source_query or "").strip()
            else MapsQuerySpec(search_text="")
        )
    return build_maps_geography_evidence(
        query_spec, address=address, country=country, city=city,
    )
