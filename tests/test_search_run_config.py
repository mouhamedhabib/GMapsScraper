"""Offline GS02-IMP-01 company Search query/configuration contracts."""

from __future__ import annotations

from inspect import signature
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from maps import run_maps_discovery
from utils.google_search_discovery import (
    DEFAULT_QUERY_FILE,
    discover_companies,
    parse_arguments,
    run_search_discovery,
)
from utils.search_run_config import (
    DEFAULT_COMPANY_SEARCH_QUERY_FILE,
    SearchQueryFileError,
    build_search_run_configuration,
    load_company_search_query_plan,
)


class SearchQueryPlanTests(TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, name: str, content: bytes) -> Path:
        path = self.root / name
        path.write_bytes(content)
        return path

    def test_company_search_default_is_independent_and_maps_is_unchanged(self):
        self.assertEqual(
            DEFAULT_QUERY_FILE, Path("search_company_queries.txt"),
        )
        self.assertEqual(DEFAULT_QUERY_FILE, DEFAULT_COMPANY_SEARCH_QUERY_FILE)
        self.assertEqual(
            signature(run_maps_discovery).parameters["query_file"].default,
            "./queries.txt",
        )

        with patch(
            "sys.argv", ["google_search_discovery.py"],
        ), patch.object(Path, "is_file", return_value=True):
            arguments = parse_arguments()
        self.assertEqual(arguments.query_file, DEFAULT_COMPANY_SEARCH_QUERY_FILE)

    def test_parser_handles_bom_comments_and_stable_unicode_whitespace(self):
        path = self.write(
            "queries.txt",
            (
                "\ufeff# company discovery\r\n"
                "  Software   companies\tTunis  \r\n"
                "AI companies Sa\u0303o Paulo\n"
            ).encode("utf-8"),
        )

        plan = load_company_search_query_plan(path)

        self.assertEqual(
            plan.queries,
            ("Software companies Tunis", "AI companies São Paulo"),
        )
        self.assertEqual(plan.query_count, 2)
        self.assertEqual(
            plan.query_file_sha256,
            "07556354a87c26e8b71c1ca8619a1873a9ea475b40f6657d1d6ed5237d48dae1",
        )
        self.assertEqual(
            plan.query_list_sha256,
            "408f974684fee222860fc709c8ab8a54a3bb9bbc475b5757c2ff53be33a62519",
        )

    def test_parser_rejects_unicode_whitespace_case_equivalent_duplicates(self):
        path = self.write(
            "duplicates.txt",
            (
                "Companies São Paulo\n"
                " companies   Sa\u0303o Paulo \n"
            ).encode("utf-8"),
        )

        with self.assertRaisesRegex(SearchQueryFileError, "Line 2.*line 1"):
            load_company_search_query_plan(path)

    def test_empty_or_invalid_plan_fails_before_browser_creation(self):
        path = self.write("empty.txt", b"# no approved queries\n\n")
        driver_factory = Mock(side_effect=AssertionError("browser must not start"))

        with self.assertRaisesRegex(SearchQueryFileError, "at least one query"):
            discover_companies(
                query_file=path,
                output_path=self.root / "output.csv",
                driver_factory=driver_factory,
            )

        driver_factory.assert_not_called()

    def test_invalid_encoding_fails_before_authoritative_session_creation(self):
        path = self.write("invalid.txt", b"software Tunis\xff\n")

        with patch(
            "utils.google_search_discovery.AuthoritativeSearchSession",
        ) as session:
            with self.assertRaisesRegex(SearchQueryFileError, "valid UTF-8"):
                run_search_discovery(
                    discovery_mode="authoritative-canary",
                    registry_database=self.root / "must-not-open.db",
                    query_file=path,
                )

        session.assert_not_called()


class SearchRunConfigurationTests(TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.query_file = self.root / "search-company-queries.txt"
        self.query_file.write_text(
            "software companies Tunis\nAI companies Sousse\n",
            encoding="utf-8",
        )

    def configuration(self, query_file: Path | None = None, **changes):
        values = {
            "discovery_mode": "authoritative-canary",
            "new_company_limit": 5,
            "query_delay_seconds": 3,
            "result_timeout_seconds": 15,
            "windowed": False,
            "incremental": False,
            "rebuild": False,
        }
        values.update(changes)
        return build_search_run_configuration(
            query_file or self.query_file, **values,
        )

    def test_configuration_has_stable_exact_hash_fixture(self):
        configuration = self.configuration()

        self.assertEqual(
            configuration.query_plan.query_list_sha256,
            "d382b253b6b4fc46a5e6c990ed12745945d1c85fdfea50c3807667845cbb463a",
        )
        self.assertEqual(
            configuration.configuration_sha256,
            "00c45979876d34623309518519b539a7cfaf843c298aaec65b4f2ea5bdebbb60",
        )
        self.assertEqual(configuration.canonical_payload["query_count"], 2)
        self.assertNotIn("source_path", configuration.canonical_payload)

    def test_hash_changes_for_order_content_and_runtime_inputs(self):
        original = self.configuration().configuration_sha256
        reversed_file = self.root / "reversed.txt"
        reversed_file.write_text(
            "AI companies Sousse\nsoftware companies Tunis\n",
            encoding="utf-8",
        )
        changed_file = self.root / "changed.txt"
        changed_file.write_text(
            "software companies Tunis\nAI companies Sfax\n",
            encoding="utf-8",
        )

        candidates = {
            self.configuration(reversed_file).configuration_sha256,
            self.configuration(changed_file).configuration_sha256,
            self.configuration(new_company_limit=6).configuration_sha256,
            self.configuration(query_delay_seconds=4).configuration_sha256,
            self.configuration(windowed=True).configuration_sha256,
            self.configuration(maximum_pages_per_query=1).configuration_sha256,
            self.configuration(maximum_runtime_seconds=900).configuration_sha256,
        }

        self.assertEqual(len(candidates), 7)
        self.assertNotIn(original, candidates)

    def test_same_bytes_at_another_path_keep_the_same_configuration(self):
        copy = self.root / "another-name.txt"
        copy.write_bytes(self.query_file.read_bytes())

        self.assertEqual(
            self.configuration().configuration_sha256,
            self.configuration(copy).configuration_sha256,
        )

    def test_runtime_exposes_validated_configuration_without_browser_launch(self):
        driver = Mock()
        driver.find_elements.return_value = []
        with patch(
            "utils.google_search_discovery.search_query", return_value=([], ""),
        ):
            result = run_search_discovery(
                query_file=self.query_file,
                output_path=self.root / "legacy-output.csv",
                limit=5,
                delay=0,
                timeout=15,
                driver_factory=lambda windowed=False: driver,
            )

        self.assertEqual(
            result["run_configuration"]["queries"],
            ["software companies Tunis", "AI companies Sousse"],
        )
        self.assertEqual(len(result["run_configuration_hash"]), 64)
        driver.quit.assert_called_once_with()
