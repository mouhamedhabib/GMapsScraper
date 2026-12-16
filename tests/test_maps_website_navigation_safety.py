"""Offline Phase 4 website-navigation safety and resume coverage."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.maps_authoritative import (
    DEFAULT_WEBSITE_EXTENSIONS,
    AuthoritativeMapsSession,
    maps_run_configuration_hash,
    normalize_suggested_extensions,
)
from company_registry.qualification import (
    BATCH03_QUALIFICATION_POLICY,
    DEFAULT_QUALIFICATION_POLICY,
    assess_maps_company,
)
from company_registry.run_lease import RunResumeError
from company_registry.storage import initialize_registry, open_registry
from utils.google_maps_scraper import GoogleMaps
from utils.web_site_scraper import PatternScrapper


QUERIES = ["software company\tTunis\tTunisia"]


class NoWebsiteNavigationDriver:
    current_window_handle = "maps"

    def get(self, url):
        raise AssertionError(f"unexpected website navigation: {url}")


def configure_result(scraper, persisted):
    scraper.validate_result_link = lambda result, driver: (
        "36.8", "10.1", "https://google.test/maps/place/acme",
    )
    scraper.get_title = lambda driver: "Acme Software"
    scraper.get_website_link = lambda driver: "https://acme.test/"
    scraper.get_phone_number = lambda driver: "+216 71 000 000"
    scraper.get_cover_image = lambda driver: ""
    scraper.get_rating_in_card = lambda driver: "5"
    scraper.get_privacy_price = lambda driver: ""
    scraper.get_category = lambda driver: "Software company"
    scraper.get_address = lambda driver: "Tunis, Tunisia"
    scraper.get_working_hours = lambda driver: ""
    scraper.get_menu_link = lambda driver: ""
    scraper.get_related_images_list = lambda driver: ""
    scraper.get_about_description = lambda driver: {}
    scraper.reset_driver_for_next_run = lambda result, driver: None
    scraper._file_creator.create = (
        lambda list_of_dict_data: persisted.extend(list_of_dict_data)
    )


class WebsiteNavigationWorkerTests(TestCase):
    def test_default_never_instantiates_or_invokes_website_scraper(self):
        persisted = []
        with patch(
            "utils.google_maps_scraper.PatternScrapper",
            side_effect=AssertionError("website scraper instantiated"),
        ) as website_scraper:
            scraper = GoogleMaps(verbose=False, record_sink=persisted.append)
        website_scraper.assert_not_called()
        self.assertIsNone(scraper._web_pattern_scraper)
        configure_result(scraper, persisted)

        scraper._scrape_result_and_store(
            NoWebsiteNavigationDriver(), "result", QUERIES[0], [1, 1],
        )

        self.assertEqual(persisted[0]["webpage"], "https://acme.test/")
        self.assertEqual(persisted[0]["phone_number"], "+216 71 000 000")
        self.assertEqual(
            persisted[0]["website_enrichment_status"], "NOT_ATTEMPTED",
        )

    def test_explicit_opt_in_invokes_existing_bounded_workflow(self):
        fake_scraper = Mock()
        fake_scraper.find_patterns.return_value = {"site_email": "info@acme.test"}
        fake_scraper.temporary_tabs_opened = 0
        fake_scraper.temporary_tabs_closed = 0
        persisted = []
        with patch(
            "utils.google_maps_scraper.PatternScrapper", return_value=fake_scraper,
        ):
            scraper = GoogleMaps(
                verbose=False, record_sink=persisted.append,
                visit_company_websites=True,
                suggested_ext=("contact",),
            )
        configure_result(scraper, persisted)
        driver = Mock()
        scraper._scrape_result_and_store(driver, "result", QUERIES[0], [1, 1])

        fake_scraper.find_patterns.assert_called_once_with(
            driver,
            "https://acme.test/", ("contact",), "Not Available",
        )
        self.assertEqual(persisted[0]["site_email"], "info@acme.test")
        self.assertEqual(persisted[0]["website_enrichment_status"], "ATTEMPTED")

    def test_normalization_and_candidate_navigation_are_bounded(self):
        self.assertEqual(
            normalize_suggested_extensions(
                [" /Contact-Us/ ", "CONTACT", "about-us", "about"],
            ),
            ("contact", "about"),
        )
        urls = PatternScrapper.create_urls(
            "https://acme.test/", ["contact", "about"],
        )
        self.assertEqual(len(urls), 6)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all(url.startswith("https://acme.test/") for url in urls))
        for unsafe_extension in (
            "https://other.test/contact", "../contact", "contact?next=1",
        ):
            with self.subTest(unsafe_extension=unsafe_extension), self.assertRaises(
                ValueError
            ):
                normalize_suggested_extensions([unsafe_extension])


class WebsiteNavigationResumeTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database)

    def session(self, run_id="run", *, resume=False, visit=False, extensions=None):
        return AuthoritativeMapsSession(
            self.database, self.exports,
            resume_run_id=run_id if resume else None,
            run_id=None if resume else run_id,
            new_company_limit=2,
            visit_company_websites=visit,
            suggested_extensions=extensions,
        )

    def row(self, run_id="run"):
        connection = open_registry(self.database)
        try:
            return dict(connection.execute(
                "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone())
        finally:
            connection.close()

    def test_same_configuration_resumes_and_changed_mode_rejects_before_mutation(self):
        fresh = self.session(visit=False)
        fresh.configure_queries(QUERIES)
        fresh.fail("INTERRUPTED")
        before = self.row()

        changed = self.session(resume=True, visit=True)
        with self.assertRaises(RunResumeError):
            changed.configure_queries(QUERIES)
        self.assertEqual(self.row(), before)

        matching = self.session(resume=True, visit=False)
        matching.configure_queries(QUERIES)
        matching.fail("INTERRUPTED")

    def test_changed_normalized_extensions_reject_before_mutation(self):
        fresh = self.session(visit=True, extensions=("contact",))
        fresh.configure_queries(QUERIES)
        fresh.fail("INTERRUPTED")
        before = self.row()

        changed = self.session(resume=True, visit=True, extensions=("about",))
        with self.assertRaises(RunResumeError):
            changed.configure_queries(QUERIES)
        self.assertEqual(self.row(), before)

    def test_prechange_interrupted_run_requires_explicit_legacy_behavior(self):
        fresh = self.session(visit=False)
        fresh.configure_queries(QUERIES)
        fresh.fail("INTERRUPTED")
        legacy_hash = maps_run_configuration_hash(
            QUERIES,
            mode=fresh.mode,
            new_company_limit=2,
            export_directory=self.exports.resolve(),
            qualification_policy_version=DEFAULT_QUALIFICATION_POLICY.version,
        )
        connection = open_registry(self.database)
        connection.execute(
            "UPDATE discovery_runs SET run_config_hash=? WHERE run_id='run'",
            (legacy_hash,),
        )
        connection.commit()
        connection.close()
        before = self.row()

        default_off = self.session(resume=True, visit=False)
        with self.assertRaises(RunResumeError):
            default_off.configure_queries(QUERIES)
        self.assertEqual(self.row(), before)

        legacy_behavior = self.session(
            resume=True, visit=True, extensions=DEFAULT_WEBSITE_EXTENSIONS,
        )
        legacy_behavior.configure_queries(QUERIES)
        legacy_behavior.fail("INTERRUPTED")

    def test_qualification_policies_are_independent_of_navigation_mode(self):
        row = {
            "title": "Acme", "category": "Software company",
            "webpage": "https://acme.test", "phone_number": "+216 71 0",
            "address": "Tunis, Tunisia", "geography_validation": "MATCH",
        }
        legacy = assess_maps_company(row, policy=DEFAULT_QUALIFICATION_POLICY)
        batch03 = assess_maps_company(
            row, policy=BATCH03_QUALIFICATION_POLICY,
            geography_validation="MATCH", geography_validations=("MATCH",),
        )
        self.assertEqual(legacy.employment_eligibility, "ELIGIBLE")
        self.assertEqual(batch03.employment_eligibility, "ELIGIBLE")
