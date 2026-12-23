"""Typed Google company Search query outcomes for durable coordination."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class SearchQueryOutcome(str, Enum):
    """Schema-v8 terminal states emitted by one Search query attempt."""

    COMPLETED = "COMPLETED"
    NO_RESULTS = "NO_RESULTS"
    VERIFICATION_ABORTED = "VERIFICATION_ABORTED"
    CONSENT_ABORTED = "CONSENT_ABORTED"
    NETWORK_INTERRUPTED = "NETWORK_INTERRUPTED"
    SEARCH_TIMEOUT = "SEARCH_TIMEOUT"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"

    @property
    def is_successful(self) -> bool:
        return self in {self.COMPLETED, self.NO_RESULTS}


class SearchRunStatus(str, Enum):
    """Terminal schema-v8 status selected from durable Search evidence."""

    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    INTERRUPTED = "INTERRUPTED"
    FAILED = "FAILED"


class SearchTerminationReason(str, Enum):
    """Bounded explanation for a terminal Search run status."""

    COMPLETE_QUERY_PLAN = "COMPLETE_QUERY_PLAN"
    DURABLE_TARGET_REACHED = "DURABLE_TARGET_REACHED"
    INCOMPLETE_QUERY_PLAN = "INCOMPLETE_QUERY_PLAN"
    VERIFICATION_ABORTED = "VERIFICATION_ABORTED"
    CONSENT_ABORTED = "CONSENT_ABORTED"
    NETWORK_INTERRUPTED = "NETWORK_INTERRUPTED"
    SEARCH_TIMEOUT = "SEARCH_TIMEOUT"
    BROWSER_UNAVAILABLE = "BROWSER_UNAVAILABLE"
    OPERATOR_INTERRUPTED = "OPERATOR_INTERRUPTED"
    FATAL_FAILURE = "FATAL_FAILURE"


@dataclass(frozen=True)
class SearchRunOutcome:
    """Run-level outcome derived from persisted query and execution evidence."""

    status: SearchRunStatus
    termination_reason: SearchTerminationReason
    query_statuses: tuple[str, ...]
    completed_query_count: int
    persisted_result_count: int
    persisted_decision_count: int
    durable_target_reached: bool = False

    @property
    def is_successful(self) -> bool:
        return self.status is SearchRunStatus.SUCCESS

    @property
    def exit_code(self) -> int:
        return {
            SearchRunStatus.SUCCESS: 0,
            SearchRunStatus.PARTIAL: 2,
            SearchRunStatus.INTERRUPTED: 3,
            SearchRunStatus.FAILED: 1,
        }[self.status]


@dataclass(frozen=True)
class SearchQueryResult:
    """Typed, bounded summary of one durably recorded query attempt."""

    query_index: int
    query_text: str
    outcome: SearchQueryOutcome
    results_discovered: int
    results_inspected: int
    new_companies: int
    error_type: str | None = None

    @property
    def is_successful(self) -> bool:
        return self.outcome.is_successful


@dataclass(frozen=True)
class SearchDiscoveryResult:
    """Current discoveries plus typed outcomes; run policy belongs to IMP-04."""

    discoveries: list[dict]
    query_results: tuple[SearchQueryResult, ...]

    @property
    def has_incomplete_query(self) -> bool:
        return any(not result.is_successful for result in self.query_results)


class SearchDiscoveryIncompleteError(RuntimeError):
    """Authoritative discovery produced a durable non-success query outcome."""

    def __init__(
        self,
        result: SearchDiscoveryResult,
        run_outcome: SearchRunOutcome | None = None,
    ) -> None:
        self.result = result
        self.run_outcome = run_outcome
        outcomes = ", ".join(
            f"{item.query_index}:{item.outcome.value}"
            for item in result.query_results if not item.is_successful
        )
        terminal = (
            f"; run={run_outcome.status.value}/"
            f"{run_outcome.termination_reason.value}"
            if run_outcome is not None else ""
        )
        super().__init__(
            f"Authoritative Search discovery is incomplete: {outcomes or 'query plan'}"
            f"{terminal}"
        )


class SearchDiscoveryExecutionError(RuntimeError):
    """A live non-authoritative discovery stopped and must exit non-zero."""

    def __init__(
        self,
        reason: SearchTerminationReason,
        discoveries: list[dict],
        *,
        exit_code: int,
        error_type: str | None = None,
    ) -> None:
        self.reason = reason
        self.discoveries = discoveries
        self.exit_code = exit_code
        self.error_type = error_type
        detail = f" ({error_type})" if error_type else ""
        super().__init__(f"Google Search discovery stopped: {reason.value}{detail}")


_SUCCESSFUL_QUERY_STATES = frozenset({"COMPLETED", "NO_RESULTS"})
_RECOVERABLE_QUERY_REASONS = {
    "VERIFICATION_ABORTED": SearchTerminationReason.VERIFICATION_ABORTED,
    "CONSENT_ABORTED": SearchTerminationReason.CONSENT_ABORTED,
    "NETWORK_INTERRUPTED": SearchTerminationReason.NETWORK_INTERRUPTED,
    "SEARCH_TIMEOUT": SearchTerminationReason.SEARCH_TIMEOUT,
}
_KNOWN_QUERY_STATES = frozenset({
    "PENDING", "RUNNING", "FAILED", "INTERRUPTED",
    *_SUCCESSFUL_QUERY_STATES,
    *_RECOVERABLE_QUERY_REASONS,
})


def derive_search_run_outcome(
    query_statuses: tuple[str, ...] | list[str],
    *,
    persisted_result_count: int,
    persisted_decision_count: int,
    fatal_error: bool = False,
    durable_target_reached: bool = False,
) -> SearchRunOutcome:
    """Derive one truthful terminal result from schema-v8 persisted evidence."""
    statuses = tuple(str(status) for status in query_statuses)
    unknown = sorted(set(statuses) - _KNOWN_QUERY_STATES)
    if not statuses or unknown:
        raise ValueError(
            "Search run outcome requires a non-empty, known query ledger; "
            f"unknown={unknown}"
        )
    if persisted_result_count < 0 or persisted_decision_count < 0:
        raise ValueError("Persisted Search evidence counts cannot be negative")

    completed_count = sum(
        status in _SUCCESSFUL_QUERY_STATES for status in statuses
    )
    partial_evidence = bool(
        completed_count or persisted_result_count or persisted_decision_count
    )

    if fatal_error or "FAILED" in statuses:
        status = SearchRunStatus.FAILED
        reason = SearchTerminationReason.FATAL_FAILURE
    elif "INTERRUPTED" in statuses or "RUNNING" in statuses:
        status = SearchRunStatus.INTERRUPTED
        reason = SearchTerminationReason.OPERATOR_INTERRUPTED
    else:
        recoverable = next(
            (item for item in statuses if item in _RECOVERABLE_QUERY_REASONS),
            None,
        )
        incomplete = recoverable is not None or "PENDING" in statuses
        if not incomplete:
            status = SearchRunStatus.SUCCESS
            reason = SearchTerminationReason.COMPLETE_QUERY_PLAN
        elif (
            durable_target_reached
            and recoverable is None
            and "PENDING" in statuses
        ):
            status = SearchRunStatus.SUCCESS
            reason = SearchTerminationReason.DURABLE_TARGET_REACHED
        else:
            status = (
                SearchRunStatus.PARTIAL
                if partial_evidence else SearchRunStatus.INTERRUPTED
            )
            reason = (
                _RECOVERABLE_QUERY_REASONS[recoverable]
                if recoverable is not None
                else SearchTerminationReason.INCOMPLETE_QUERY_PLAN
            )

    return SearchRunOutcome(
        status=status,
        termination_reason=reason,
        query_statuses=statuses,
        completed_query_count=completed_count,
        persisted_result_count=persisted_result_count,
        persisted_decision_count=persisted_decision_count,
        durable_target_reached=durable_target_reached,
    )


def classify_query_exception(error: BaseException) -> SearchQueryOutcome:
    """Classify a provider/query exception without suppressing it as success."""
    if isinstance(error, (KeyboardInterrupt, SystemExit)):
        return SearchQueryOutcome.INTERRUPTED
    if isinstance(error, TimeoutError) or "timeout" in type(error).__name__.casefold():
        return SearchQueryOutcome.SEARCH_TIMEOUT
    if isinstance(error, (ConnectionError, OSError)):
        return SearchQueryOutcome.NETWORK_INTERRUPTED
    return SearchQueryOutcome.FAILED
