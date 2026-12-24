"""GS02-IMP-13 offline end-to-end independent Search acceptance scenario."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.contact_evidence import (
    ContactObservation,
    complete_contact_enrichment_run,
    contact_input_cohort_digest,
    record_contact_observation,
    start_contact_enrichment_run,
)
from company_registry.contact_exports import export_contact_evidence
from company_registry.normalization import payload_hash
from company_registry.search_authoritative import (
    AuthoritativeSearchSession,
    search_observation,
)
from company_registry.search_exports import verify_search_run_publication
from company_registry.storage import initialize_registry, open_registry
from company_registry.unified_export import export_unified_leads
from tests.search_authorization_support import write_search_authorization
from utils.contact_authorization import (
    DIRECT_WEBSITE_PROVIDER,
    SUPPORTED_POLICY_REFERENCE,
    WEBSITE_CONTACT_ENRICHMENT,
    ValidatedContactAuthorization,
)
from utils.google_search_discovery import search_result_identity
from utils.official_site_classifier import classify_official_site
from utils.provider_authorization import validate_provider_authorization_document
from utils.search_run_config import build_search_run_configuration


STAMP = "2026-12-23T12:00:00+00:00"


class SearchIndependentAcceptanceTests(TestCase):
    def test_discovery_to_explicit_contact_and_combined_publication(self):
        """Exercise the independent offline path without a browser or network."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        database = root / "registry.db"
        search_exports = root / "search-exports"
        initialize_registry(database, schema_version=10)

        query_file = root / "queries.txt"
        query_file.write_text("software Tunis\n", encoding="utf-8")
        configuration = build_search_run_configuration(
            query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=1,
            max_new_per_query=1,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
        )
        authorization_path = write_search_authorization(
            root,
            query_file=query_file,
            run_id="search-acceptance",
            limit=1,
            max_new_per_query=1,
            delay=0,
        )
        authorization = validate_provider_authorization_document(
            authorization_path,
            configuration=configuration,
            run_id="search-acceptance",
            event_type="START",
        )
        session = AuthoritativeSearchSession(
            database,
            search_exports,
            run_id="search-acceptance",
            run_configuration_hash=configuration.configuration_sha256,
            run_configuration=configuration.canonical_payload,
            provider_authorization=authorization,
            queries=configuration.query_plan.queries,
            new_company_limit=1,
            max_new_per_query=1,
        )
        session.start_query(0)
        result = {"company_name": "Acme", "source_url": "https://acme.test/"}
        identity = search_result_identity(result)
        session.record_discovered_results(0, [identity])
        classification = classify_official_site(result)
        self.assertEqual(classification.decision.value, "ACCEPT")
        session.record_result_classification(0, identity, classification)
        resolution = session.resolve(
            search_observation(
                result, query="software Tunis", observed_at=STAMP,
            ),
            query_index=0,
        )
        session.record_result_outcome(
            0, identity, inspected=True, outcome=resolution.outcome,
        )
        session.finish_query(0, "COMPLETED")
        publication = session.complete()
        self.assertEqual(publication["rows"], 1)
        self.assertTrue(verify_search_run_publication(
            database, "search-acceptance", search_exports,
        ))

        company_id = publication["company_ids"][0]
        contact_configuration = {"maximum_companies": 1, "timeout_seconds": 15}
        contact_configuration_hash = payload_hash(contact_configuration)
        cohort_digest = contact_input_cohort_digest(
            "search-acceptance", [company_id],
        )
        contact_authorization = ValidatedContactAuthorization(
            authorization_id="offline-contact-acceptance",
            enrichment_run_id="contact-acceptance",
            source_discovery_run_id="search-acceptance",
            document_hash="a" * 64,
            scope_hash="b" * 64,
            approval_reference="offline-approval",
            policy_reference=SUPPORTED_POLICY_REFERENCE,
            issued_at=STAMP,
            expires_at="2026-12-24T12:00:00+00:00",
            provider=DIRECT_WEBSITE_PROVIDER,
            operation=WEBSITE_CONTACT_ENRICHMENT,
            configuration_hash=contact_configuration_hash,
            input_cohort_digest=cohort_digest,
            maximum_companies=1,
        )
        connection = open_registry(database)
        try:
            start_contact_enrichment_run(
                connection,
                enrichment_run_id="contact-acceptance",
                source_discovery_run_id="search-acceptance",
                configuration=contact_configuration,
                configuration_hash=contact_configuration_hash,
                input_cohort_digest=cohort_digest,
                authorization=contact_authorization,
                started_at=STAMP,
            )
            record_contact_observation(
                connection,
                enrichment_run_id="contact-acceptance",
                observation=ContactObservation(
                    company_id=company_id,
                    source_discovery_run_id="search-acceptance",
                    method="DIRECT_WEBSITE",
                    source_url="https://acme.test/contact",
                    contact_value="info@acme.test",
                    classification="ACCEPT",
                    reason_codes=("email-domain-matches-website",),
                    observed_at=STAMP,
                ),
            )
            complete_contact_enrichment_run(
                connection,
                "contact-acceptance",
                status="SUCCESS",
                finished_at=STAMP,
            )
            connection.commit()
        finally:
            connection.close()

        contact_export = export_contact_evidence(
            database, ["contact-acceptance"], root / "contact-export",
        )
        combined = export_unified_leads(
            database,
            ["search-acceptance"],
            root / "combined-export",
            enrichment_run_ids=["contact-acceptance"],
        )
        self.assertEqual(contact_export["rows"], 1)
        self.assertEqual(combined["rows"], 1)
        self.assertEqual(combined["enrichment_run_ids"], ["contact-acceptance"])

        connection = open_registry(database)
        try:
            run = connection.execute(
                "SELECT status, new_company_limit, max_new_per_query "
                "FROM discovery_runs WHERE run_id='search-acceptance'"
            ).fetchone()
            self.assertEqual(tuple(run), ("SUCCESS", 1, 1))
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_run_authorizations "
                "WHERE run_id='search-acceptance'"
            ).fetchone()[0], 1)
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_result_classifications "
                "WHERE run_id='search-acceptance'"
            ).fetchone()[0], 1)
        finally:
            connection.close()
