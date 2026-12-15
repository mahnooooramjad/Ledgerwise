"""The role-independent worker at the heart of the Stage 4A runtime.

A worker owns no mutable business state of its own: the policy, the shared
``WindowStore``, the shared ``LedgerState`` and the shared ``ActionExecutor``
are injected.  Everything that changes is changed through those thread-safe
ADTs, so several workers may serve the same record and the same history.

Ingestion contract
------------------
``process_record`` makes the shared ``WindowStore`` the single ingestion point.
An identical duplicate id is accepted once and evaluated; a duplicate id with
different stream, timestamp or fields is a ``ConflictingRecordError`` and is
never silently merged into the stored history.

Action-failure contract
-----------------------
An ``AuditEvent`` is appended only after its rule has edge-fired.  If executing
its actions raises, the worker synthesises a FAILED ``ControlActionResult`` for
every action still pending, so the ledger never keeps an event with silently
unresolved actions.  The returned ``RecordOutcome`` distinguishes successful
processing from successful action execution, and the failure is published in
``failures`` for observers.

Edge triggering
---------------
Assignment 2's evaluator is level-triggered.  The worker calls
``LedgerState.trigger`` for every rule outcome, whether it fired or not, so a
false outcome re-arms the rule and a true outcome fires only on the transition
from armed to true.  Every trigger key is qualified by ``self.role.value``.
Sliding-window aggregate rules (conditions containing a window function call)
use ``"<role>:<rule>"`` so a sustained threshold breach fires once until reset;
window-less per-record rules use ``"<role>:<rule>:<record_id>"`` so duplicate
delivery of one record is suppressed while distinct violating records each
fire.  ``trigger`` is an atomic test-and-set inside ``LedgerState``, so even
16 threads that cross one threshold together create exactly one ``AuditEvent``.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from queue import Queue
from typing import Any

from ledgerwise.agents.action_executor import ActionExecutor
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import ActionStatus, AuditEvent, ControlActionResult, Role, TelemetryRecord
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.dsl.ast import ACTION_TYPES, Action, FuncCall, Policy, Rule, Stream, iter_nodes
from ledgerwise.dsl.evaluator import Evaluator, RuleOutcome

_EVENT_ID_LOCK = threading.Lock()
_EVENT_ID_COUNTER = 0


def _new_event_id(prefix: str) -> str:
    """Returns a process-wide unique event id with ``prefix``.

    Requires: ``prefix`` is a non-empty str.
    Effects: advances the module's event-id counter under a lock.
    Returns: ``"<prefix>-<n>"`` where every call in this process gets a new n.
    Raises: nothing.
    """
    global _EVENT_ID_COUNTER
    with _EVENT_ID_LOCK:
        _EVENT_ID_COUNTER += 1
        number = _EVENT_ID_COUNTER
    return f"{prefix}-{number:06d}"


def _require(condition: bool, clause: str) -> None:
    if not condition:
        raise AssertionError(f"{clause}")


class FailureCategory(Enum):
    """Why a Stage 4A diagnostic was recorded.

    Requires: nothing; members are fixed.
    Effects: none; members are immutable singletons.
    Returns: not applicable (an enumeration).
    Raises: ValueError when looked up by an unknown value.
    """

    INGESTION = "ingestion"
    ACTION = "action"
    WORKER = "worker"


class ConflictingRecordError(ValueError):
    """Two records share an id but differ in stream, timestamp or fields.

    Requires: ``existing`` and ``incoming`` are TelemetryRecords with the same
        non-empty record id.
    Effects: creates the exception; keeps both records for diagnosis.
    Returns: a ValueError subclass suitable for duplicate-id conflicts.
    Raises: nothing.
    """

    def __init__(self, existing: TelemetryRecord, incoming: TelemetryRecord) -> None:
        super().__init__(
            f"record id {incoming.record_id!r} is already stored with different content"
        )
        self.record_id = incoming.record_id
        self.existing = existing
        self.incoming = incoming


@dataclass(frozen=True, slots=True)
class WorkerFailure:
    """One immutable Stage 4A failure diagnostic.

    Requires: ``category`` is a FailureCategory; ``worker`` is a Role;
        ``record_id``, ``error_type`` and ``message`` are non-empty strs;
        ``event_id`` is None or a non-empty str; ``action`` is None or an AST
        action.
    Effects: none; every field is an immutable scalar, enum or AST value.
    Returns: a frozen, hashable diagnostic.
    Raises: TypeError for wrong types; ValueError for an empty required str.
    """

    category: FailureCategory
    worker: Role
    record_id: str
    error_type: str
    message: str
    event_id: str | None = None
    action: Action | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.category, FailureCategory):
            raise TypeError("category must be a FailureCategory")
        if not isinstance(self.worker, Role):
            raise TypeError("worker must be a Role")
        for name in ("record_id", "error_type", "message"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be a str")
            if not value:
                raise ValueError(f"{name} must not be empty")
        if self.event_id is not None and (not isinstance(self.event_id, str) or not self.event_id):
            raise ValueError("event_id must be None or a non-empty str")
        if self.action is not None and not isinstance(self.action, ACTION_TYPES):
            raise TypeError("action must be None or an AST action")


@dataclass(frozen=True, slots=True)
class RecordOutcome:
    """What one role worker did with one telemetry record.

    ``events`` are the newly fired AuditEvents, ``results`` are the action
    results recorded in the ledger, ``failures`` explain anything that went
    wrong, and ``unresolved_actions`` lists actions that still have no result.
    A hardened worker leaves that list empty even after an action raises.

    Requires: every sequence is a tuple of the documented element type.
    Effects: none; immutable value.
    Returns: a frozen, hashable record outcome.
    Raises: TypeError if a sequence has the wrong type; ValueError if
        record_id is empty.
    """

    record_id: str
    events: tuple[AuditEvent, ...]
    results: tuple[ControlActionResult, ...]
    failures: tuple[WorkerFailure, ...]
    unresolved_actions: tuple[Action, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.record_id, str) or not self.record_id:
            raise ValueError("record_id must be a non-empty str")
        for name, kind in (
            ("events", AuditEvent),
            ("results", ControlActionResult),
            ("failures", WorkerFailure),
        ):
            values = getattr(self, name)
            if not isinstance(values, tuple) or not all(isinstance(v, kind) for v in values):
                raise TypeError(f"{name} must be a tuple of {kind.__name__}")
        if not isinstance(self.unresolved_actions, tuple) or not all(
            isinstance(a, ACTION_TYPES) for a in self.unresolved_actions
        ):
            raise TypeError("unresolved_actions must be a tuple of AST actions")

    @property
    def processing_successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff no ingestion or worker-level processing failure occurred.
        Raises: nothing.
        """
        return not any(
            failure.category in (FailureCategory.INGESTION, FailureCategory.WORKER)
            for failure in self.failures
        )

    @property
    def action_successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff every action resolved and none ended FAILED.
        Raises: nothing.
        """
        return not any(failure.category is FailureCategory.ACTION for failure in self.failures) and not (
            self.unresolved_actions
        )

    @property
    def successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff processing and action execution both succeeded.
        Raises: nothing.
        """
        return self.processing_successful and self.action_successful


class BaseAgentWorker(ABC):
    """A thread-safe worker that evaluates one role's policy on every record.

    Abstraction Function (AF):
        AF(_policy, _window_store, _ledger, _executor, _event_prefix,
        _failures) = a worker of role ``role`` that evaluates ``_policy``
        against the shared history ``_window_store``, records newly fired rules
        in ``_ledger`` and carries their actions out through ``_executor``.
        ``_failures`` is the chronological diagnostic history of this worker.

    Representation Invariant (RI):
        1. ``_policy``, ``_window_store``, ``_ledger`` and ``_executor`` are
           the exact objects supplied at construction.
        2. ``_event_prefix`` is a non-empty str.
        3. ``_failures`` is a list whose elements are WorkerFailure values and
           whose ``worker`` equals ``role``.
        4. Every generated event id is process-wide unique.

    Safety from rep exposure: the injected collaborators are exposed as
    read-only properties; ``failures`` returns a tuple; ``RecordOutcome`` is
    frozen and contains only tuples, enums, records and AST values.
    Thread safety: the collaborators are themselves thread-safe, the failure
    list is guarded by ``_failure_lock``, and event ids come from one
    process-wide lock-protected counter.  No other worker state is mutated by
    ``process_record``.  The runtime uses one consumer thread per worker.
    Direct concurrent calls are safe for one identical record id; callers that
    feed distinct records directly must serialise them in non-decreasing
    timestamp order to preserve the append-only ledger contract.

    Requires: ``policy`` is a Policy; ``window_store`` is a WindowStore;
        ``ledger`` is a LedgerState; ``executor`` is an ActionExecutor that
        uses the same ledger; ``event_prefix`` is None or a non-empty str.
    Effects: creates a worker with an empty failure history.
    Returns: a new worker.
    Raises: TypeError for a collaborator of the wrong type or a bad prefix.
    """

    def __init__(
        self,
        policy: Policy,
        window_store: WindowStore,
        ledger: LedgerState,
        executor: ActionExecutor,
        *,
        event_prefix: str | None = None,
    ) -> None:
        if not isinstance(policy, Policy):
            raise TypeError(f"policy must be a Policy, got {type(policy).__name__}")
        if not isinstance(window_store, WindowStore):
            raise TypeError("window_store must be a WindowStore")
        if not isinstance(ledger, LedgerState):
            raise TypeError("ledger must be a LedgerState")
        if not isinstance(executor, ActionExecutor):
            raise TypeError("executor must be an ActionExecutor")
        prefix = event_prefix if event_prefix is not None else self.role.value.upper()
        if not isinstance(prefix, str):
            raise TypeError("event_prefix must be a str or None")
        if not prefix:
            raise ValueError("event_prefix must not be empty")

        self._policy = policy
        self._window_store = window_store
        self._ledger = ledger
        self._executor = executor
        self._evaluator = Evaluator(window_store)
        self._event_prefix = prefix
        self._failure_lock = threading.RLock()
        self._failures: list[WorkerFailure] = []
        self._check_rep()

    # ------------------------------------------------------------ properties

    @property
    @abstractmethod
    def role(self) -> Role:
        """Requires: nothing.
        Returns: the role whose policy this worker evaluates.
        Raises: nothing.
        """

    @property
    def policy(self) -> Policy:
        """Requires: nothing.
        Returns: the policy this worker evaluates.
        Raises: nothing.
        """
        self._check_rep()
        return self._policy

    @property
    def window_store(self) -> WindowStore:
        """Requires: nothing.
        Returns: the shared WindowStore this worker reads.
        Raises: nothing.
        """
        self._check_rep()
        return self._window_store

    @property
    def ledger(self) -> LedgerState:
        """Requires: nothing.
        Returns: the shared LedgerState this worker records into.
        Raises: nothing.
        """
        self._check_rep()
        return self._ledger

    @property
    def executor(self) -> ActionExecutor:
        """Requires: nothing.
        Returns: the shared ActionExecutor this worker uses.
        Raises: nothing.
        """
        self._check_rep()
        return self._executor

    @property
    def failures(self) -> tuple[WorkerFailure, ...]:
        """Requires: nothing.
        Effects: none.
        Returns: this worker's failure diagnostics, oldest first, as a tuple.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        self._check_rep()
        with self._failure_lock:
            self._check_rep()
            try:
                return tuple(self._failures)
            finally:
                self._check_rep()

    # ------------------------------------------------------------ processing

    def process(self, record: TelemetryRecord) -> tuple[AuditEvent, ...]:
        """Evaluates the policy and returns the events that newly fired.

        This compatibility method keeps the original Stage 4A signature.  Use
        ``process_record`` when action diagnostics are needed; failures are
        still recorded in ``failures`` by this call.

        Requires: as ``process_record``.
        Effects: as ``process_record``.
        Returns: the ``events`` of the resulting RecordOutcome.
        Raises: as ``process_record``.
        """
        return self.process_record(record).events

    def process_record(self, record: TelemetryRecord) -> RecordOutcome:
        """Evaluates this role's policy and executes every newly fired rule.

        The record is offered to the shared WindowStore exactly once.  An
        identical duplicate id is treated as already ingested; a conflicting
        duplicate raises ConflictingRecordError.  Every rule outcome is passed
        to LedgerState.trigger so false outcomes re-arm their rule.

        If an action executor raises, every action still pending for that event
        is recorded as FAILED so no action remains unresolved.  Action failures
        are appended to ``failures``; the returned outcome reports processing
        and action success separately.  Per-rule EvaluationError values remain
        non-fatal, matching the existing evaluator contract.

        Requires: ``record`` is a TelemetryRecord.
        Effects: may ingest the record; may append AuditEvents, execute
            actions, record synthesis FAILED results, and append diagnostics.
        Returns: the immutable RecordOutcome for this record.
        Raises: TypeError if ``record`` is not a TelemetryRecord;
            ConflictingRecordError for a duplicate id with different content.
            Unexpected failures of the ledger itself propagate.
        """
        self._check_rep()
        try:
            self._ingest(record)
            events: list[AuditEvent] = []
            results: list[ControlActionResult] = []
            failures: list[WorkerFailure] = []
            unresolved: list[Action] = []

            for outcome in self._evaluator.evaluate(self._policy, record.stream, record):
                # Per-rule EvaluationError values remain non-fatal, as in the
                # Assignment 2 evaluator: another rule may still fire.
                if not self._ledger.trigger(self._trigger_key(record, outcome.rule), outcome.fired):
                    continue

                event = self._event_for(record, outcome)
                self._ledger.append_event(event)
                results.extend(self._execute_event(event, failures))
                unresolved.extend(self._ledger.pending_actions(event.event_id))
                events.append(event)

            if unresolved:
                for action in unresolved:
                    failures.append(
                        WorkerFailure(
                            FailureCategory.WORKER,
                            self.role,
                            record.record_id,
                            "UnresolvedAction",
                            f"action {action} remains pending after execution",
                            action=action,
                        )
                    )

            self._remember(failures)
            return RecordOutcome(
                record.record_id,
                tuple(events),
                tuple(results),
                tuple(failures),
                tuple(unresolved),
            )
        finally:
            self._check_rep()

    def run(self, inbox: Queue[Any], sentinel: object) -> int:
        """Consumes records from one queue until the sentinel arrives.

        This is a standalone helper for running a worker on a caller-owned
        queue; ``LedgerwiseRuntime`` does not call it (its consumer threads
        use ``process_record`` through the runtime's acknowledgement path).
        A failing record is isolated and recorded in ``failures``: its
        exception is not allowed to end the loop or affect another worker.
        Since ``queue.Queue.get`` is FIFO, every record queued before the
        sentinel is processed before shutdown.

        Requires: ``inbox`` is a queue.Queue; ``sentinel`` is the same object
            the producer will enqueue to request shutdown.
        Effects: consumes items from ``inbox``; calls ``process_record`` for
            every item before the sentinel; calls ``inbox.task_done`` for each
            item; appends failures.
        Returns: the number of records consumed before the sentinel.
        Raises: nothing for an exception raised by an individual record; other
            errors from the queue itself propagate.
        """
        self._check_rep()
        processed = 0
        try:
            while True:
                item = inbox.get()
                try:
                    if item is sentinel:
                        break
                    try:
                        self.process_record(item)
                    except Exception as exc:
                        self._remember([self._unexpected_failure(item, exc)])
                    processed += 1
                finally:
                    inbox.task_done()
        finally:
            self._check_rep()
        return processed

    # ------------------------------------------------------------ invariants

    def _check_rep(self) -> None:
        """Asserts every worker RI clause, naming the first broken one."""
        with self._failure_lock:
            _require(isinstance(self._policy, Policy), "BaseAgentWorker RI 1: policy")
            _require(isinstance(self._window_store, WindowStore), "BaseAgentWorker RI 1: window_store")
            _require(isinstance(self._ledger, LedgerState), "BaseAgentWorker RI 1: ledger")
            _require(isinstance(self._executor, ActionExecutor), "BaseAgentWorker RI 1: executor")
            _require(
                isinstance(self._event_prefix, str) and bool(self._event_prefix),
                "BaseAgentWorker RI 2: event_prefix",
            )
            _require(isinstance(self._failures, list), "BaseAgentWorker RI 3: failures is a list")
            _require(
                all(isinstance(f, WorkerFailure) for f in self._failures),
                "BaseAgentWorker RI 3: failures hold WorkerFailure values",
            )
            _require(
                all(f.worker is self.role for f in self._failures),
                "BaseAgentWorker RI 3: failure worker matches role",
            )

    # ------------------------------------------------------------ internals

    def _ingest(self, record: TelemetryRecord) -> None:
        if not isinstance(record, TelemetryRecord):
            raise TypeError(f"expected a TelemetryRecord, got {type(record).__name__}")
        try:
            self._window_store.add(record)
            return
        except ValueError:
            existing = self._stored_record(record.record_id, record.stream)
            if existing is None:
                raise
            if existing == record:
                return
            raise ConflictingRecordError(existing, record) from None

    def _stored_record(self, record_id: str, stream: Stream) -> TelemetryRecord | None:
        """Finds a retained record by id, checking the hot stream first."""
        for stored in self._window_store.records(stream):
            if stored.record_id == record_id:
                return stored
        for other in Stream:
            if other is stream:
                continue
            for stored in self._window_store.records(other):
                if stored.record_id == record_id:
                    return stored
        return None

    def _execute_event(self, event: AuditEvent, failures: list[WorkerFailure]) -> tuple[ControlActionResult, ...]:
        described: set[int] = set()
        try:
            self._executor.execute(event.event_id)
        except Exception as exc:
            for action in self._ledger.pending_actions(event.event_id):
                detail = f"not executed after {type(exc).__name__}: {exc}"
                result = ControlActionResult(
                    event.event_id,
                    action,
                    ActionStatus.FAILED,
                    detail,
                    datetime.now(UTC),
                )
                self._ledger.record_result(result)
                described.add(id(result))
                failures.append(
                    WorkerFailure(
                        FailureCategory.ACTION,
                        self.role,
                        event.record_id,
                        type(exc).__name__,
                        str(exc) or detail,
                        event_id=event.event_id,
                        action=action,
                    )
                )

        recorded = self._ledger.results_for(event.event_id)
        for result in recorded:
            if result.status is ActionStatus.FAILED and id(result) not in described:
                failures.append(
                    WorkerFailure(
                        FailureCategory.ACTION,
                        self.role,
                        event.record_id,
                        "ActionStatus.FAILED",
                        result.detail or "the action executor reported FAILED",
                        event_id=event.event_id,
                        action=result.action,
                    )
                )
        return recorded

    def _unexpected_failure(self, item: object, exc: Exception) -> WorkerFailure:
        record_id = getattr(item, "record_id", None)
        if not isinstance(record_id, str) or not record_id:
            record_id = repr(item)
        category = (
            FailureCategory.INGESTION
            if isinstance(exc, ConflictingRecordError)
            else FailureCategory.WORKER
        )
        return WorkerFailure(
            category,
            self.role,
            record_id,
            type(exc).__name__,
            str(exc) or repr(exc),
        )

    def _remember(self, failures: list[WorkerFailure]) -> None:
        if not failures:
            return
        with self._failure_lock:
            self._failures.extend(failures)

    def _trigger_key(self, record: TelemetryRecord, rule: Rule) -> str:
        """Returns the role-qualified edge-trigger key for one rule on a record."""
        key = f"{self.role.value}:{rule.name}"
        if not any(isinstance(node, FuncCall) for node in iter_nodes(rule.condition)):
            return f"{key}:{record.record_id}"
        return key

    def _event_for(self, record: TelemetryRecord, outcome: RuleOutcome) -> AuditEvent:
        return AuditEvent.from_outcome(_new_event_id(self._event_prefix), self.role, outcome, record)
