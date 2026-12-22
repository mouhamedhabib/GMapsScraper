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

    def __init__(self, result: SearchDiscoveryResult) -> None:
        self.result = result
        outcomes = ", ".join(
            f"{item.query_index}:{item.outcome.value}"
            for item in result.query_results if not item.is_successful
        )
        super().__init__(f"Authoritative Search discovery is incomplete: {outcomes}")


def classify_query_exception(error: BaseException) -> SearchQueryOutcome:
    """Classify a provider/query exception without suppressing it as success."""
    if isinstance(error, (KeyboardInterrupt, SystemExit)):
        return SearchQueryOutcome.INTERRUPTED
    if isinstance(error, TimeoutError) or "timeout" in type(error).__name__.casefold():
        return SearchQueryOutcome.SEARCH_TIMEOUT
    if isinstance(error, (ConnectionError, OSError)):
        return SearchQueryOutcome.NETWORK_INTERRUPTED
    return SearchQueryOutcome.FAILED
