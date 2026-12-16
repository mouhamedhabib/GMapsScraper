"""Offline Phase 5 pacing, stop-condition, and resume coverage."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from company_registry.maps_authoritative import (
    AuthoritativeMapsSession,
    DEFAULT_MAX_CONSECUTIVE_QUERY_FAILURES,
    DEFAULT_MAX_RUNTIME_MINUTES,
    DEFAULT_QUERY_DELAY_SECONDS,
)
from company_registry.run_lease import RunResumeError
from company_registry.storage import initialize_registry, open_registry
from utils.threading_controller import FastSearchAlgo


POLICY = "maps-dual-purpose-v4-confirmed-geography"
QUERIES = [
    "software company\tTunis\tTunisia",
    "technology company\tSfax\tTunisia",
    "engineering company\tSousse\tTunisia",
    "consulting company\tBizerte\tTunisia",
]


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeStopEvent:
    def __init__(self, clock, on_wait=None):
        self.clock = clock
        self.on_wait = on_wait
        self.waits = []
        self.stopped = False

    def is_set(self):
        return self.stopped

    def set(self):
        self.stopped = True

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.on_wait is not None:
            self.on_wait(self)
        self.clock.advance(seconds)
        return self.stopped


class RuntimeWorker:
    states = {}
    calls = []
    clock = None
    advances = {}

    def __init__(self, **kwargs):
        self.summary = kwargs["summary"]
        self.summary_lock = kwargs["summary_lock"]
        self.completed = 0
        self.blocked = 0

    def start_scrapper(self, query):
        self.calls.append(query)
        if self.clock is not None:
            self.clock.advance(self.advances.get(query, 0))
        state = self.states.get(query, "COMPLETED")
        if state in {"COMPLETED", "NO_RESULTS"}:
            self.completed += 1
        else:
            self.blocked += 1
        with self.summary_lock:
            self.summary["queries"] += 1
        return state

    def quit_driver(self):
        pass

    def resource_metrics(self):
        return {
            "maps_queries_completed": self.completed,
            "maps_queries_blocked": self.blocked,
        }

    def query_states(self):
        return []


class MapsRuntimeControlTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database)
        RuntimeWorker.states = {}
        RuntimeWorker.calls = []
        RuntimeWorker.clock = None
        RuntimeWorker.advances = {}
        self.run_number = 0

    def coordinator(
        self, clock, *, delay=5, runtime=240, failures=3, event=None,
    ):
        self.run_number += 1
        coordinator = FastSearchAlgo(
            workers=1,
            result_range=10,
            discovery_mode="authoritative-canary",
            registry_database=self.database,
            registry_run_id=f"runtime-{self.run_number}",
            authoritative_export_directory=self.exports,
            qualification_policy_version=POLICY,
            query_delay_seconds=delay,
            max_runtime_minutes=runtime,
            max_consecutive_query_failures=failures,
            monotonic_clock=clock,
            verbose=False,
        )
        coordinator._thread_stop_event = event or FakeStopEvent(clock)
        return coordinator

    def execute(self, queries, **settings):
        clock = settings.pop("clock", FakeClock())
        event = settings.pop("event", None)
        coordinator = self.coordinator(
            clock, event=event, **settings,
        )
        RuntimeWorker.clock = clock
        with patch("utils.threading_controller.GoogleMaps", RuntimeWorker):
            result = coordinator.fast_search_algorithm(queries)
        return coordinator, result

    def run_status(self, run_id):
        connection = open_registry(self.database)
        try:
            row = connection.execute(
                "SELECT status, lease_owner, lease_expires_at "
                "FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone()
            return dict(row)
        finally:
            connection.close()

    def test_delay_occurs_only_between_queries_and_heartbeat_is_active(self):
        clock = FakeClock()
        heartbeat_alive = []
        coordinator = self.coordinator(clock)

        def observe_wait(event):
            heartbeat_alive.append(
                coordinator._authoritative_session._heartbeat_thread.is_alive()
            )

        event = FakeStopEvent(clock, observe_wait)
        coordinator._thread_stop_event = event
        RuntimeWorker.clock = clock
        with patch("utils.threading_controller.GoogleMaps", RuntimeWorker):
            coordinator.fast_search_algorithm(QUERIES[:3])

        self.assertEqual(event.waits, [5.0, 5.0])
        self.assertEqual(heartbeat_alive, [True, True])

    def test_stop_event_interrupts_delay_and_releases_lease(self):
        clock = FakeClock()

        def interrupt(event):
            event.set()

        event = FakeStopEvent(clock, interrupt)
        coordinator, result = self.execute(QUERIES[:2], clock=clock, event=event)

        self.assertEqual(RuntimeWorker.calls, [QUERIES[0].split("\t")[0]])
        self.assertEqual(result["run_observability"]["termination_reason"], "INTERRUPTED")
        row = self.run_status(coordinator._authoritative_session.run_id)
        self.assertEqual(row["status"], "INTERRUPTED")
        self.assertIsNone(row["lease_owner"])
        self.assertIsNone(row["lease_expires_at"])

    def test_runtime_ceiling_stops_before_scheduling_next_query(self):
        clock = FakeClock()
        RuntimeWorker.advances = {QUERIES[0].split("\t")[0]: 61}
        coordinator, result = self.execute(
            QUERIES[:2], clock=clock, delay=5, runtime=1,
        )

        telemetry = result["run_observability"]
        self.assertEqual(telemetry["query_indexes_scheduled"], [0])
        self.assertEqual(telemetry["termination_reason"], "RUNTIME_LIMIT_REACHED")
        self.assertEqual(
            self.run_status(coordinator._authoritative_session.run_id)["status"],
            "INTERRUPTED",
        )

    def test_failure_threshold_stops_without_retry(self):
        RuntimeWorker.states = {
            QUERIES[0].split("\t")[0]: "FAILED",
            QUERIES[1].split("\t")[0]: "SEARCH_TIMEOUT",
        }
        coordinator, result = self.execute(QUERIES[:3], delay=0, failures=2)

        self.assertEqual(RuntimeWorker.calls, [
            QUERIES[0].split("\t")[0], QUERIES[1].split("\t")[0],
        ])
        self.assertEqual(
            result["run_observability"]["termination_reason"],
            "FAILURE_THRESHOLD_REACHED",
        )
        self.assertEqual(
            self.run_status(coordinator._authoritative_session.run_id)["status"],
            "INTERRUPTED",
        )

    def test_success_and_zero_new_reset_failure_counter(self):
        RuntimeWorker.states = {
            QUERIES[0].split("\t")[0]: "FAILED",
            QUERIES[1].split("\t")[0]: "COMPLETED",
            QUERIES[2].split("\t")[0]: "FAILED",
            QUERIES[3].split("\t")[0]: "NO_RESULTS",
        }
        coordinator, result = self.execute(QUERIES, delay=0, failures=2)

        self.assertEqual(len(RuntimeWorker.calls), 4)
        self.assertEqual(
            result["run_observability"]["termination_reason"],
            "NORMAL_COMPLETION",
        )
        self.assertTrue(
            result["run_observability"]["completed_with_warnings"]
        )
        self.assertEqual(
            self.run_status(coordinator._authoritative_session.run_id)["status"],
            "PARTIAL",
        )

    def test_all_successful_queries_finish_successfully(self):
        coordinator, result = self.execute(QUERIES[:2], delay=0)
        self.assertEqual(
            result["run_observability"]["termination_reason"],
            "NORMAL_COMPLETION",
        )
        self.assertEqual(
            self.run_status(coordinator._authoritative_session.run_id)["status"],
            "SUCCESS",
        )

    def test_verification_and_network_states_stop_immediately(self):
        for state, reason in (
            ("VERIFICATION_ABORTED", "VERIFICATION_ABORT"),
            ("CONSENT_ABORTED", "CONSENT_ABORT"),
            ("NETWORK_INTERRUPTED", "NETWORK_FAILURE"),
        ):
            with self.subTest(state=state):
                RuntimeWorker.calls = []
                RuntimeWorker.states = {QUERIES[0].split("\t")[0]: state}
                coordinator, result = self.execute(QUERIES[:2], delay=0)
                self.assertEqual(len(RuntimeWorker.calls), 1)
                self.assertEqual(
                    result["run_observability"]["termination_reason"], reason,
                )
                self.assertEqual(
                    self.run_status(
                        coordinator._authoritative_session.run_id
                    )["status"],
                    "INTERRUPTED",
                )
                self.assertEqual(coordinator._thread_stop_event.waits, [])


class MapsRuntimeResumeTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "registry.db"
        self.exports = self.root / "exports"
        initialize_registry(self.database)

    def session(self, run_id, *, resume=False, delay=5, runtime=240, failures=3):
        return AuthoritativeMapsSession(
            self.database,
            self.exports,
            run_id=None if resume else run_id,
            resume_run_id=run_id if resume else None,
            new_company_limit=10,
            qualification_policy_version=POLICY,
            query_delay_seconds=delay,
            max_runtime_minutes=runtime,
            max_consecutive_query_failures=failures,
        )

    def row(self, run_id):
        connection = open_registry(self.database)
        try:
            return dict(connection.execute(
                "SELECT * FROM discovery_runs WHERE run_id=?", (run_id,),
            ).fetchone())
        finally:
            connection.close()

    def test_matching_runtime_settings_resume_and_changed_settings_reject(self):
        fresh = self.session("runtime-resume")
        fresh.configure_queries(QUERIES[:2])
        fresh.fail("INTERRUPTED")
        before = self.row("runtime-resume")

        changed = self.session("runtime-resume", resume=True, delay=6)
        with self.assertRaises(RunResumeError):
            changed.configure_queries(QUERIES[:2])
        self.assertEqual(self.row("runtime-resume"), before)

        matching = self.session("runtime-resume", resume=True)
        matching.configure_queries(QUERIES[:2])
        self.assertFalse(matching.uses_legacy_runtime_semantics)
        matching.fail("INTERRUPTED")

    def test_phase4_run_resumes_with_original_runtime_semantics(self):
        legacy = AuthoritativeMapsSession(
            self.database,
            self.exports,
            run_id="phase4-runtime",
            new_company_limit=10,
            qualification_policy_version=POLICY,
        )
        legacy.configure_queries(QUERIES[:2])
        legacy.fail("INTERRUPTED")

        resumed = self.session("phase4-runtime", resume=True)
        resumed.configure_queries(QUERIES[:2])
        self.assertTrue(resumed.uses_legacy_runtime_semantics)
        resumed.fail("INTERRUPTED")

    def test_published_defaults_are_stable(self):
        self.assertEqual(DEFAULT_QUERY_DELAY_SECONDS, 5.0)
        self.assertEqual(DEFAULT_MAX_RUNTIME_MINUTES, 240.0)
        self.assertEqual(DEFAULT_MAX_CONSECUTIVE_QUERY_FAILURES, 3)
