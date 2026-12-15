"""The Stage 4A concurrent multi-agent runtime.

The runtime wires the existing components together without changing any of
them:

* one ``StreamSimulator`` supplies the telemetry timeline;
* one shared ``WindowStore`` holds the sliding-window history;
* one shared ``LedgerState`` holds fired events and their results;
* one shared ``ActionExecutor`` carries out the control actions;
* one ``AnalystAgentWorker`` and one ``AuditAgentWorker`` consume records
  through their own ``queue.Queue``.

Concurrency model (producer-consumer)
-------------------------------------
``submit`` is the producer.  It hands the same immutable record to both role
workers, then waits until both consumers have processed it.  One submission is
in flight at a time, which keeps the append-only ledger in record-time order:
the next record cannot be evaluated before both roles finished the current
one.  The two workers still evaluate, trigger and act concurrently for every
record, so the model is genuinely shared-memory concurrency while every
record is ingested exactly once.

Failure model
-------------
Record processing and action execution are reported separately.  Every
``submit`` returns a ``RecordReport`` with the outcomes of both workers and
their diagnostics; the runtime also exposes ``succeeded``, ``failed``,
``failures`` and a read-only snapshot.  ``run`` raises
``RuntimeProcessingError`` after shutdown if any record failed, so it never
silently reports an incomplete batch as successful.

Shutdown uses one private sentinel object per runtime.  ``stop`` enqueues it
behind the records already queued in each worker's FIFO inbox, so workers
drain every queued record first and then leave cleanly.  A worker exception is
caught by its consumer loop, recorded, and never terminates the peer.

Ledger ownership
----------------
A LedgerState is owned by at most one live LedgerwiseRuntime.  Two runtimes
sharing a ledger would share edge-trigger state and could generate competing
event streams, so construction of a second owner raises LedgerOwnershipError.
Ownership lasts until a clean ``join()``/``run()`` completes (every worker
thread has stopped) or the runtime is garbage-collected.  Event ids are also
process-wide unique, so a later runtime cannot collide with an older runtime's
event ids accidentally.
"""

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from types import MappingProxyType
from typing import Any

from ledgerwise.agents.action_executor import ActionExecutor
from ledgerwise.agents.analyst_worker import AnalystAgentWorker
from ledgerwise.agents.audit_worker import AuditAgentWorker
from ledgerwise.agents.base_worker import (
    BaseAgentWorker,
    ConflictingRecordError,
    FailureCategory,
    RecordOutcome,
    WorkerFailure,
)
from ledgerwise.agents.investigator_agent import InvestigatorAgent
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import Role, TelemetryRecord
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.dsl.ast import Stream
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.streaming.simulator import StreamSimulator

_POLICY_DIR = Path(__file__).resolve().parents[2] / "policies"

_LEDGER_OWNERS_LOCK = threading.Lock()
_LEDGER_OWNERS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _load_policy(name: str):
    """Loads one shipped LedgerPolicy file, failing loudly if it is absent."""
    path = _POLICY_DIR / f"{name}.policy"
    return parse_policy(path.read_text(encoding="utf-8")).policy


_ANALYST_POLICY = _load_policy("analyst")
_AUDIT_POLICY = _load_policy("audit")


def _claim_ledger(ledger: LedgerState, runtime: LedgerwiseRuntime) -> None:
    """Claims one ledger for one live runtime, or raises LedgerOwnershipError."""
    with _LEDGER_OWNERS_LOCK:
        reference = _LEDGER_OWNERS.get(ledger)
        owner = reference() if reference is not None else None
        if owner is not None and owner is not runtime:
            raise LedgerOwnershipError(ledger, owner)
        _LEDGER_OWNERS[ledger] = weakref.ref(runtime)


def _release_ledger(ledger: LedgerState, runtime: LedgerwiseRuntime) -> None:
    """Releases one ledger if it is still owned by ``runtime``."""
    with _LEDGER_OWNERS_LOCK:
        reference = _LEDGER_OWNERS.get(ledger)
        if reference is not None and reference() is runtime:
            del _LEDGER_OWNERS[ledger]


class LedgerOwnershipError(RuntimeError):
    """A live runtime already owns the supplied LedgerState.

    Requires: ``ledger`` is a LedgerState and ``owner`` is the live
        LedgerwiseRuntime already using it.
    Effects: creates the exception; keeps ``ledger`` and a weak reference to
        ``owner`` for diagnosis, without keeping the owning runtime alive.
    Returns: a RuntimeError subclass for ownership conflicts.
    Raises: nothing.
    """

    def __init__(self, ledger: LedgerState, owner: LedgerwiseRuntime) -> None:
        super().__init__("the ledger is already owned by another live LedgerwiseRuntime")
        self.ledger = ledger
        self._owner_ref = weakref.ref(owner)

    @property
    def owner(self) -> LedgerwiseRuntime | None:
        """Requires: nothing.
        Returns: the live owning runtime, or None if it has been collected.
        Raises: nothing.
        """
        return self._owner_ref()


class RuntimeProcessingError(RuntimeError):
    """A completed runtime batch contains at least one failed record.

    Requires: ``failures`` is a tuple of WorkerFailure values.
    Effects: creates the exception; exposes an immutable failure tuple.
    Returns: a RuntimeError subclass for failed batches.
    Raises: TypeError if failures is not a tuple of WorkerFailure.
    """

    def __init__(self, failures: tuple[WorkerFailure, ...]) -> None:
        if not isinstance(failures, tuple) or not all(isinstance(f, WorkerFailure) for f in failures):
            raise TypeError("failures must be a tuple of WorkerFailure")
        self.failures = failures
        super().__init__(f"{len(failures)} Stage 4A failure(s) were recorded")


@dataclass(frozen=True, slots=True)
class RecordReport:
    """The hardened result of submitting one record to both role workers.

    Requires: ``record_id`` is a non-empty str; ``worker_count`` is a positive
        int; ``outcomes`` and ``failures`` are tuples of the documented types.
    Effects: none; immutable value.
    Returns: a frozen, hashable record report.
    Raises: TypeError or ValueError for malformed fields.
    """

    record_id: str
    outcomes: tuple[RecordOutcome, ...]
    failures: tuple[WorkerFailure, ...]
    worker_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.record_id, str) or not self.record_id:
            raise ValueError("record_id must be a non-empty str")
        if isinstance(self.worker_count, bool) or not isinstance(self.worker_count, int) or self.worker_count < 1:
            raise ValueError("worker_count must be a positive int")
        if not isinstance(self.outcomes, tuple) or not all(isinstance(o, RecordOutcome) for o in self.outcomes):
            raise TypeError("outcomes must be a tuple of RecordOutcome")
        if not isinstance(self.failures, tuple) or not all(isinstance(f, WorkerFailure) for f in self.failures):
            raise TypeError("failures must be a tuple of WorkerFailure")

    @property
    def processing_successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff every worker ingested and evaluated without failure.
        Raises: nothing.
        """
        return (
            len(self.outcomes) == self.worker_count
            and not any(
                failure.category in (FailureCategory.INGESTION, FailureCategory.WORKER)
                for failure in self.failures
            )
            and all(outcome.processing_successful for outcome in self.outcomes)
        )

    @property
    def action_successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff every fired action resolved and none ended FAILED.
        Raises: nothing.
        """
        return (
            len(self.outcomes) == self.worker_count
            and not any(failure.category is FailureCategory.ACTION for failure in self.failures)
            and all(outcome.action_successful for outcome in self.outcomes)
        )

    @property
    def successful(self) -> bool:
        """Requires: nothing.
        Returns: True iff both processing and action execution succeeded.
        Raises: nothing.
        """
        return (
            len(self.outcomes) == self.worker_count
            and not self.failures
            and all(outcome.successful for outcome in self.outcomes)
        )


class _Arrival:
    """A one-shot count-down that also collects both workers' outcomes."""

    __slots__ = ("_remaining", "_event", "_lock", "_outcomes", "_failures")

    def __init__(self, parties: int) -> None:
        if isinstance(parties, bool) or not isinstance(parties, int) or parties < 1:
            raise ValueError("parties must be a positive int")
        self._remaining = parties
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._outcomes: list[RecordOutcome] = []
        self._failures: list[WorkerFailure] = []

    def arrive(self, outcome: RecordOutcome | None, failure: WorkerFailure | None) -> None:
        """Marks one consumer done and stores its outcome or failure."""
        with self._lock:
            if outcome is not None:
                self._outcomes.append(outcome)
            if failure is not None:
                self._failures.append(failure)
            self._remaining -= 1
            if self._remaining <= 0:
                self._event.set()

    def wait(self, timeout: float) -> bool:
        """Waits for every consumer or the timeout; returns whether all arrived."""
        return self._event.wait(timeout)

    def outcomes(self) -> tuple[RecordOutcome, ...]:
        """Returns the collected outcomes as an immutable tuple."""
        with self._lock:
            return tuple(self._outcomes)

    def failures(self) -> tuple[WorkerFailure, ...]:
        """Returns the collected runtime-level failures as an immutable tuple."""
        with self._lock:
            return tuple(self._failures)


@dataclass(frozen=True, slots=True)
class _WorkItem:
    """One record plus the acknowledgement shared by both role workers."""

    record: TelemetryRecord
    arrival: _Arrival


class LedgerwiseRuntime:
    """The Stage 4A orchestrator for the analyst and audit worker threads.

    Abstraction Function (AF):
        AF(_simulator, _window_store, _ledger, _executor, _analyst, _audit,
        _processed, _succeeded, _failed, _failures) = a runtime that replays
        ``_simulator``'s timeline into the shared history and ledger through
        the two role workers.  ``_processed`` is every acknowledged record;
        ``_succeeded`` and ``_failed`` partition it by report success; and
        ``_failures`` holds failures raised outside a worker's returned
        outcome.

    Representation Invariant (RI):
        1. ``_window_store``, ``_ledger`` and ``_executor`` are the exact
           shared collaborators supplied or created at construction.
        2. ``_workers`` is the tuple ``(_analyst, _audit)`` and every worker
           shares those three collaborators.
        3. ``_processed == _succeeded + _failed`` and all three are >= 0.
        4. If ``_started`` is False, ``_inboxes`` and ``_threads`` are empty.
        5. If ``_started`` is True, both queues exist and both threads have
           been started exactly once.
        6. Once ``_stopped`` is True no new record can be submitted.
        7. ``_failures`` holds only WorkerFailure values for this runtime's
           two roles.

    Safety from rep exposure: collaborators are read-only properties; the
    workers tuple is immutable; ``snapshot`` returns a ``MappingProxyType``
    of tuples; ``failures`` returns a new tuple.  No caller receives an inbox,
    a thread or an internal list.

    Thread safety: ``_state_lock`` guards the lifecycle flags, queues,
    threads, counters and runtime-level failures.  ``_submission_lock``
    serialises producers.  The shared WindowStore, LedgerState, ActionExecutor
    and each worker's own failure lock provide their internal synchronization.

    Requires: ``simulator`` is a StreamSimulator; ``window_store`` is None or
        a WindowStore; ``ledger`` is None or a LedgerState not owned by another
        live runtime; ``executor`` is None or an ActionExecutor using
        ``ledger``; ``investigator`` is None or an InvestigatorAgent used when
        the executor is created; ``ack_timeout`` is a positive number of
        seconds.
    Effects: creates empty shared history/ledger when not supplied; creates
        the two role workers; claims ledger ownership; starts no thread.
    Returns: a new LedgerwiseRuntime.
    Raises: TypeError for wrong collaborator types; ValueError for a
        non-positive ``ack_timeout`` or ``executor`` without ``ledger``;
        LedgerOwnershipError if another live runtime already owns the ledger.
    """

    def __init__(
        self,
        simulator: StreamSimulator,
        *,
        window_store: WindowStore | None = None,
        ledger: LedgerState | None = None,
        executor: ActionExecutor | None = None,
        investigator: InvestigatorAgent | None = None,
        ack_timeout: float = 60.0,
    ) -> None:
        if not isinstance(simulator, StreamSimulator):
            raise TypeError("simulator must be a StreamSimulator")
        if window_store is not None and not isinstance(window_store, WindowStore):
            raise TypeError("window_store must be a WindowStore or None")
        if ledger is not None and not isinstance(ledger, LedgerState):
            raise TypeError("ledger must be a LedgerState or None")
        if executor is not None and not isinstance(executor, ActionExecutor):
            raise TypeError("executor must be an ActionExecutor or None")
        if executor is not None and ledger is None:
            raise ValueError("ledger is required when executor is supplied")
        if isinstance(ack_timeout, bool) or not isinstance(ack_timeout, (int, float)) or ack_timeout <= 0:
            raise ValueError("ack_timeout must be a positive number")

        self._simulator = simulator
        self._window_store = WindowStore() if window_store is None else window_store
        self._ledger = LedgerState() if ledger is None else ledger
        self._executor = (
            ActionExecutor(self._ledger, investigator=investigator) if executor is None else executor
        )
        self._analyst = AnalystAgentWorker(
            policy=_ANALYST_POLICY,
            window_store=self._window_store,
            ledger=self._ledger,
            executor=self._executor,
        )
        self._audit = AuditAgentWorker(
            policy=_AUDIT_POLICY,
            window_store=self._window_store,
            ledger=self._ledger,
            executor=self._executor,
        )
        self._workers: tuple[BaseAgentWorker, ...] = (self._analyst, self._audit)
        self._ack_timeout = float(ack_timeout)
        self._sentinel = object()
        self._state_lock = threading.RLock()
        self._submission_lock = threading.Lock()
        self._inboxes: list[Queue[Any]] = []
        self._threads: list[threading.Thread] = []
        self._started = False
        self._stopped = False
        self._processed = 0
        self._succeeded = 0
        self._failed = 0
        self._failures: list[WorkerFailure] = []
        _claim_ledger(self._ledger, self)
        self._check_rep()

    # ------------------------------------------------------------ observers

    @property
    def window_store(self) -> WindowStore:
        """Requires: nothing.
        Returns: the shared WindowStore.
        Raises: nothing.
        """
        self._check_rep()
        return self._window_store

    @property
    def ledger(self) -> LedgerState:
        """Requires: nothing.
        Returns: the shared LedgerState.
        Raises: nothing.
        """
        self._check_rep()
        return self._ledger

    @property
    def executor(self) -> ActionExecutor:
        """Requires: nothing.
        Returns: the shared ActionExecutor.
        Raises: nothing.
        """
        self._check_rep()
        return self._executor

    @property
    def workers(self) -> tuple[BaseAgentWorker, ...]:
        """Requires: nothing.
        Returns: the analyst and audit workers as an immutable tuple.
        Raises: nothing.
        """
        self._check_rep()
        return self._workers

    @property
    def processed(self) -> int:
        """Requires: nothing.
        Returns: how many records both workers have acknowledged.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._state_lock:
            self._check_rep()
            return self._processed

    @property
    def succeeded(self) -> int:
        """Requires: nothing.
        Returns: how many acknowledged records fully succeeded.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._state_lock:
            self._check_rep()
            return self._succeeded

    @property
    def failed(self) -> int:
        """Requires: nothing.
        Returns: how many acknowledged records had any failure.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._state_lock:
            self._check_rep()
            return self._failed

    @property
    def failures(self) -> tuple[WorkerFailure, ...]:
        """Requires: nothing.
        Effects: none.
        Returns: runtime-level and worker-level diagnostics, as a tuple.
        Raises: nothing (AssertionError only if a rep is corrupted).
        """
        return self._all_failures()

    def snapshot(self) -> MappingProxyType:
        """Builds a detached, read-only view for observers and the future UI.

        Requires: nothing.
        Effects: none; reads the shared ADTs only.
        Returns: a MappingProxyType with ``processed``, ``succeeded``,
            ``failed`` (ints), ``events`` (tuple of AuditEvent), ``records``
            (tuple of every retained TelemetryRecord, oldest first) and
            ``failures`` (tuple of WorkerFailure).  Counters are read under
            the state lock before events and records are read, so counters
            and events may be observed at adjacent moments rather than one
            single atomic instant.
        Raises: AssertionError only if a shared ADT's rep is corrupted.
        """
        with self._state_lock:
            self._check_rep()
            processed = self._processed
            succeeded = self._succeeded
            failed = self._failed
            failures = self._all_failures()
        events = self._ledger.events()
        records = tuple(
            sorted(
                (record for stream in Stream for record in self._window_store.records(stream)),
                key=lambda record: (record.timestamp, record.record_id),
            )
        )
        return MappingProxyType(
            {
                "processed": processed,
                "succeeded": succeeded,
                "failed": failed,
                "events": events,
                "records": records,
                "failures": failures,
            }
        )

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Creates the two inboxes and starts one consumer thread per worker.

        Requires: the runtime has not been started and has not been stopped.
        Effects: creates two queue.Queue inboxes and two daemon threads.
        Returns: None.
        Raises: RuntimeError if already started or stopped.
        """
        with self._state_lock:
            self._check_rep()
            if self._started:
                raise RuntimeError("the runtime has already been started")
            if self._stopped:
                raise RuntimeError("the runtime has been stopped")
            self._inboxes = [Queue() for _ in self._workers]
            self._threads = [
                threading.Thread(
                    target=self._consume,
                    args=(worker, inbox),
                    name=f"ledgerwise-{worker.role.value}",
                    daemon=True,
                )
                for worker, inbox in zip(self._workers, self._inboxes, strict=True)
            ]
            self._started = True
            for thread in self._threads:
                thread.start()
            self._check_rep()

    def submit(self, record: TelemetryRecord) -> RecordReport:
        """Hands one record to both role workers and waits for both to finish.

        Requires: the runtime is running, ``record`` is a TelemetryRecord,
            and no other submit call is waiting (the submission lock enforces
            one record in flight).
        Effects: queues the record once per worker; both workers ingest,
            evaluate, trigger and execute it; updates the processed/success/
            failure counters.
        Returns: the immutable RecordReport for this record.
        Raises: TypeError if ``record`` is not a TelemetryRecord;
            RuntimeError if not started, already stopped, or the workers do
            not acknowledge within ``ack_timeout`` seconds.  After a timeout
            the runtime is permanently stopped/poisoned and cannot accept any
            further submissions.
        """
        if not isinstance(record, TelemetryRecord):
            raise TypeError(f"expected a TelemetryRecord, got {type(record).__name__}")
        with self._submission_lock:
            with self._state_lock:
                self._check_rep()
                if not self._started:
                    raise RuntimeError("the runtime has not been started")
                if self._stopped:
                    raise RuntimeError("the runtime has been stopped")
                arrival = _Arrival(len(self._workers))
                for inbox in self._inboxes:
                    inbox.put(_WorkItem(record, arrival))
            if not arrival.wait(self._ack_timeout):
                message = (
                    f"workers did not acknowledge record {record.record_id!r} "
                    f"within {self._ack_timeout:g}s"
                )
                failure = WorkerFailure(
                    FailureCategory.WORKER,
                    self._workers[0].role,
                    record.record_id,
                    "TimeoutError",
                    message,
                )
                with self._state_lock:
                    was_stopped = self._stopped
                    self._stopped = True
                    self._failures.append(failure)
                    if not was_stopped and self._started:
                        for inbox in self._inboxes:
                            inbox.put(self._sentinel)
                    self._check_rep()
                raise RuntimeError(message)

            outcomes = arrival.outcomes()
            failures = arrival.failures() + tuple(
                failure for outcome in outcomes for failure in outcome.failures
            )
            report = RecordReport(record.record_id, outcomes, failures, len(self._workers))
            with self._state_lock:
                self._processed += 1
                if report.successful:
                    self._succeeded += 1
                else:
                    self._failed += 1
                self._check_rep()
            return report

    def stop(self) -> None:
        """Requests graceful shutdown by queueing the sentinel behind records.

        Calling ``stop`` more than once is harmless.  A sentinel is placed at
        the end of each FIFO inbox, so a worker processes every record queued
        before it and then exits.

        Requires: nothing.
        Effects: marks the runtime stopped; enqueues one sentinel per worker
            when the runtime was started.
        Returns: None.
        Raises: nothing.
        """
        with self._state_lock:
            self._check_rep()
            if self._stopped:
                return
            self._stopped = True
            if self._started:
                for inbox in self._inboxes:
                    inbox.put(self._sentinel)
            self._check_rep()

    def join(self, timeout: float | None = None) -> bool:
        """Waits for both worker threads to stop.

        Requires: ``timeout`` is None or a non-negative number of seconds.
        Effects: joins the worker threads, respecting one shared deadline.
        Returns: True iff every worker thread has stopped.
        Raises: ValueError if ``timeout`` is negative or not a number.
        """
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout < 0:
                raise ValueError("timeout must be None or a non-negative number")
        with self._state_lock:
            self._check_rep()
            threads = tuple(self._threads)
            started = self._started
            stopped_flag = self._stopped
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        for thread in threads:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            thread.join(remaining)
        stopped = all(not thread.is_alive() for thread in threads)
        if stopped and (started or stopped_flag):
            _release_ledger(self._ledger, self)
        self._check_rep()
        return stopped

    def run(self, records: Iterable[TelemetryRecord] | None = None) -> int:
        """Starts, replays a batch to completion, stops and waits for workers.

        Requires: the runtime has not been used before; ``records`` is None
            (use the simulator timeline) or an iterable of TelemetryRecord.
        Effects: starts and stops the workers; ingests and processes every
            supplied record; all actions and investigations are settled before
            this method returns.
        Returns: the number of records submitted.
        Raises: TypeError/RuntimeError as ``start``, ``submit`` or ``join``;
            RuntimeProcessingError after shutdown if any record failed.
        """
        batch = self._simulator.records() if records is None else records
        self.start()
        submitted = 0
        try:
            for record in batch:
                self.submit(record)
                submitted += 1
        finally:
            self.stop()
            stopped = self.join(timeout=self._ack_timeout)
        if not stopped:
            raise RuntimeError("workers did not stop after the shutdown sentinel")
        self._check_rep()
        if self.failed:
            raise RuntimeProcessingError(self.failures)
        return submitted

    # ------------------------------------------------------------ invariants

    def _check_rep(self) -> None:
        """Asserts every runtime RI clause, naming the first broken one."""
        with self._state_lock:
            _require(isinstance(self._window_store, WindowStore), "LedgerwiseRuntime RI 1: window_store")
            _require(isinstance(self._ledger, LedgerState), "LedgerwiseRuntime RI 1: ledger")
            _require(isinstance(self._executor, ActionExecutor), "LedgerwiseRuntime RI 1: executor")
            _require(
                isinstance(self._workers, tuple)
                and len(self._workers) == 2
                and self._workers == (self._analyst, self._audit),
                "LedgerwiseRuntime RI 2: workers tuple",
            )
            _require(
                all(
                    worker.window_store is self._window_store
                    and worker.ledger is self._ledger
                    and worker.executor is self._executor
                    for worker in self._workers
                ),
                "LedgerwiseRuntime RI 2: workers share collaborators",
            )
            _require(
                isinstance(self._processed, int)
                and isinstance(self._succeeded, int)
                and isinstance(self._failed, int)
                and self._processed >= 0
                and self._succeeded >= 0
                and self._failed >= 0,
                "LedgerwiseRuntime RI 3: counters non-negative",
            )
            _require(
                self._processed == self._succeeded + self._failed,
                "LedgerwiseRuntime RI 3: processed partitions into succeeded and failed",
            )
            _require(
                isinstance(self._inboxes, list) and isinstance(self._threads, list),
                "LedgerwiseRuntime RI 4/5: lifecycle containers",
            )
            if not self._started:
                _require(not self._inboxes and not self._threads, "LedgerwiseRuntime RI 4: not started is empty")
            else:
                _require(
                    len(self._inboxes) == len(self._workers) and len(self._threads) == len(self._workers),
                    "LedgerwiseRuntime RI 5: one inbox and thread per worker",
                )
                _require(
                    all(isinstance(thread, threading.Thread) for thread in self._threads),
                    "LedgerwiseRuntime RI 5: threads are Threads",
                )
                _require(
                    all(thread.ident is not None for thread in self._threads),
                    "LedgerwiseRuntime RI 5: every thread was started",
                )
            _require(isinstance(self._stopped, bool), "LedgerwiseRuntime RI 6: stopped flag")
            _require(
                isinstance(self._failures, list) and all(isinstance(f, WorkerFailure) for f in self._failures),
                "LedgerwiseRuntime RI 7: runtime failures",
            )
            _require(
                all(f.worker in (Role.ANALYST, Role.AUDIT) for f in self._failures),
                "LedgerwiseRuntime RI 7: failure worker identity",
            )

    # ------------------------------------------------------------ internals

    def _all_failures(self) -> tuple[WorkerFailure, ...]:
        with self._state_lock:
            self._check_rep()
            runtime_failures = tuple(self._failures)
            workers = self._workers
        worker_failures = tuple(failure for worker in workers for failure in worker.failures)
        return runtime_failures + worker_failures

    def _consume(self, worker: BaseAgentWorker, inbox: Queue[Any]) -> None:
        """Runs one worker until the sentinel; never lets a record kill it."""
        while True:
            item = inbox.get()
            try:
                if item is self._sentinel:
                    return
                outcome: RecordOutcome | None = None
                failure: WorkerFailure | None = None
                try:
                    outcome = worker.process_record(item.record)
                except Exception as exc:  # isolate failures without swallowing process exits
                    category = (
                        FailureCategory.INGESTION
                        if isinstance(exc, ConflictingRecordError)
                        else FailureCategory.WORKER
                    )
                    failure = WorkerFailure(
                        category,
                        worker.role,
                        item.record.record_id,
                        type(exc).__name__,
                        str(exc) or repr(exc),
                    )
                    with self._state_lock:
                        self._failures.append(failure)
                finally:
                    item.arrival.arrive(outcome, failure)
            finally:
                inbox.task_done()


def _require(condition: bool, clause: str) -> None:
    if not condition:
        raise AssertionError(clause)
