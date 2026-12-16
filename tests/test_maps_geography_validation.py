"""Offline Phase 2 geography evidence and validation tests."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.maps_authoritative import AuthoritativeMapsSession, maps_observation
from company_registry.query_observability import build_query_observability_report
from company_registry.storage import initialize_registry, open_registry
from utils.geography import parse_maps_query_spec, resolve_maps_geography
from utils.run_acceptance_budget import RunAcceptanceBudget


STAMP = "2026-11-02T10:00:00+00:00"


def explicit(search, city, country):
    return parse_maps_query_spec(f"{search}\t{city}\t{country}")


class GeographyValidationTests(TestCase):
    def assert_status(self, expected, spec, address="", **structured):
        result = resolve_maps_geography(
            address, spec.search_text, query_spec=spec, **structured,
        )
        self.assertEqual(result["geography_validation"], expected, result)
        return result

    def test_matching_city_country_and_original_address(self):
        address = "10 Avenue, Paris, France"
        result = self.assert_status(
            "MATCH", explicit("software Paris", "Paris", "France"), address,
        )
        self.assertEqual(result["observed_country"], "France")
        self.assertEqual(result["observed_city"], "Paris")
        self.assertEqual(result["observed_address"], address)
        self.assertEqual(result["location"], address)

    def test_country_and_reliable_city_mismatches(self):
        country = self.assert_status(
            "MISMATCH",
            explicit("software Paris", "Paris", "France"),
            "10 Main Street, Brussels, Belgium",
        )
        city = self.assert_status(
            "MISMATCH",
            explicit("software Paris", "Paris", "France"),
            "10 Main Street, Lyon, France",
        )
        self.assertEqual(
            country["geography_validation_reason"],
            "observed_country_conflicts_with_target",
        )
        self.assertEqual(
            city["geography_validation_reason"],
            "observed_city_conflicts_with_target",
        )

    def test_country_wide_search_needs_only_country(self):
        result = self.assert_status(
            "MATCH", explicit("software New Zealand", "", "New Zealand"),
            "Auckland, New Zealand",
        )
        self.assertEqual(result["query_target_city"], "")

    def test_missing_and_unparseable_addresses_are_unknown(self):
        spec = explicit("software Tokyo", "Tokyo", "Japan")
        missing = self.assert_status("UNKNOWN", spec)
        unparseable = self.assert_status("UNKNOWN", spec, "20 Example Street")
        self.assertEqual(missing["geography_evidence_source"], "none")
        self.assertEqual(unparseable["observed_address"], "20 Example Street")
        self.assertEqual(unparseable["observed_country"], "")

    def test_contradictory_structured_and_address_evidence_is_ambiguous(self):
        result = self.assert_status(
            "AMBIGUOUS",
            explicit("software Paris", "Paris", "France"),
            "10 Main Street, Brussels, Belgium",
            country="France",
            city="Paris",
        )
        self.assertEqual(result["observed_country"], "")
        self.assertEqual(result["observed_city"], "")
        self.assertEqual(
            result["geography_validation_reason"],
            "observed_geography_has_conflicting_evidence",
        )

    def test_unicode_multiword_and_translated_country_names(self):
        multiword = self.assert_status(
            "MATCH",
            explicit("software Sarajevo", "Sarajevo", "Bosnia and Herzegovina"),
            "1 Zmaja Street, Sarajevo, Bosnia and Herzegovina",
        )
        translated = self.assert_status(
            "MATCH",
            explicit("agence Bruxelles", "Bruxelles", "Belgium"),
            "1 Rue Neuve, Bruxelles, Belgique",
        )
        unicode = self.assert_status(
            "MATCH",
            explicit("software São Paulo", "São Paulo", "Brasil"),
            "10 Avenida Paulista, Sa\u0303o Paulo, Brasil",
        )
        self.assertEqual(multiword["observed_country"], "Bosnia and Herzegovina")
        self.assertEqual(translated["observed_country"], "Belgium")
        self.assertEqual(unicode["observed_city"], "São Paulo")

    def test_district_or_suburb_difference_does_not_prove_mismatch(self):
        result = self.assert_status(
            "UNKNOWN",
            explicit("software Tunis", "Tunis", "Tunisia"),
            "La Marsa, Tunisia",
        )
        self.assertEqual(result["observed_city"], "La Marsa")
        self.assertEqual(result["observed_city_confidence"], "MEDIUM")
        self.assertEqual(
            result["geography_validation_reason"],
            "observed_locality_cannot_prove_city_conflict",
        )

    def test_legacy_unrecognized_query_is_undeclared(self):
        legacy = parse_maps_query_spec("software company Tokyo Japan")
        result = self.assert_status("UNDECLARED", legacy, "Tokyo, Japan")
        self.assertEqual(result["query_geography_source"], "UNDECLARED")
        self.assertEqual(result["observed_country"], "Japan")

    def test_target_values_never_fill_observed_fields(self):
        result = self.assert_status(
            "UNKNOWN", explicit("software Tokyo", "Tokyo", "Japan"), "",
        )
        self.assertEqual(result["query_target_city"], "Tokyo")
        self.assertEqual(result["query_target_country"], "Japan")
        self.assertEqual(result["city"], "")
        self.assertEqual(result["country"], "")
        self.assertEqual(result["location"], "")


class GeographyPersistenceAndReportingTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        self.reports = self.root / "reports"
        initialize_registry(self.database)

    def test_raw_metadata_and_all_query_report_statuses(self):
        cases = (
            ("MATCH", explicit("software Paris", "Paris", "France"),
             "1 Main Street, Paris, France", {}),
            ("MISMATCH", explicit("software Paris two", "Paris", "France"),
             "2 Main Street, Brussels, Belgium", {}),
            ("UNKNOWN", explicit("software Tokyo", "Tokyo", "Japan"), "", {}),
            ("AMBIGUOUS", explicit("software Lyon", "Lyon", "France"),
             "3 Main Street, Brussels, Belgium", {"country": "France", "city": "Lyon"}),
            ("UNDECLARED", parse_maps_query_spec("software company Tokyo Japan"),
             "Tokyo, Japan", {}),
        )
        queries = [spec.canonical_text for _, spec, _, _ in cases]
        session = AuthoritativeMapsSession(
            self.database, self.exports, run_id="phase2-report",
            new_company_limit=10, max_new_per_query=2,
        )
        session.configure_queries(queries)
        budget = RunAcceptanceBudget(10)
        for index, (expected, spec, address, structured) in enumerate(cases):
            geography = resolve_maps_geography(
                address, spec.search_text, query_spec=spec, **structured,
            )
            self.assertEqual(geography["geography_validation"], expected)
            row = {
                "title": f"Phase Two Company {index}",
                "map_link": f"https://google.test/maps/place/{index}",
                "webpage": f"https://phase-two-{index}.test",
                "phone_number": f"+1-555-000-{index}",
                "address": address,
                "source_query": spec.search_text,
                **geography,
            }
            session.start_query(index)
            session.resolve(
                maps_observation(row, query=spec.search_text, observed_at=STAMP),
                budget, query_index=index,
            )
            session.finish_query(index, "COMPLETED")
        session.fail("INTERRUPTED")

        connection = open_registry(self.database)
        try:
            payloads = [
                json.loads(row[0]) for row in connection.execute(
                    "SELECT raw_payload_json FROM discovery_observations "
                    "WHERE run_id=? ORDER BY source_record_key",
                    (session.run_id,),
                )
            ]
        finally:
            connection.close()
        self.assertEqual(
            {payload["geography_validation"] for payload in payloads},
            {"MATCH", "MISMATCH", "UNKNOWN", "AMBIGUOUS", "UNDECLARED"},
        )
        self.assertTrue(all("query_target_country" in payload for payload in payloads))
        self.assertTrue(all("observed_country" in payload for payload in payloads))
        self.assertTrue(all("geography_validation_reason" in payload for payload in payloads))

        report = build_query_observability_report(
            self.database, session.run_id, self.reports,
        )
        for index, (expected, _, _, _) in enumerate(cases):
            query = report["queries"][index]
            self.assertEqual(query["geography_validation_counts"][expected], 1)
            self.assertEqual(query["geography_validation_availability"], "available")
            self.assertEqual(
                query["confirmed_geographic_matches"],
                1 if expected == "MATCH" else 0,
            )
        self.assertEqual(report["geography_validation_totals"], {
            "MATCH": 1,
            "MISMATCH": 1,
            "UNKNOWN": 1,
            "AMBIGUOUS": 1,
            "UNDECLARED": 1,
            "metadata_missing": 0,
        })
        self.assertEqual(report["queries"][0]["target_location"], "Paris, France")
        self.assertEqual(report["queries"][2]["target_country"], "Japan")

