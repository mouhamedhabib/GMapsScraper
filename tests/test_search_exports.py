"""Offline GS02-IMP-10 Search publication and recovery contracts."""

from __future__ import annotations

from csv import DictReader
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from company_registry.run_lease import ActiveRunLeaseError
from company_registry.maps_authoritative import (
    AuthoritativeMapsSession,
    maps_observation,
)
from company_registry.search_authoritative import (
    AuthoritativeSearchSession,
    search_observation,
)
from company_registry.search_export_recovery import (
    SearchExportRecoveryConflictError,
    SearchExportRecoveryError,
    recover_finalizing_search_run,
    recover_terminal_search_exports,
)
from company_registry.search_exports import (
    SearchPublicationError,
    search_dataset_directory,
    verify_search_dataset,
    verify_search_run_publication,
)
from company_registry.storage import initialize_registry, migrate_schema, open_registry
from company_registry.unified_export import export_unified_leads
from tests.search_authorization_support import write_search_authorization
from utils.google_search_discovery import search_result_identity
from utils.official_site_classifier import classify_official_site
from utils.provider_authorization import validate_provider_authorization_document
from utils.search_run_config import build_search_run_configuration
from utils.run_acceptance_budget import RunAcceptanceBudget


STAMP = "2026-12-23T12:00:00+00:00"


class SearchPublicationTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database, schema_version=10)

    def session(self, run_id: str, queries=("software Tunis",), *, limit=3):
        query_file = self.root / f"{run_id}-queries.txt"
        query_file.write_text("\n".join(queries) + "\n", encoding="utf-8")
        configuration = build_search_run_configuration(
            query_file,
            discovery_mode="authoritative-canary",
            new_company_limit=limit,
            max_new_per_query=None,
            query_delay_seconds=0,
            result_timeout_seconds=15,
            windowed=False,
            incremental=False,
            rebuild=False,
        )
        authorization_path = write_search_authorization(
            self.root,
            query_file=query_file,
            run_id=run_id,
            limit=limit,
            delay=0,
        )
        authorization = validate_provider_authorization_document(
            authorization_path,
            configuration=configuration,
            run_id=run_id,
            event_type="START",
        )
        return AuthoritativeSearchSession(
            self.database,
            self.exports,
            run_id=run_id,
            run_configuration_hash=configuration.configuration_sha256,
            run_configuration=configuration.canonical_payload,
            provider_authorization=authorization,
            queries=queries,
            new_company_limit=limit,
        )

    def classified_run(self, run_id: str):
        session = self.session(run_id)
        session.start_query(0)
        rows = (
            {"company_name": "Acme", "source_url": "https://acme.test/"},
            {"company_name": "Beta Tunisia", "source_url": "https://beta.test/"},
            {
                "company_name": "Acme on LinkedIn",
                "source_url": "https://linkedin.com/company/acme",
            },
        )
        for row in rows:
            identity = search_result_identity(row)
            session.record_discovered_results(0, [identity])
            classification = classify_official_site(row)
            session.record_result_classification(0, identity, classification)
            if classification.decision.value == "ACCEPT":
                outcome = session.resolve(
                    search_observation(
                        row, query="software Tunis", observed_at=STAMP,
                    ),
                    query_index=0,
                )
                session.record_result_outcome(
                    0, identity, inspected=True, outcome=outcome.outcome,
                )
            else:
                session.record_result_outcome(
                    0,
                    identity,
                    inspected=True,
                    outcome=(
                        "REVIEW"
                        if classification.decision.value == "REVIEW"
                        else "REJECTED"
                    ),
                    rejection_reason=";".join(classification.reason_codes),
                )
        session.finish_query(0, "COMPLETED")
        return session

    def status(self, run_id: str) -> str:
        connection = open_registry(self.database)
        try:
            return connection.execute(
                "SELECT status FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()[0]
        finally:
            connection.close()

    def test_search_dataset_is_manifest_last_complete_and_sqlite_verified(self):
        session = self.classified_run("published")
        result = session.complete()

        self.assertEqual(result["format"], "search-discovery-v1")
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["review_rows"], 1)
        self.assertEqual(self.status("published"), "SUCCESS")
        dataset = search_dataset_directory(self.exports, "published")
        self.assertEqual(
            {path.name for path in dataset.iterdir()},
            {
                "accepted_companies.csv", "review_candidates.csv",
                "run_summary.json", "manifest.json",
            },
        )
        verified = verify_search_run_publication(
            self.database, "published", self.exports,
        )
        self.assertEqual(verified["company_ids"], result["company_ids"])
        with result["csv"].open(newline="", encoding="utf-8") as handle:
            accepted = list(DictReader(handle))
        with result["review_csv"].open(newline="", encoding="utf-8") as handle:
            reviews = list(DictReader(handle))
        self.assertEqual(accepted[0]["company_name"], "Acme")
        self.assertIn("INSUFFICIENT_OFFICIAL_SITE_EVIDENCE", reviews[0]["reason_codes_json"])
        summary = json.loads(result["summary"].read_text(encoding="utf-8"))
        self.assertEqual(summary["provider"], "GOOGLE_SEARCH")
        self.assertEqual(summary["classifier_version"], "official-site-v1")
        self.assertEqual(summary["queries"][0]["query_status"], "COMPLETED")
        self.assertEqual(len(summary["authorization_events"]), 1)
        manifest = json.loads(
            result["manifest"].read_text(encoding="utf-8")
        )
        self.assertEqual(
            manifest["configuration_hash"], summary["configuration_hash"],
        )
        self.assertEqual(manifest["source_provenance"], ["GOOGLE_SEARCH"])
        self.assertEqual(len(manifest["authorization_event_ids"]), 1)
        connection = open_registry(self.database)
        try:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM qualification_assessments"
            ).fetchone()[0], 0)
        finally:
            connection.close()

    def test_empty_success_publishes_required_zero_row_artifacts(self):
        session = self.session("empty")
        session.start_query(0)
        session.finish_query(0, "NO_RESULTS")
        result = session.complete()
        self.assertEqual(result["rows"], 0)
        self.assertEqual(result["review_rows"], 0)
        self.assertEqual(self.status("empty"), "SUCCESS")

    def test_resolver_review_is_exported_with_accept_classification_reasons(self):
        maps = AuthoritativeMapsSession(
            self.database, self.root / "maps-review", run_id="maps-review",
        )
        maps.resolve(
            maps_observation(
                {
                    "title": "Unrelated Entity",
                    "map_link": "https://google.test/maps/data=!4m1!1sChIJ-Review",
                    "webpage": "https://beta.test/",
                },
                query="software Tunis",
                observed_at=STAMP,
            ),
            RunAcceptanceBudget(None),
        )
        maps.fail("INTERRUPTED")

        session = self.session("resolver-review")
        session.start_query(0)
        row = {"company_name": "Beta", "source_url": "https://beta.test/"}
        identity = search_result_identity(row)
        session.record_discovered_results(0, [identity])
        classification = classify_official_site(row)
        self.assertEqual(classification.decision.value, "ACCEPT")
        session.record_result_classification(0, identity, classification)
        outcome = session.resolve(
            search_observation(row, query="software Tunis", observed_at=STAMP),
            query_index=0,
        )
        self.assertEqual(outcome.outcome, "ambiguous")
        session.record_result_outcome(
            0, identity, inspected=True, outcome=outcome.outcome,
        )
        session.finish_query(0, "COMPLETED")
        publication = session.complete()

        with publication["review_csv"].open(
            newline="", encoding="utf-8",
        ) as handle:
            review = next(DictReader(handle))
        self.assertEqual(review["decision"], "ACCEPT")
        self.assertEqual(review["result_outcome"], "REVIEW")
        self.assertIn("TITLE_DOMAIN_BRAND_MATCH", review["reason_codes_json"])

    def test_failure_injection_leaves_finalizing_and_fenced_recovery_is_idempotent(self):
        points = (
            "before_accepted_companies.csv_publish",
            "after_accepted_companies.csv_publish",
            "before_review_candidates.csv_publish",
            "after_review_candidates.csv_publish",
            "before_run_summary.json_publish",
            "after_run_summary.json_publish",
            "before_manifest_publish",
            "after_manifest_publish",
            "after_dataset_verified_before_terminal",
        )
        for index, point in enumerate(points):
            run_id = f"failure-{index}"
            session = self.classified_run(run_id)

            def fail(current, target=point):
                if current == target:
                    raise RuntimeError(f"injected {target}")

            with self.subTest(point=point):
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    session.complete(failure_injector=fail)
                self.assertEqual(self.status(run_id), "FINALIZING")
                recovered = recover_finalizing_search_run(
                    self.database, self.exports, run_id,
                )
                self.assertEqual(recovered["status"], "SUCCESS")
                self.assertEqual(self.status(run_id), "SUCCESS")
                self.assertTrue(verify_search_run_publication(
                    self.database, run_id, self.exports,
                ))

    def test_migrated_historical_finalizing_run_recovers_without_new_policy(self):
        session = self.classified_run("migrated-historical")

        def fail(point):
            if point == "before_manifest_publish":
                raise RuntimeError("historical crash")

        with self.assertRaisesRegex(RuntimeError, "historical crash"):
            session.complete(failure_injector=fail)
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        try:
            migrate_schema(connection)
        finally:
            connection.close()

        recovered = recover_finalizing_search_run(
            self.database, self.exports, "migrated-historical",
        )

        self.assertEqual(recovered["status"], "SUCCESS")
        self.assertEqual(self.status("migrated-historical"), "SUCCESS")

    def test_finalizing_recovery_derives_partial_and_protects_active_writer(self):
        session = self.session("partial", ("first", "second"))
        session.start_query(0)
        session.finish_query(0, "NO_RESULTS")
        session.start_query(1)
        session.finish_query(1, "SEARCH_TIMEOUT")

        def fail(point):
            if point == "after_dataset_verified_before_terminal":
                raise RuntimeError("crash before terminal")

        with self.assertRaisesRegex(RuntimeError, "crash"):
            session.complete(status="PARTIAL", failure_injector=fail)
        connection = open_registry(self.database)
        try:
            connection.execute(
                """UPDATE discovery_runs SET lease_owner='active-writer',
                          lease_expires_at='2999-01-01T00:00:00+00:00'
                    WHERE run_id='partial'"""
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(ActiveRunLeaseError):
            recover_finalizing_search_run(self.database, self.exports, "partial")
        connection = open_registry(self.database)
        try:
            connection.execute(
                "UPDATE discovery_runs SET lease_owner=NULL, lease_expires_at=NULL "
                "WHERE run_id='partial'"
            )
            connection.commit()
        finally:
            connection.close()
        recovered = recover_finalizing_search_run(
            self.database, self.exports, "partial",
        )
        self.assertEqual(recovered["status"], "PARTIAL")
        self.assertEqual(self.status("partial"), "PARTIAL")

    def test_terminal_recovery_preserves_status_and_refuses_conflicts(self):
        session = self.classified_run("terminal")
        session.complete()
        destination = self.root / "recovered-terminal"
        recovered = recover_terminal_search_exports(
            self.database, "terminal", destination,
        )
        self.assertEqual(recovered["publication"], "RECOVERED")
        self.assertTrue(recovered["registry_status_unchanged"])
        preserved = recover_terminal_search_exports(
            self.database, "terminal", destination,
        )
        self.assertEqual(preserved["publication"], "PRESERVED")
        self.assertEqual(self.status("terminal"), "SUCCESS")
        (destination / "accepted_companies.csv").write_text(
            "corrupt\n", encoding="utf-8",
        )
        with self.assertRaises(SearchExportRecoveryConflictError):
            recover_terminal_search_exports(
                self.database, "terminal", destination,
            )
        with self.assertRaisesRegex(
            SearchExportRecoveryError, "cannot contain the registry database",
        ):
            recover_terminal_search_exports(
                self.database, "terminal", self.root,
            )
        self.assertEqual(self.status("terminal"), "SUCCESS")

    def test_terminal_recovery_directory_publish_is_crash_safe(self):
        session = self.classified_run("terminal-crash")
        session.complete()
        before = self.root / "before-destination"

        def fail_before(point):
            if point == "before_destination_publish":
                raise RuntimeError("before destination")

        with self.assertRaisesRegex(RuntimeError, "before destination"):
            recover_terminal_search_exports(
                self.database,
                "terminal-crash",
                before,
                failure_injector=fail_before,
            )
        self.assertFalse(before.exists())

        after = self.root / "after-destination"

        def fail_after(point):
            if point == "after_destination_publish":
                raise RuntimeError("after destination")

        with self.assertRaisesRegex(RuntimeError, "after destination"):
            recover_terminal_search_exports(
                self.database,
                "terminal-crash",
                after,
                failure_injector=fail_after,
            )
        self.assertTrue(verify_search_dataset(
            self.database, "terminal-crash", after,
        ))
        preserved = recover_terminal_search_exports(
            self.database, "terminal-crash", after,
        )
        self.assertEqual(preserved["publication"], "PRESERVED")
        self.assertEqual(self.status("terminal-crash"), "SUCCESS")

    def test_hash_or_projection_corruption_is_detected(self):
        session = self.classified_run("corrupt")
        result = session.complete()
        result["summary"].write_text("{}\n", encoding="utf-8")
        with self.assertRaisesRegex(SearchPublicationError, "differs"):
            verify_search_dataset(
                self.database, "corrupt", result["directory"],
            )

    def test_successful_maps_and_search_remain_explicit_unified_inputs(self):
        search = self.classified_run("search-source")
        search.complete()
        maps = AuthoritativeMapsSession(
            self.database, self.root / "maps-exports", run_id="maps-source",
        )
        maps.resolve(
            maps_observation(
                {
                    "title": "Maps Company",
                    "map_link": "https://google.test/maps/data=!4m1!1sChIJ-Maps",
                    "webpage": "https://maps-company.test/",
                    "category": "Software company",
                },
                query="software Tunis",
                observed_at=STAMP,
            ),
            RunAcceptanceBudget(None),
        )
        maps.complete()

        unified = export_unified_leads(
            self.database,
            ("maps-source", "search-source"),
            self.root / "unified",
        )
        self.assertEqual(unified["rows"], 2)
