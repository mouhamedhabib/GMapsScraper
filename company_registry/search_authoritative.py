"""Search-owned SQLite-authoritative coordination for company discovery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Callable
from uuid import uuid4

from company_registry.discovery_adapter import (
    AuthoritativeDiscoveryAdapter,
    DiscoveryDecision,
    DiscoveryMode,
    RegistryUnavailableError,
    parse_discovery_mode,
)
from company_registry.models import (
    Classification,
    IdentityObservation,
    ResolutionAction,
)
from company_registry.normalization import canonical_json, normalize_domain
from company_registry.search_exports import FailureInjector, publish_search_run
from company_registry.query_observability import (
    finish_query_attempt,
    record_discovered_results,
    record_result_classification,
    record_result_outcome,
    start_query_attempt,
)
from company_registry.run_lifecycle import transition_run
from company_registry.search_run_metadata import (
    append_search_authorization_event,
    record_manual_search_import_start_evidence,
    record_search_start_evidence,
)
from company_registry.run_lease import (
    RecoveryCheckpoint,
    acquire_resume_lease,
    heartbeat_run_lease,
    release_run_lease,
)
from company_registry.service import (
    NewCompanyBudgetExhausted,
    QueryBudgetSnapshot,
    QueryNewCompanyBudgetExhausted,
    RunBudgetSnapshot,
    get_query_budget_snapshot,
    get_run_budget_snapshot,
)
from company_registry.shadow import DEFAULT_SHADOW_DATABASE
from utils.provider_authorization import ValidatedProviderAuthorization
from company_registry.storage import DEFAULT_DATABASE, open_registry
from utils.search_query_outcomes import (
    SearchRunOutcome,
    SearchRunStatus,
    derive_search_run_outcome,
)


DEFAULT_AUTHORITATIVE_SEARCH_EXPORT_DIRECTORY = Path("data/authoritative_search")
SEARCH_RESUMABLE_QUERY_STATES = frozenset({
    "PENDING",
    "COMPLETED",
    "NO_RESULTS",
    "VERIFICATION_ABORTED",
    "CONSENT_ABORTED",
    "NETWORK_INTERRUPTED",
    "SEARCH_TIMEOUT",
    "INTERRUPTED",
})


class UnsafeSearchAuthoritativePathError(ValueError):
    """A Search coordinator path violates an authoritative safety boundary."""


class SearchRunExistsError(RuntimeError):
    """A fresh Search run attempted to reuse an existing cross-source run ID."""


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_search_authoritative_paths(
    database: str | Path,
    export_directory: str | Path,
    *,
    mode: str | DiscoveryMode,
) -> tuple[Path, Path]:
    """Apply Search-owned path safety without changing Maps configuration."""
    project = Path(__file__).resolve().parents[1]
    database_path = Path(database).expanduser().resolve()
    export_path = Path(export_directory).expanduser().resolve()
    production_database = (project / DEFAULT_DATABASE).resolve()
    shadow_database = (project / DEFAULT_SHADOW_DATABASE).resolve()
    parse_discovery_mode(mode)

    if database_path == shadow_database:
        raise UnsafeSearchAuthoritativePathError(
            f"Authoritative Search refuses the shadow registry: {database_path}"
        )
    if database_path == production_database:
        raise UnsafeSearchAuthoritativePathError(
            "Authoritative Search production registry activation is not implemented"
        )

    forbidden_outputs = (
        (project / "CSV_FILES").resolve(),
        (project / "exports").resolve(),
        (project / "data" / "reports").resolve(),
    )
    if any(_inside(export_path, protected) for protected in forbidden_outputs):
        raise UnsafeSearchAuthoritativePathError(
            f"Authoritative Search exports must be isolated: {export_path}"
        )
    if export_path == database_path or _inside(database_path, export_path):
        raise UnsafeSearchAuthoritativePathError(
            "Authoritative Search export directory cannot contain the SQLite database"
        )
    return database_path, export_path


def search_observation(
    row: dict,
    *,
    query: str,
    observed_at: str,
) -> IdentityObservation:
    """Build a stable Search observation without sharing Maps fingerprints."""
    name = row.get("company_name") or row.get("title") or row.get("name") or ""
    website = row.get("source_url") or row.get("website") or ""
    domain = normalize_domain(website)
    identity_seed = {
        "name": name,
        "website": website,
        "place_id": row.get("place_id") or row.get("map_place_id") or "",
        "phone": row.get("phone_number") or row.get("phone") or "",
        "address": row.get("address") or "",
    }
    source_key = (
        f"domain:{domain}"
        if domain
        else "identity:" + sha256(
            canonical_json(identity_seed).encode("utf-8")
        ).hexdigest()
    )
    raw = dict(row)
    raw.setdefault("source", "google_search")
    raw.setdefault("source_query", query)
    return IdentityObservation(
        source_system="GOOGLE_SEARCH",
        source_record_key=source_key,
        observed_at=observed_at,
        name=str(name or ""),
        place_id=str(identity_seed["place_id"] or ""),
        website_url=str(website or ""),
        phone=str(identity_seed["phone"] or ""),
        # Query-derived geography is provenance, not a branch address.
        address=str(identity_seed["address"] or ""),
        raw_payload=raw,
    )


@dataclass(frozen=True)
class SearchAuthoritativeOutcome:
    outcome: str
    decision: DiscoveryDecision


class AuthoritativeSearchSession:
    """Coordinate one fresh or explicitly resumed schema-v8 Search run."""

    def __init__(
        self,
        database: str | Path,
        export_directory: str | Path = DEFAULT_AUTHORITATIVE_SEARCH_EXPORT_DIRECTORY,
        *,
        run_configuration_hash: str,
        queries: tuple[str, ...] | list[str],
        new_company_limit: int | None = None,
        max_new_per_query: int | None = None,
        mode: str | DiscoveryMode = DiscoveryMode.AUTHORITATIVE_CANARY,
        run_id: str | None = None,
        resume_run_id: str | None = None,
        lease_seconds: int = 120,
        heartbeat_interval_seconds: float = 40.0,
        lease_owner: str | None = None,
        now_provider: Callable[[], datetime] | None = None,
        run_configuration: dict[str, object] | None = None,
        provider_authorization: ValidatedProviderAuthorization | None = None,
        manual_search_import: bool = False,
    ) -> None:
        if run_id is not None and resume_run_id is not None:
            raise ValueError("run_id and resume_run_id are mutually exclusive")
        parsed_mode = parse_discovery_mode(mode)
        if not parsed_mode.is_authoritative:
            raise ValueError("AuthoritativeSearchSession requires an authoritative mode")
        if lease_seconds < 1:
            raise ValueError("lease_seconds must be >= 1")
        if heartbeat_interval_seconds <= 0:
            raise ValueError("heartbeat_interval_seconds must be > 0")
        if new_company_limit is not None and new_company_limit < 1:
            raise ValueError("new_company_limit must be >= 1 when provided")
        if max_new_per_query is not None and max_new_per_query < 1:
            raise ValueError("max_new_per_query must be >= 1 when provided")
        if (
            len(run_configuration_hash) != 64
            or any(
                character not in "0123456789abcdef"
                for character in run_configuration_hash
            )
        ):
            raise ValueError("run_configuration_hash must be a lowercase SHA-256 digest")
        normalized_queries = tuple(str(query).strip() for query in queries)
        if not normalized_queries or any(not query for query in normalized_queries):
            raise ValueError("queries must contain at least one non-empty query")
        if normalized_queries != tuple(queries):
            raise ValueError("queries must already use the exact normalized IMP-01 text")

        self.mode = parsed_mode
        self.database, self.export_directory = validate_search_authoritative_paths(
            database,
            export_directory,
            mode=self.mode,
        )
        self.is_resume = resume_run_id is not None
        self.run_id = resume_run_id or run_id or f"search-{uuid4()}"
        self.run_configuration_hash = run_configuration_hash
        self.run_configuration = run_configuration
        self.provider_authorization = provider_authorization
        self.manual_search_import = bool(manual_search_import)
        if self.manual_search_import and provider_authorization is not None:
            raise ValueError(
                "manual Search import must not use automated provider authorization"
            )
        if self.manual_search_import and (
            run_configuration is None
            or run_configuration.get("discovery_method") != "MANUAL_SAVED_HTML"
        ):
            raise ValueError(
                "manual Search import requires canonical local-file configuration"
            )
        if provider_authorization is not None:
            expected_event = "RESUME" if self.is_resume else "START"
            if provider_authorization.event_type != expected_event:
                raise ValueError(
                    f"{expected_event} authorization is required for this Search session"
                )
            if provider_authorization.run_id != self.run_id:
                raise ValueError("provider authorization run ID mismatch")
            if run_configuration is None:
                raise ValueError("authorized Search requires canonical run configuration")
        self.queries = normalized_queries
        self.new_company_limit = new_company_limit
        self.max_new_per_query = max_new_per_query
        self.lease_seconds = lease_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.lease_owner = lease_owner or f"search-writer-{uuid4()}"
        self._now = now_provider or (lambda: datetime.now(timezone.utc))
        self.adapter = AuthoritativeDiscoveryAdapter(self.database, mode=self.mode)
        self.export_result: dict | None = None
        self.qualification_result: dict | None = None
        self.qualified_export_results: dict[str, dict] = {}
        self.recovery_checkpoint: RecoveryCheckpoint | None = None
        self._closed = False
        self._heartbeat_stop = Event()
        self._heartbeat_thread: Thread | None = None
        self._heartbeat_error: BaseException | None = None
        self._heartbeat_lock = Lock()
        if self.is_resume:
            self._resume_run()
        else:
            self._create_run()

    def _resume_run(self) -> None:
        """Atomically validate exact persisted state and acquire an eligible run."""
        self.recovery_checkpoint = acquire_resume_lease(
            self.database,
            self.run_id,
            self.lease_owner,
            expected_config_hash=self.run_configuration_hash,
            expected_new_company_limit=self.new_company_limit,
            expected_max_new_per_query=self.max_new_per_query,
            expected_queries=self.queries,
            eligible_statuses=("INTERRUPTED",),
            eligible_query_statuses=SEARCH_RESUMABLE_QUERY_STATES,
            lease_seconds=self.lease_seconds,
            now=self._now(),
            transaction_hook=self._authorize_resume,
        )

    def _authorize_resume(self, connection, recorded_at: str) -> None:
        has_metadata = (
            connection.execute("PRAGMA user_version").fetchone()[0] >= 9
            and connection.execute(
                "SELECT 1 FROM discovery_run_metadata WHERE run_id=?", (self.run_id,),
            ).fetchone() is not None
        )
        if not has_metadata:
            return
        if self.provider_authorization is None:
            raise RuntimeError(
                "schema-v9 Search resume requires a RESUME authorization"
            )
        append_search_authorization_event(
            connection,
            run_id=self.run_id,
            authorization=self.provider_authorization,
            recorded_at=recorded_at,
        )

    def _create_run(self) -> None:
        now_value = self._now()
        now = now_value.isoformat()
        expires = (now_value + timedelta(seconds=self.lease_seconds)).isoformat()
        try:
            connection = open_registry(self.database)
            try:
                connection.execute("BEGIN IMMEDIATE")
                exists = connection.execute(
                    "SELECT 1 FROM discovery_runs WHERE run_id=?", (self.run_id,),
                ).fetchone()
                if exists is not None:
                    raise SearchRunExistsError(
                        f"Run ID {self.run_id!r} already exists; use explicit "
                        "resume_run_id only for an eligible interrupted Search run."
                    )
                connection.execute(
                    """INSERT INTO discovery_runs
                       (run_id, run_type, status, started_at, created_at,
                        new_company_limit, max_new_per_query, run_config_hash,
                        lease_owner, lease_expires_at, heartbeat_at, updated_at)
                       VALUES (?, 'SCRAPE', 'RUNNING', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        self.run_id,
                        now,
                        now,
                        self.new_company_limit,
                        self.max_new_per_query,
                        self.run_configuration_hash,
                        self.lease_owner,
                        expires,
                        now,
                        now,
                    ),
                )
                connection.executemany(
                    """INSERT INTO discovery_run_queries
                       (run_id, query_index, query_text, committed_new_count,
                        created_at, updated_at)
                       VALUES (?, ?, ?, 0, ?, ?)""",
                    [
                        (self.run_id, index, query, now, now)
                        for index, query in enumerate(self.queries)
                    ],
                )
                if self.provider_authorization is not None:
                    record_search_start_evidence(
                        connection,
                        run_id=self.run_id,
                        configuration=self.run_configuration,
                        configuration_hash=self.run_configuration_hash,
                        authorization=self.provider_authorization,
                        recorded_at=now,
                    )
                elif self.manual_search_import:
                    record_manual_search_import_start_evidence(
                        connection,
                        run_id=self.run_id,
                        configuration=self.run_configuration,
                        configuration_hash=self.run_configuration_hash,
                        classifier_version="official-site-v1",
                        recorded_at=now,
                    )
                connection.commit()
            except BaseException:
                if connection.in_transaction:
                    connection.rollback()
                raise
            finally:
                connection.close()
        except SearchRunExistsError:
            raise
        except Exception as error:
            raise RegistryUnavailableError(
                "Authoritative Search initialization failed closed: "
                f"{type(error).__name__}: {error}"
            ) from error

    def heartbeat(self) -> str:
        return heartbeat_run_lease(
            self.database,
            self.run_id,
            self.lease_owner,
            lease_seconds=self.lease_seconds,
            now=self._now(),
        )

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self.heartbeat_interval_seconds):
            try:
                self.heartbeat()
            except BaseException as error:
                with self._heartbeat_lock:
                    self._heartbeat_error = error
                self._heartbeat_stop.set()
                return

    def start_heartbeat(self) -> None:
        """Start Search-owned lease renewal after exact configuration exists."""
        if self._heartbeat_thread is not None:
            return
        self._heartbeat_stop.clear()
        self._heartbeat_thread = Thread(
            target=self._heartbeat_loop,
            name=f"search-registry-lease-{self.run_id}",
            daemon=True,
        )
        self._heartbeat_thread.start()

    def assert_heartbeat_healthy(self) -> None:
        with self._heartbeat_lock:
            error = self._heartbeat_error
        if error is not None:
            raise RegistryUnavailableError(
                f"Search writer lease heartbeat failed for run {self.run_id!r}"
            ) from error

    def _stop_heartbeat(self) -> None:
        self._heartbeat_stop.set()
        if self._heartbeat_thread is not None:
            self._heartbeat_thread.join(
                timeout=max(self.heartbeat_interval_seconds * 2, 1.0)
            )
            if self._heartbeat_thread.is_alive():
                raise RegistryUnavailableError(
                    f"Search heartbeat thread did not stop for run {self.run_id!r}"
                )
            self._heartbeat_thread = None

    def release_lease(self) -> None:
        """Stop renewal, then release only this coordinator's writer token."""
        stop_error = None
        try:
            self._stop_heartbeat()
        except BaseException as error:
            stop_error = error
        try:
            release_run_lease(self.database, self.run_id, self.lease_owner)
        except BaseException as release_error:
            if stop_error is not None:
                raise stop_error from release_error
            raise
        if stop_error is not None:
            raise stop_error

    def _transition(self, target_status: str) -> None:
        self.assert_heartbeat_healthy()
        transition_run(
            self.database,
            self.run_id,
            target_status,
            lease_owner=self.lease_owner,
        )

    def query_status_snapshot(self) -> dict[int, str]:
        """Return the Search query ledger without mutating coordinator state."""
        connection = open_registry(self.database)
        try:
            return {
                int(row["query_index"]): str(row["query_status"])
                for row in connection.execute(
                    "SELECT query_index, query_status "
                    "FROM discovery_run_queries WHERE run_id=? "
                    "ORDER BY query_index",
                    (self.run_id,),
                )
            }
        finally:
            connection.close()

    def derive_run_outcome(self, *, fatal_error: bool = False) -> SearchRunOutcome:
        """Read schema-v8 evidence and derive, without trusting caller counters."""
        connection = open_registry(self.database)
        try:
            query_statuses = tuple(
                str(row["query_status"])
                for row in connection.execute(
                    "SELECT query_status FROM discovery_run_queries "
                    "WHERE run_id=? ORDER BY query_index",
                    (self.run_id,),
                )
            )
            persisted_result_count = int(connection.execute(
                "SELECT count(*) FROM discovery_run_query_results WHERE run_id=?",
                (self.run_id,),
            ).fetchone()[0])
            persisted_decision_count = int(connection.execute(
                "SELECT count(*) FROM discovery_run_decisions WHERE run_id=?",
                (self.run_id,),
            ).fetchone()[0])
        finally:
            connection.close()
        return derive_search_run_outcome(
            query_statuses,
            persisted_result_count=persisted_result_count,
            persisted_decision_count=persisted_decision_count,
            fatal_error=fatal_error,
            durable_target_reached=self.budget_snapshot().exhausted,
        )

    @property
    def closed(self) -> bool:
        return self._closed

    def finalize_outcome(self, outcome: SearchRunOutcome) -> dict | None:
        """Apply one already-derived terminal outcome through fenced lifecycle APIs."""
        if outcome.status in {SearchRunStatus.SUCCESS, SearchRunStatus.PARTIAL}:
            return self.complete(status=outcome.status.value)
        self.fail(outcome.status.value)
        return None

    def start_query(self, query_index: int) -> None:
        try:
            start_query_attempt(
                self.database, self.run_id, query_index, self.lease_owner,
            )
        except Exception as error:
            raise RegistryUnavailableError(
                f"Durable Search query start failed: {type(error).__name__}: {error}"
            ) from error

    def finish_query(self, query_index: int, status: str) -> None:
        try:
            finish_query_attempt(
                self.database, self.run_id, query_index, status, self.lease_owner,
            )
        except Exception as error:
            raise RegistryUnavailableError(
                f"Durable Search query finish failed: {type(error).__name__}: {error}"
            ) from error

    def record_discovered_results(
        self, query_index: int, result_identities: list[str],
    ) -> None:
        try:
            record_discovered_results(
                self.database,
                self.run_id,
                query_index,
                result_identities,
                self.lease_owner,
            )
        except Exception as error:
            raise RegistryUnavailableError(
                "Durable Search result discovery failed: "
                f"{type(error).__name__}: {error}"
            ) from error

    def record_result_outcome(
        self,
        query_index: int,
        result_identity: str,
        *,
        inspected: bool = False,
        outcome: str | None = None,
        rejection_reason: str | None = None,
    ) -> None:
        try:
            record_result_outcome(
                self.database,
                self.run_id,
                query_index,
                result_identity,
                self.lease_owner,
                inspected=inspected,
                outcome=outcome,
                rejection_reason=rejection_reason,
            )
        except Exception as error:
            raise RegistryUnavailableError(
                f"Durable Search result outcome failed: {type(error).__name__}: {error}"
            ) from error

    def record_result_classification(
        self,
        query_index: int,
        result_identity: str,
        classification,
    ) -> None:
        expected_classifier_version = (
            self.provider_authorization.classifier_version
            if self.provider_authorization is not None
            else "official-site-v1" if self.manual_search_import else None
        )
        if classification.classifier_version != expected_classifier_version:
            raise RegistryUnavailableError(
                "Classification version does not match persisted run identity"
            )
        try:
            record_result_classification(
                self.database,
                self.run_id,
                query_index,
                result_identity,
                self.lease_owner,
                classifier_version=classification.classifier_version,
                decision=classification.decision.value,
                reason_codes=classification.reason_codes,
                evidence=classification.evidence,
                evidence_hash=classification.evidence_hash,
            )
        except Exception as error:
            raise RegistryUnavailableError(
                "Durable Search result classification failed: "
                f"{type(error).__name__}: {error}"
            ) from error

    def resolve(
        self,
        observation: IdentityObservation,
        budget=None,
        *,
        query_index: int | None = None,
    ) -> SearchAuthoritativeOutcome:
        """Resolve transactionally; ``budget`` is compatibility-only, never authority."""
        self.assert_heartbeat_healthy()
        try:
            decision = self.adapter.commit(
                self.run_id,
                observation,
                lease_owner=self.lease_owner,
                query_index=query_index,
            )
        except QueryNewCompanyBudgetExhausted:
            return SearchAuthoritativeOutcome(
                "query_limit", self.adapter.preview(observation),
            )
        except NewCompanyBudgetExhausted:
            return SearchAuthoritativeOutcome(
                "limit", self.adapter.preview(observation),
            )

        resolution = decision.resolution
        is_new = (
            resolution.classification is Classification.NEW
            and resolution.action is ResolutionAction.CREATE_COMPANY
            and not resolution.requires_review
        )
        if is_new and decision.newly_committed:
            return SearchAuthoritativeOutcome("new", decision)
        if is_new:
            return SearchAuthoritativeOutcome("same_run", decision)
        return SearchAuthoritativeOutcome(
            {
                Classification.KNOWN: "known",
                Classification.UPDATED: (
                    "branch"
                    if resolution.action is ResolutionAction.CREATE_BRANCH
                    else "updated"
                ),
                Classification.AMBIGUOUS: "ambiguous",
                Classification.QUARANTINED: "quarantined",
                Classification.LEGACY_UNKNOWN: "known",
            }[resolution.classification],
            decision,
        )

    def budget_snapshot(self) -> RunBudgetSnapshot:
        """Read authoritative global NEW capacity directly from SQLite."""
        return get_run_budget_snapshot(self.database, self.run_id)

    def query_budget_snapshot(self, query_index: int) -> QueryBudgetSnapshot:
        """Read authoritative per-query NEW capacity directly from SQLite."""
        return get_query_budget_snapshot(self.database, self.run_id, query_index)

    def complete(
        self,
        *,
        status: str = "SUCCESS",
        failure_injector: FailureInjector | None = None,
    ) -> dict:
        """Publish and verify the Search-owned dataset before terminal status."""
        if self._closed:
            raise RuntimeError(f"Discovery run {self.run_id!r} is already closed")
        if status not in {"SUCCESS", "PARTIAL"}:
            raise ValueError("Completed Search runs must end in SUCCESS or PARTIAL")
        primary_error = None
        try:
            self._transition("FINALIZING")
            publication = publish_search_run(
                self.database,
                self.run_id,
                self.export_directory,
                intended_status=status,
                failure_injector=failure_injector,
            )
            self.export_result = publication
            self.qualification_result = None
            self.qualified_export_results = {}
            if failure_injector:
                failure_injector("after_dataset_verified_before_terminal")
            self._transition(status)
            self._closed = True
            return self.export_result
        except BaseException as error:
            primary_error = error
            self._closed = True
            raise
        finally:
            try:
                self.release_lease()
            except BaseException:
                if primary_error is None:
                    raise

    def fail(self, status: str = "FAILED") -> None:
        if self._closed:
            raise RuntimeError(f"Discovery run {self.run_id!r} is already closed")
        if status not in {"FAILED", "INTERRUPTED"}:
            raise ValueError("Failed Search runs must end in FAILED or INTERRUPTED")
        primary_error = None
        try:
            self._transition(status)
            self._closed = True
        except BaseException as error:
            primary_error = error
            raise
        finally:
            try:
                self.release_lease()
            except BaseException:
                if primary_error is None:
                    raise
