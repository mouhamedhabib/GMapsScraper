"""MI-01 focused offline acceptance for saved Google Search HTML imports."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from company_registry.search_exports import verify_search_run_publication
from company_registry.storage import initialize_registry, open_registry
from company_registry.website_verification_coordinator import (
    website_verification_operator_identities_digest,
)
from manual_search_import import (
    ManualSearchImportError,
    inspect_manual_search_import,
    main,
    run_manual_search_import,
)
from utils.website_verification import (
    WEBSITE_EVIDENCE_VERSION,
    WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
)
from utils.website_verification_authorization import (
    AUTHORIZATION_FORMAT_VERSION,
    SUPPORTED_POLICY_REFERENCE,
)


SEARCH_HTML = """<!doctype html><html><body>
<div class="g">
  <a href="https://acme.test/about"><h3>Acme | Custom software development in Tunisia</h3></a>
  <cite>acme.test › about</cite>
  <div class="VwiC3b">Acme software company in Tunis.</div>
</div>
<div class="g">
  <a href="https://linkedin.com/company/noise"><h3>Noise on LinkedIn</h3></a>
</div>
</body></html>"""

WEBSITE_HTML = """<!doctype html><html><head><title>Acme</title></head>
<body><address>12 Avenue de Tunis, Tunis, Tunisia</address></body></html>"""


class ManualSearchImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry-v11.db"
        initialize_registry(self.database, schema_version=11)
        self.search_html = self.root / "google-results.html"
        self.search_html.write_text(SEARCH_HTML, encoding="utf-8")
        self.website_html = self.root / "acme.html"
        self.website_html.write_text(WEBSITE_HTML, encoding="utf-8")

    def authorization(self, inspection: dict, name: str) -> Path:
        now = datetime.now(timezone.utc)
        document = {
            "authorization_id": f"wv-{name}",
            "format_version": AUTHORIZATION_FORMAT_VERSION,
            "approval_reference": "mi-01-offline-test",
            "policy_reference": SUPPORTED_POLICY_REFERENCE,
            "provider": "OFFICIAL_WEBSITE",
            "operation": "WEBSITE_VERIFICATION",
            "event_type": "START",
            "verification_run_id": inspection["verification_run_id"],
            "source_discovery_run_id": inspection["run_id"],
            "configuration_sha256": inspection[
                "verification_configuration_sha256"
            ],
            "input_cohort_sha256": inspection["input_cohort_sha256"],
            "maximum_candidates": inspection["verification_configuration"][
                "maximum_candidates"
            ],
            "evidence_version": WEBSITE_EVIDENCE_VERSION,
            "classifier_version": WEBSITE_VERIFICATION_CLASSIFIER_VERSION,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
        }
        path = self.root / f"{name}-authorization.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def execute(self, run_id: str, operator_identities=None):
        verification_run_id = f"wv-{run_id}"
        inspection = inspect_manual_search_import(
            self.search_html,
            query="software companies in Tunis",
            run_id=run_id,
            verification_run_id=verification_run_id,
            maximum_candidates=5,
            operator_identities=operator_identities,
        )
        authorization = self.authorization(inspection, run_id)
        result = run_manual_search_import(
            self.search_html,
            query="software companies in Tunis",
            run_id=run_id,
            verification_run_id=verification_run_id,
            registry_path=self.database,
            export_directory=self.root / "exports",
            website_verification_authorization=authorization,
            website_html={"https://acme.test/": self.website_html},
            maximum_candidates=5,
            operator_identities=operator_identities,
        )
        return inspection, result

    def test_offline_import_persists_deduplicates_and_publishes(self):
        inspection, first = self.execute("manual-one")

        self.assertEqual(inspection["extracted_result_count"], 2)
        self.assertEqual(inspection["classification_counts"], {
            "ACCEPT": 1, "REJECT": 1,
        })
        self.assertEqual(first["status"], "SUCCESS")
        self.assertEqual(first["website_verification"], {
            "accepted": 1, "review": 0, "rejected": 0,
        })
        self.assertEqual(first["publication"]["rows"], 1)
        self.assertTrue(first["publication"]["manifest"].is_file())
        self.assertTrue(verify_search_run_publication(
            self.database, "manual-one", self.root / "exports",
        ))

        _, second = self.execute("manual-two")
        self.assertEqual(second["status"], "SUCCESS")
        self.assertEqual(second["publication"]["rows"], 0)
        self.assertTrue(verify_search_run_publication(
            self.database, "manual-two", self.root / "exports",
        ))

        connection = open_registry(self.database)
        try:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM companies"
            ).fetchone()[0], 1)
            metadata = connection.execute(
                "SELECT provider, configuration_json FROM discovery_run_metadata "
                "WHERE run_id='manual-one'"
            ).fetchone()
            self.assertEqual(metadata["provider"], "LOCAL_SAVED_GOOGLE_SEARCH_HTML")
            configuration = json.loads(metadata["configuration_json"])
            self.assertEqual(configuration["discovery_method"], "MANUAL_SAVED_HTML")
            self.assertEqual(
                configuration["input_html_sha256"],
                inspection["input_html_sha256"],
            )
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM discovery_run_authorizations "
                "WHERE run_id IN ('manual-one','manual-two')"
            ).fetchone()[0], 0)
            raw = json.loads(connection.execute(
                "SELECT raw_payload_json FROM discovery_observations "
                "WHERE run_id='manual-one'"
            ).fetchone()[0])
            self.assertEqual(raw["source"], "manual_google_search_html")
            self.assertEqual(raw["manual_input_sha256"], inspection["input_html_sha256"])
            self.assertEqual(raw["source_query"], "software companies in Tunis")
            self.assertEqual(raw["company_name"], "Acme")
        finally:
            connection.close()

    def test_valid_operator_mapping_is_bound_consistently_and_publishes_csv(self):
        baseline = inspect_manual_search_import(
            self.search_html, query="software companies in Tunis",
            run_id="operator-valid", verification_run_id="wv-operator-valid",
            maximum_candidates=5,
        )
        identities = {baseline["candidates"][0]["result_key"]: "  Acme  "}
        inspection = inspect_manual_search_import(
            self.search_html, query="software companies in Tunis",
            run_id="operator-valid", verification_run_id="wv-operator-valid",
            maximum_candidates=5, operator_identities=identities,
        )
        authorization = self.authorization(inspection, "operator-valid")
        result = run_manual_search_import(
            self.search_html, query="software companies in Tunis",
            run_id="operator-valid", verification_run_id="wv-operator-valid",
            registry_path=self.database, export_directory=self.root / "operator-exports",
            website_verification_authorization=authorization,
            website_html={"https://acme.test/": self.website_html},
            maximum_candidates=5, operator_identities=identities,
        )

        digest = website_verification_operator_identities_digest({
            baseline["candidates"][0]["result_key"]: "Acme",
        })
        self.assertEqual(
            inspection["verification_configuration"]["operator_identities_sha256"],
            digest,
        )
        self.assertEqual(result["authorization_scope"], inspection)
        self.assertEqual(result["website_verification"]["accepted"], 1)
        self.assertTrue(result["publication"]["csv"].is_file())
        self.assertIn("Acme", result["publication"]["csv"].read_text(encoding="utf-8"))
        connection = open_registry(self.database)
        try:
            discovery_configuration = json.loads(connection.execute(
                "SELECT configuration_json FROM discovery_run_metadata WHERE run_id=?",
                ("operator-valid",),
            ).fetchone()[0])
            verification_configuration = json.loads(connection.execute(
                "SELECT configuration_json FROM website_verification_runs "
                "WHERE verification_run_id=?", ("wv-operator-valid",),
            ).fetchone()[0])
        finally:
            connection.close()
        self.assertEqual(discovery_configuration["operator_identities_sha256"], digest)
        self.assertEqual(verification_configuration["operator_identities_sha256"], digest)

    def test_empty_operator_mapping_preserves_existing_configuration(self):
        without_mapping = inspect_manual_search_import(
            self.search_html, query="x", run_id="empty", verification_run_id="wv-empty",
        )
        with_empty_mapping = inspect_manual_search_import(
            self.search_html, query="x", run_id="empty", verification_run_id="wv-empty",
            operator_identities={},
        )
        self.assertEqual(with_empty_mapping, without_mapping)

    def test_operator_mapping_rejects_unknown_keys_invalid_names_and_conflicting_json(self):
        with self.assertRaisesRegex(ValueError, "outside the eligible cohort"):
            inspect_manual_search_import(
                self.search_html, query="x", run_id="unknown",
                verification_run_id="wv-unknown",
                operator_identities={"f" * 64: "Acme"},
            )
        with self.assertRaisesRegex(ValueError, "1 to 300"):
            inspect_manual_search_import(
                self.search_html, query="x", run_id="invalid",
                verification_run_id="wv-invalid", operator_identities={"key": "  "},
            )

        conflicting = self.root / "conflicting-identities.json"
        conflicting.write_text('{"key":"Acme","key":"Different"}', encoding="utf-8")
        errors = StringIO()
        with redirect_stderr(errors):
            code = main([
                "inspect", "--html", str(self.search_html), "--query", "x",
                "--run-id", "conflict", "--verification-run-id", "wv-conflict",
                "--operator-identities-json", str(conflicting),
            ])
        self.assertEqual(code, 1)
        self.assertIn("conflicting entries", json.loads(errors.getvalue())["error"])

    def test_conflicting_operator_identity_is_rejected_by_v3_policy(self):
        baseline = inspect_manual_search_import(
            self.search_html, query="x", run_id="identity-conflict",
            verification_run_id="wv-identity-conflict", maximum_candidates=5,
        )
        identities = {baseline["candidates"][0]["result_key"]: "Different Holdings"}
        inspection = inspect_manual_search_import(
            self.search_html, query="x", run_id="identity-conflict",
            verification_run_id="wv-identity-conflict", maximum_candidates=5,
            operator_identities=identities,
        )
        result = run_manual_search_import(
            self.search_html, query="x", run_id="identity-conflict",
            verification_run_id="wv-identity-conflict", registry_path=self.database,
            export_directory=self.root / "conflict-exports",
            website_verification_authorization=self.authorization(
                inspection, "identity-conflict"
            ),
            website_html={"https://acme.test": self.website_html},
            maximum_candidates=5, operator_identities=identities,
        )
        self.assertEqual(result["website_verification"]["rejected"], 1)
        self.assertEqual(result["publication"]["rows"], 0)

    def test_operator_mapping_tampering_after_authorization_fails_before_fetch(self):
        baseline = inspect_manual_search_import(
            self.search_html, query="x", run_id="mapping-tamper",
            verification_run_id="wv-mapping-tamper", maximum_candidates=5,
        )
        key = baseline["candidates"][0]["result_key"]
        authorized = inspect_manual_search_import(
            self.search_html, query="x", run_id="mapping-tamper",
            verification_run_id="wv-mapping-tamper", maximum_candidates=5,
            operator_identities={key: "Acme"},
        )
        fetcher = Mock(return_value={"html": WEBSITE_HTML, "http_status": 200})
        with patch("manual_search_import._local_website_fetcher", return_value=(fetcher, {})):
            with self.assertRaisesRegex(
                RuntimeError, "scope mismatch: configuration_sha256"
            ):
                run_manual_search_import(
                    self.search_html, query="x", run_id="mapping-tamper",
                    verification_run_id="wv-mapping-tamper", registry_path=self.database,
                    export_directory=self.root / "tamper-exports",
                    website_verification_authorization=self.authorization(
                        authorized, "mapping-tamper"
                    ),
                    maximum_candidates=5,
                    operator_identities={key: "Different Holdings"},
                )
        fetcher.assert_not_called()

    def test_invalid_inputs_are_rejected_without_registry_creation(self):
        empty = self.root / "empty.html"
        empty.write_bytes(b"")
        with self.assertRaisesRegex(ManualSearchImportError, "must not be empty"):
            inspect_manual_search_import(
                empty, query="x", run_id="bad", verification_run_id="wv-bad",
            )
        with self.assertRaisesRegex(ManualSearchImportError, "query must be non-empty"):
            inspect_manual_search_import(
                self.search_html, query="  ", run_id="bad", verification_run_id="wv-bad",
            )
        no_results = self.root / "no-results.html"
        no_results.write_text("<html><body>nothing here</body></html>", encoding="utf-8")
        with self.assertRaisesRegex(ManualSearchImportError, "no extractable"):
            inspect_manual_search_import(
                no_results, query="x", run_id="bad", verification_run_id="wv-bad",
            )

        old_registry = self.root / "registry-v10.db"
        initialize_registry(old_registry, schema_version=10)
        inspection = inspect_manual_search_import(
            self.search_html, query="x", run_id="bad", verification_run_id="wv-bad",
        )
        with self.assertRaisesRegex(ManualSearchImportError, "schema-v11"):
            run_manual_search_import(
                self.search_html, query="x", run_id="bad",
                verification_run_id="wv-bad", registry_path=old_registry,
                export_directory=self.root / "bad-exports",
                website_verification_authorization=self.authorization(inspection, "bad"),
                website_html={"https://acme.test": self.website_html},
            )

    def test_external_fetch_requires_exact_authorization_before_request(self):
        external = Mock(return_value={"html": WEBSITE_HTML, "http_status": 200})
        with patch("manual_search_import.fetch_website_bounded", external):
            with self.assertRaisesRegex(RuntimeError, "requires authorization"):
                run_manual_search_import(
                    self.search_html,
                    query="software companies in Tunis",
                    run_id="manual-unauthorized",
                    verification_run_id="wv-manual-unauthorized",
                    registry_path=self.database,
                    export_directory=self.root / "unauthorized-exports",
                    website_verification_authorization=None,
                    allow_external_website_requests=True,
                    maximum_candidates=5,
                )
        external.assert_not_called()
        connection = open_registry(self.database)
        try:
            self.assertEqual(connection.execute(
                "SELECT status FROM discovery_runs "
                "WHERE run_id='manual-unauthorized'"
            ).fetchone()[0], "FAILED")
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM companies"
            ).fetchone()[0], 0)
        finally:
            connection.close()

    def test_cli_reports_truthful_status_and_nonzero_invalid_input(self):
        output = StringIO()
        with redirect_stdout(output):
            code = main([
                "inspect", "--html", str(self.search_html),
                "--query", "software companies in Tunis",
                "--run-id", "cli-run", "--verification-run-id", "wv-cli-run",
                "--maximum-candidates", "5",
            ])
        self.assertEqual(code, 0)
        cli_inspection = json.loads(output.getvalue())
        self.assertEqual(cli_inspection["candidate_count"], 1)

        identities_path = self.root / "operator-identities.json"
        identities_path.write_text(json.dumps({
            cli_inspection["candidates"][0]["result_key"]: "Acme",
        }), encoding="utf-8")
        with patch(
            "manual_search_import.run_manual_search_import",
            return_value={"status": "SUCCESS"},
        ) as run_import:
            output = StringIO()
            with redirect_stdout(output):
                code = main([
                    "run", "--html", str(self.search_html),
                    "--query", "software companies in Tunis",
                    "--run-id", "cli-run", "--verification-run-id", "wv-cli-run",
                    "--registry-path", str(self.database),
                    "--export-directory", str(self.root / "cli-exports"),
                    "--operator-identities-json", str(identities_path),
                ])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "SUCCESS")
        self.assertEqual(
            run_import.call_args.kwargs["operator_identities"],
            {cli_inspection["candidates"][0]["result_key"]: "Acme"},
        )

        errors = StringIO()
        with redirect_stderr(errors):
            code = main([
                "inspect", "--html", str(self.root / "missing.html"),
                "--query", "x", "--run-id", "bad",
                "--verification-run-id", "wv-bad",
            ])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(errors.getvalue())["status"], "FAILED")
