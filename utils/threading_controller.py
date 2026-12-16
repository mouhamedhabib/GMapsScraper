"""
Google Maps Worker Coordinator
==============================

Purpose:
    Divide query-file entries across browser workers and coordinate shutdown.

Pipeline:
    maps.py -> threading_controller.py -> google_maps_scraper.py

Input:
    A list of Maps search queries and scraper settings supplied by ``maps.py``.

Output:
    No direct file output; each worker delegates records to ``GoogleMaps``,
    which writes ``google_maps_data.*`` through the output-format helpers.

Previous / next:
    ``maps.py`` runs before this module; ``google_maps_scraper.py`` runs next.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from utils.google_maps_scraper import GoogleMaps
from signal import signal, SIGINT, SIGTERM
from threading import Lock, Event
from time import monotonic
from pathlib import Path
from utils.known_companies import KnownCompanies
from utils.geography import coerce_maps_query_spec, load_maps_query_specs
from utils.run_acceptance_budget import RunAcceptanceBudget
from company_registry.discovery_adapter import (
    DiscoveryMode, RegistryUnavailableError, parse_discovery_mode,
)
from company_registry.maps_authoritative import (
    DEFAULT_WEBSITE_EXTENSIONS,
    DEFAULT_AUTHORITATIVE_EXPORT_DIRECTORY,
    AuthoritativeMapsSession,
    normalize_suggested_extensions,
)
from psutil import Process


class FastSearchAlgo:
    """Run independent Maps queries across a fixed pool of scraper workers."""

    def __init__(self,
                 unavailable_text: str = "Not Available", headless: bool = False, wait_time: int = 15,
                 suggested_ext: list = None, output_path: str = "./CSV_FILES", result_range: int = None,
                 workers: int = 1, verbose: bool = True,
                 output_format: str = "CSV",
                 scroll_minutes: int = 1,
                 incremental: bool = False,
                 low_resource: bool = False,
                 shadow_observer=None,
                 known_companies_dir: str = "./CSV_FILES",
                 allow_empty_known_companies: bool = False,
                 query_file_path=None,
                 discovery_mode: str = "legacy",
                 registry_database=None,
                 registry_run_id=None,
                 resume_run_id=None,
                 authoritative_export_directory=DEFAULT_AUTHORITATIVE_EXPORT_DIRECTORY,
                 allow_production_registry: bool = False,
                 diagnostic_stack_interval_seconds: float | None = None,
                 max_new_per_query: int | None = None,
                 qualification_policy_version: str | None = None,
                 visit_company_websites: bool = False,
                 query_delay_seconds: float | None = None,
                 max_runtime_minutes: float | None = None,
                 max_consecutive_query_failures: int | None = None,
                 monotonic_clock=None,
                 ) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        if result_range is not None and result_range < 1:
            raise ValueError("result_range must be >= 1 when provided")
        if max_new_per_query is not None and max_new_per_query < 1:
            raise ValueError("max_new_per_query must be >= 1 when provided")
        if wait_time < 1:
            raise ValueError("wait_time must be >= 1")
        if scroll_minutes < 1:
            raise ValueError("scroll_minutes must be >= 1")
        if diagnostic_stack_interval_seconds is not None:
            raise ValueError(
                "diagnostic_stack_interval_seconds is disabled because the "
                "CPython faulthandler watchdog is unsafe"
            )
        runtime_settings = (
            query_delay_seconds,
            max_runtime_minutes,
            max_consecutive_query_failures,
        )
        if any(value is not None for value in runtime_settings):
            if any(value is None for value in runtime_settings):
                raise ValueError(
                    "Runtime configuration must be supplied as a complete set"
                )
            if query_delay_seconds < 0:
                raise ValueError("query_delay_seconds must be >= 0")
            if max_runtime_minutes <= 0:
                raise ValueError("max_runtime_minutes must be > 0")
            if max_consecutive_query_failures < 1:
                raise ValueError(
                    "max_consecutive_query_failures must be >= 1"
                )
        normalized_extensions = normalize_suggested_extensions(
            suggested_ext
            if suggested_ext is not None
            else (DEFAULT_WEBSITE_EXTENSIONS if visit_company_websites else ())
        )
        if normalized_extensions and not visit_company_websites:
            raise ValueError(
                "suggested_ext requires explicit website enrichment enablement"
            )

        self._unavailable_text = unavailable_text
        self._headless = headless
        self._wait_time = wait_time
        self._visit_company_websites = bool(visit_company_websites)
        self._suggested_ext = normalized_extensions
        self._output_path = output_path
        self._result_range = result_range
        self._scroll_minutes = scroll_minutes
        self._verbose = verbose
        self._output_format = output_format
        self._incremental = incremental
        self._low_resource = low_resource
        self._shadow_observer = shadow_observer
        self._discovery_mode = parse_discovery_mode(discovery_mode)
        self._query_delay_seconds = (
            None if query_delay_seconds is None else float(query_delay_seconds)
        )
        self._max_runtime_minutes = (
            None if max_runtime_minutes is None else float(max_runtime_minutes)
        )
        self._max_consecutive_query_failures = (
            None
            if max_consecutive_query_failures is None
            else int(max_consecutive_query_failures)
        )
        self._monotonic = monotonic_clock or monotonic
        self._runtime_deadline = None
        if not self._discovery_mode.is_authoritative:
            # Phase 5 controls are intentionally limited to authoritative
            # discovery; legacy and shadow scheduling semantics stay unchanged.
            self._query_delay_seconds = None
            self._max_runtime_minutes = None
            self._max_consecutive_query_failures = None
        elif self._max_runtime_minutes is not None and workers != 1:
            raise ValueError(
                "Authoritative runtime controls require exactly one worker"
            )
        if max_new_per_query is not None and not self._discovery_mode.is_authoritative:
            raise ValueError("max_new_per_query requires an authoritative discovery mode")
        if registry_run_id is not None and resume_run_id is not None:
            raise ValueError("registry_run_id and resume_run_id are mutually exclusive")
        if resume_run_id is not None and not self._discovery_mode.is_authoritative:
            raise ValueError("resume_run_id requires an authoritative discovery mode")
        if self._discovery_mode.is_authoritative and not qualification_policy_version:
            raise ValueError(
                "authoritative mode requires an explicit qualification policy"
            )
        if qualification_policy_version and not self._discovery_mode.is_authoritative:
            raise ValueError(
                "qualification policy requires an authoritative discovery mode"
            )
        self._authoritative_session = None
        if self._discovery_mode.is_authoritative:
            if registry_database is None:
                raise ValueError("authoritative mode requires --registry-database")
            self._authoritative_session = AuthoritativeMapsSession(
                registry_database,
                authoritative_export_directory,
                mode=self._discovery_mode,
                run_id=registry_run_id,
                resume_run_id=resume_run_id,
                new_company_limit=result_range,
                max_new_per_query=max_new_per_query,
                qualification_policy_version=qualification_policy_version,
                visit_company_websites=self._visit_company_websites,
                suggested_extensions=self._suggested_ext,
                query_delay_seconds=self._query_delay_seconds,
                max_runtime_minutes=self._max_runtime_minutes,
                max_consecutive_query_failures=(
                    self._max_consecutive_query_failures
                ),
                allow_production_registry=allow_production_registry,
                stack_snapshot_interval_seconds=(
                    diagnostic_stack_interval_seconds
                ),
            )
            # Authoritative workers never initialize a writer in the legacy
            # output destination, even though their writer is never invoked.
            self._output_path = str(self._authoritative_session.export_directory)
        self._known_companies = (
            KnownCompanies.from_directory(
                known_companies_dir,
                require_nonempty=not allow_empty_known_companies,
            )
            if incremental and not self._discovery_mode.is_authoritative else None
        )
        self._acceptance_budget = RunAcceptanceBudget(result_range)
        self._max_new_per_query = max_new_per_query
        self._query_file_path = (
            str(Path(query_file_path).expanduser().resolve())
            if query_file_path is not None else None
        )
        self._summary_lock = Lock()
        self._summary = {
            "queries": 0, "inspected": 0, "known": 0, "same_run": 0, "new": 0,
            "updated": 0, "branch": 0, "ambiguous": 0, "quarantined": 0,
        }
        self._resource_summary = {
            "browser_instances_created": 0,
            "browser_instances_recreated": 0,
            "temporary_tabs_opened": 0,
            "temporary_tabs_closed": 0,
            "search_results_found": 0,
            "place_urls_extracted": 0,
            "search_page_urls_rejected": 0,
            "individual_place_urls_accepted": 0,
            "detail_pages_opened": 0,
            "companies_persisted": 0,
            "maps_readiness_retries": 0,
            "maps_verification_prompts": 0,
            "maps_search_not_ready": 0,
            "maps_no_results_confirmed": 0,
            "maps_queries_completed": 0,
            "maps_queries_blocked": 0,
        }
        self._run_rows = []
        self._query_states = []
        self._terminal_query_states = {}
        self._consecutive_query_failures = 0
        self._queries_loaded = 0
        self._query_indexes_scheduled = []
        self._query_indexes_completed = []
        self._termination_reason = None

        self._workers = workers
        self._query_list = list()
        self._threads_handlers = list()
        self._print_lock = Lock()
        self._thread_stop_event = Event()
        self._executor = ThreadPoolExecutor(max_workers=self._workers)
        super().__init__()

    def signal_handler(self, sig, frame):
        """Request worker shutdown when the process receives a termination signal."""
        print('[+] Exiting and releasing memory')
        self._note_termination("INTERRUPTED")
        self._thread_stop_event.set()
        self._executor.shutdown(wait=False)  # Shut down threads immediately

    def fast_search_algorithm(self, query_list: list[str]):
        """Submit all queries to the worker pool and surface worker exceptions."""
        if not query_list:
            raise ValueError("query_list must contain at least one usable query")
        query_specs = [coerce_maps_query_spec(query) for query in query_list]
        durable_queries = [query.canonical_text for query in query_specs]
        query_list_range = len(query_specs)
        if self._authoritative_session is not None:
            self._authoritative_session.configure_queries(durable_queries)
            durable_budget = self._authoritative_session.budget_snapshot()
            self._acceptance_budget = RunAcceptanceBudget(
                durable_budget.configured_limit,
                committed=durable_budget.committed_new,
            )
            self._authoritative_session.start_heartbeat()
            if self._authoritative_session.uses_legacy_runtime_semantics:
                self._query_delay_seconds = None
                self._max_runtime_minutes = None
                self._max_consecutive_query_failures = None
        if self._max_runtime_minutes is not None:
            self._runtime_deadline = (
                self._monotonic() + self._max_runtime_minutes * 60.0
            )
        self._query_list = query_specs
        self._queries_loaded = query_list_range
        previous_sigint = signal(SIGINT, self.signal_handler)
        previous_sigterm = signal(SIGTERM, self.signal_handler)

        futures = []
        # A resumed run may already have reached its durable target before the
        # previous process stopped.  Do not launch a browser or re-run a query
        # merely to rediscover that SQLite has no remaining capacity.
        if self._acceptance_budget.committed_exhausted():
            if self._authoritative_session is not None:
                self._terminal_query_states.update(
                    (index, state)
                    for index, state in (
                        self._authoritative_session.query_status_snapshot().items()
                    )
                    if state != "PENDING"
                )
            self._note_termination("GLOBAL_LIMIT_REACHED")
        else:
            for thread_index in range(self._workers):
                future = self._executor.submit(
                    self._start_scrapper_threads, thread_index, query_list_range,
                )
                futures.append(future)

        try:
            for future in as_completed(futures):
                # This will ensure that if an exception occurred in the thread, it will be raised here.
                future.result()
            if self._authoritative_session is not None:
                self._authoritative_session.assert_heartbeat_healthy()
        except BaseException as exception:
            self._note_termination(
                "INTERRUPTED" if isinstance(exception, KeyboardInterrupt) else "ERROR"
            )
            if self._authoritative_session is not None:
                try:
                    self._authoritative_session.fail(
                        "INTERRUPTED" if isinstance(exception, KeyboardInterrupt) else "FAILED"
                    )
                except BaseException:
                    pass
            raise
        finally:
            # All worker ``finally`` blocks quit their browser before this join
            # returns, including after Ctrl+C sets the shared stop event.
            self._thread_stop_event.set()
            self._executor.shutdown(wait=True, cancel_futures=True)
            signal(SIGINT, previous_sigint)
            signal(SIGTERM, previous_sigterm)
        self._finalize_termination_reason()
        observability = self.run_observability()
        if self._incremental or self._discovery_mode.is_authoritative:
            print("Overall:")
            print(f"Queries processed: {self._summary['queries']}")
            print(f"Results inspected: {self._summary['inspected']}")
            print(f"Known duplicates skipped: {self._summary['known']}")
            print(f"Same-run duplicates skipped: {self._summary['same_run']}")
            print(f"New companies added: {self._summary['new']}")
            if self._discovery_mode.is_authoritative:
                print(f"Updated companies: {self._summary['updated']}")
                print(f"New branches: {self._summary['branch']}")
                print(f"Review-only ambiguous: {self._summary['ambiguous']}")
                print(f"Review-only quarantined: {self._summary['quarantined']}")
        print(f"Workers used: {self._workers}")
        print(f"Python RSS at completion: {Process().memory_info().rss / 1024 / 1024:.2f} MB")
        print(f"Chrome instances created: {self._resource_summary['browser_instances_created']}")
        print(f"Chrome instances recreated: {self._resource_summary['browser_instances_recreated']}")
        print(
            "Temporary tabs opened/closed: "
            f"{self._resource_summary['temporary_tabs_opened']}/"
            f"{self._resource_summary['temporary_tabs_closed']}"
        )
        for name in (
            "search_results_found", "place_urls_extracted",
            "search_page_urls_rejected", "individual_place_urls_accepted",
            "detail_pages_opened", "companies_persisted",
            "maps_readiness_retries", "maps_verification_prompts",
            "maps_search_not_ready", "maps_no_results_confirmed",
            "maps_queries_completed", "maps_queries_blocked",
        ):
            print(f"{name}: {self._resource_summary[name]}")
        print(f"Query file: {observability['query_file_path'] or '<programmatic>'}")
        print(f"Queries loaded: {observability['queries_loaded']}")
        print(f"Queries scheduled: {observability['queries_scheduled']}")
        print(f"Queries completed: {observability['queries_completed']}")
        print(f"Query indexes scheduled: {observability['query_indexes_scheduled']}")
        print(f"Query indexes completed: {observability['query_indexes_completed']}")
        print(f"Termination reason: {observability['termination_reason']}")
        print(f"Target reached: {observability['target_reached']}")
        print(f"Failed query count: {observability['failed_query_count']}")
        print(f"Failed query indexes: {observability['failed_query_indexes']}")
        print(f"Completed with warnings: {observability['completed_with_warnings']}")
        print(f"Global acceptance budget: {observability['global_acceptance_budget']}")
        result = {
            **self._summary, **self._resource_summary,
            "query_states": [dict(item) for item in self._query_states],
            "run_observability": observability,
        }
        if self._authoritative_session is not None:
            result["registry_run_id"] = self._authoritative_session.run_id
            reason = observability["termination_reason"]
            stopped_before_all_queries = (
                observability["queries_scheduled"]
                < observability["queries_loaded"]
            )
            if reason == "INTERRUPTED" or (
                reason in self._EARLY_STOP_REASONS
                and stopped_before_all_queries
            ):
                self._authoritative_session.fail("INTERRUPTED")
                return result
            has_terminal_failures = any(
                state not in self._SUCCESSFUL_QUERY_STATES
                for state in self._terminal_query_states.values()
            )
            status = (
                "SUCCESS"
                if not has_terminal_failures and reason in {
                    "NORMAL_COMPLETION", "GLOBAL_LIMIT_REACHED",
                }
                else "PARTIAL"
            )
            exported = self._authoritative_session.complete(status=status)
            result["authoritative_export"] = {
                "csv": str(exported["csv"]),
                "manifest": str(exported["manifest"]),
                "rows": exported["rows"],
                "sha256": exported["sha256"],
            }
        return result

    def _start_scrapper_threads(self, thread_id: int, query_list_range: int) -> None:
        maps_obj = GoogleMaps(unavailable_text=self._unavailable_text, headless=self._headless,
                              wait_time=self._wait_time,
                              output_format=self._output_format,
                              suggested_ext=self._suggested_ext, output_path=self._output_path,
                              visit_company_websites=self._visit_company_websites,
                              print_lock=self._print_lock,
                              result_range=self._result_range, verbose=self._verbose,
                              stop_event=self._thread_stop_event,
                              scroll_minutes=self._scroll_minutes,
                              incremental=self._incremental,
                              known_companies=self._known_companies,
                              summary=self._summary,
                              summary_lock=self._summary_lock,
                              low_resource=self._low_resource,
                              record_sink=self._record_run_row,
                              shadow_observer=self._shadow_observer,
                              acceptance_budget=self._acceptance_budget,
                              authoritative_session=self._authoritative_session,
                              )

        # Round-robin partitioning across workers so no queries are dropped when
        # the query count isn't evenly divisible by the worker count (the previous
        # integer-division split silently skipped the remainder, e.g. 5 queries /
        # 2 workers only processed 4).
        try:
            for thread_index in range(thread_id, query_list_range, self._workers):
                if self._thread_stop_event.is_set():
                    self._note_termination("INTERRUPTED")
                    break
                if self._runtime_limit_reached():
                    self._note_termination("RUNTIME_LIMIT_REACHED")
                    self._thread_stop_event.set()
                    break
                with self._summary_lock:
                    self._query_indexes_scheduled.append(thread_index)
                query_attempt_started = False
                try:
                    maps_obj._current_query_index = thread_index
                    maps_obj._current_query_spec = self._query_list[thread_index]
                    if self._authoritative_session is not None:
                        self._authoritative_session.start_query(thread_index)
                        query_attempt_started = True
                    state = maps_obj.start_scrapper(
                        self._query_list[thread_index].search_text
                    )
                    durable_state = state
                    if (
                        self._thread_stop_event.is_set()
                        and self._termination_reason == "INTERRUPTED"
                    ):
                        durable_state = "INTERRUPTED"
                    if self._authoritative_session is not None:
                        self._authoritative_session.finish_query(
                            thread_index, durable_state,
                        )
                    if state in {"COMPLETED", "NO_RESULTS"}:
                        with self._summary_lock:
                            self._query_indexes_completed.append(thread_index)
                    if self._after_terminal_query(
                        thread_index, state, query_list_range,
                    ):
                        break
                except RegistryUnavailableError:
                    self._note_termination("ERROR")
                    self._thread_stop_event.set()
                    raise
                except Exception as e:
                    if query_attempt_started and self._authoritative_session is not None:
                        try:
                            self._authoritative_session.finish_query(
                                thread_index, "FAILED",
                            )
                        except BaseException:
                            pass
                    print(f"Exception in thread {thread_id}: {e}")
                    if self._after_terminal_query(
                        thread_index, "FAILED", query_list_range,
                    ):
                        break
        finally:
            maps_obj.quit_driver()
            metrics = maps_obj.resource_metrics()
            with self._summary_lock:
                for key, value in metrics.items():
                    self._resource_summary[key] += value
                self._query_states.extend(
                    getattr(maps_obj, "query_states", lambda: [])()
                )

    _TERMINATION_PRIORITY = {
        "NORMAL_COMPLETION": 0,
        "GLOBAL_LIMIT_REACHED": 1,
        "ERROR": 2,
        "NETWORK_FAILURE": 3,
        "VERIFICATION_ABORT": 3,
        "CONSENT_ABORT": 3,
        "INTERRUPTED": 4,
        "RUNTIME_LIMIT_REACHED": 5,
        "FAILURE_THRESHOLD_REACHED": 5,
    }

    _SUCCESSFUL_QUERY_STATES = frozenset({"COMPLETED", "NO_RESULTS"})
    _IMMEDIATE_STOP_QUERY_STATES = frozenset({
        "VERIFICATION_ABORTED", "CONSENT_ABORTED", "NETWORK_INTERRUPTED",
    })
    _EARLY_STOP_REASONS = frozenset({
        "RUNTIME_LIMIT_REACHED", "FAILURE_THRESHOLD_REACHED",
        "VERIFICATION_ABORT", "CONSENT_ABORT", "NETWORK_FAILURE",
    })

    def _runtime_limit_reached(self) -> bool:
        return (
            self._runtime_deadline is not None
            and self._monotonic() >= self._runtime_deadline
        )

    def _after_terminal_query(
        self, query_index: int, state: str, query_count: int,
    ) -> bool:
        """Update sequential stop controls and perform one bounded delay."""
        successful = state in self._SUCCESSFUL_QUERY_STATES
        with self._summary_lock:
            self._terminal_query_states[query_index] = state
            if successful:
                self._consecutive_query_failures = 0
            else:
                self._consecutive_query_failures += 1
            consecutive_failures = self._consecutive_query_failures
        self._note_query_state(state)

        has_next_query = query_index + self._workers < query_count
        if not has_next_query:
            return False
        if state in self._IMMEDIATE_STOP_QUERY_STATES:
            self._thread_stop_event.set()
            return True
        if (
            self._max_consecutive_query_failures is not None
            and consecutive_failures >= self._max_consecutive_query_failures
        ):
            self._note_termination("FAILURE_THRESHOLD_REACHED")
            self._thread_stop_event.set()
            return True
        if self._thread_stop_event.is_set():
            if self._termination_reason is None:
                self._note_termination("INTERRUPTED")
            return True
        if self._runtime_limit_reached():
            self._note_termination("RUNTIME_LIMIT_REACHED")
            self._thread_stop_event.set()
            return True

        delay = self._query_delay_seconds or 0.0
        if self._runtime_deadline is not None:
            delay = min(delay, max(0.0, self._runtime_deadline - self._monotonic()))
        if delay > 0 and self._thread_stop_event.wait(delay):
            if self._termination_reason is None:
                self._note_termination("INTERRUPTED")
            return True
        if self._runtime_limit_reached():
            self._note_termination("RUNTIME_LIMIT_REACHED")
            self._thread_stop_event.set()
            return True
        return False

    def _note_termination(self, reason: str) -> None:
        with self._summary_lock:
            current = self._termination_reason
            if (
                current is None
                or self._TERMINATION_PRIORITY[reason]
                > self._TERMINATION_PRIORITY[current]
            ):
                self._termination_reason = reason

    def _note_query_state(self, state: str) -> None:
        reasons = {
            "VERIFICATION_ABORTED": "VERIFICATION_ABORT",
            "CONSENT_ABORTED": "CONSENT_ABORT",
            "NETWORK_INTERRUPTED": "NETWORK_FAILURE",
        }
        if state in reasons:
            self._note_termination(reasons[state])

    def _finalize_termination_reason(self) -> None:
        with self._summary_lock:
            reason = self._termination_reason
            terminal = len(self._terminal_query_states)
            loaded = self._queries_loaded
        if reason is not None:
            return
        budget = self._acceptance_budget.snapshot()
        if (
            budget["limit"] is not None
            and budget["committed"] >= budget["limit"]
        ):
            self._note_termination("GLOBAL_LIMIT_REACHED")
        elif terminal == loaded:
            self._note_termination("NORMAL_COMPLETION")
        else:
            self._note_termination("ERROR")

    def run_observability(self) -> dict:
        """Return sanitized, deterministic run-level scheduling telemetry."""
        with self._summary_lock:
            scheduled = sorted(set(self._query_indexes_scheduled))
            completed = sorted(set(self._query_indexes_completed))
            failed = sorted(
                index for index, state in self._terminal_query_states.items()
                if state not in self._SUCCESSFUL_QUERY_STATES
            )
            reason = self._termination_reason or "ERROR"
            loaded = self._queries_loaded
        budget = self._acceptance_budget.snapshot()
        target_reached = (
            budget["limit"] is not None
            and budget["committed"] >= budget["limit"]
        )
        checkpoint = (
            self._authoritative_session.recovery_checkpoint
            if self._authoritative_session is not None else None
        )
        return {
            "query_file_path": self._query_file_path,
            "queries_loaded": loaded,
            "queries_scheduled": len(scheduled),
            "queries_completed": len(completed),
            "query_indexes_scheduled": scheduled,
            "query_indexes_completed": completed,
            "termination_reason": reason,
            "target_reached": target_reached,
            "failed_query_count": len(failed),
            "failed_query_indexes": failed,
            "completed_with_warnings": bool(
                failed and reason in {
                    "NORMAL_COMPLETION", "GLOBAL_LIMIT_REACHED",
                }
            ),
            "runtime_policy": {
                "query_delay_seconds": self._query_delay_seconds,
                "max_runtime_minutes": self._max_runtime_minutes,
                "max_consecutive_query_failures": (
                    self._max_consecutive_query_failures
                ),
                "legacy_semantics": bool(
                    self._authoritative_session is not None
                    and self._authoritative_session.uses_legacy_runtime_semantics
                ),
            },
            "global_acceptance_budget": budget,
            "discovery_mode": self._discovery_mode.value,
            "registry_run_id": (
                self._authoritative_session.run_id
                if self._authoritative_session is not None else None
            ),
            "registry_run_resumed": bool(
                self._authoritative_session is not None
                and self._authoritative_session.is_resume
            ),
            "registry_resume_checkpoint": (
                {
                    "decision_count": checkpoint.decision_count,
                    "last_decision_id": checkpoint.last_decision_id,
                    "last_decision_created_at": checkpoint.last_decision_created_at,
                    "committed_new": checkpoint.budget.committed_new,
                    "remaining_capacity": checkpoint.budget.remaining_capacity,
                }
                if checkpoint is not None else None
            ),
        }

    @staticmethod
    def load_query_file(file_name: str):
        """Return validated canonical query entries from a UTF-8 text file."""
        return [
            specification.canonical_text
            for specification in load_maps_query_specs(file_name)
        ]

    def _record_run_row(self, row: dict) -> None:
        with self._summary_lock:
            self._run_rows.append(dict(row))

    def run_records(self) -> list[dict]:
        """Return this invocation's unique, durably written rows in stable order."""
        with self._summary_lock:
            rows = [dict(row) for row in self._run_rows]
        rows = sorted(
            rows,
            key=lambda row: (
                str(row.get("map_link") or ""),
                str(row.get("title") or "").casefold(),
                str(row.get("source_query") or "").casefold(),
            ),
        )
        unique = []
        identities = KnownCompanies()
        for row in rows:
            if identities.check_and_add(row):
                unique.append(row)
        return unique
