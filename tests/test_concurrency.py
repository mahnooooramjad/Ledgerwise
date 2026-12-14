"""Partition tests for Stage 4A: the concurrent multi-agent runtime.

This file is written *before* the implementation, as Stage 4A requires.  It
therefore fixes the public surface that the implementation has to provide:

``ledgerwise.agents.base_worker.BaseAgentWorker``
    The role-independent worker.  Constructed with keyword arguments
    ``policy``, ``window_store``, ``ledger``, ``executor``; exposes read-only
    ``role``, ``policy``, ``window_store``, ``ledger`` and ``executor``.

    ``process(record)``
        Ingests one TelemetryRecord into the shared WindowStore exactly once
        (delivering the same record id again is treated as already ingested),
        evaluates the worker's policy on the record, edge-triggers each rule
        through LedgerState.trigger, appends an AuditEvent for every newly
        fired rule, executes its actions through ActionExecutor, and returns
        the newly created events as a tuple.

    ``run(inbox, sentinel)``
        Consumes a ``queue.Queue`` until the sentinel object is received,
        calls ``process`` for every record before it, and returns the number
        of records processed.  It must not consume anything after the
        sentinel.

``ledgerwise.agents.analyst_worker.AnalystAgentWorker`` /
``ledgerwise.agents.audit_worker.AuditAgentWorker``
    Concrete workers with ``role`` ANALYST and AUDIT respectively.

``ledgerwise.agents.runtime.LedgerwiseRuntime``
    Constructed with ``simulator`` and optional ``window_store``, ``ledger``,
    ``executor`` and ``investigator`` keyword arguments.  Exposes read-only
    ``window_store``, ``ledger``, ``executor``, ``workers`` (a tuple) and
    ``processed``, plus ``start()``, ``submit(record)``, ``stop()``,
    ``join(timeout)`` (True when every worker stopped), ``run(records=None)``
    (returns the number submitted) and ``snapshot()``.

    ``snapshot()`` is a read-only mapping with at least ``processed`` (int),
    ``events`` (tuple of AuditEvent) and ``records`` (tuple of every retained
    TelemetryRecord).

Testing strategy (equivalence partitions)
-----------------------------------------
Producer-consumer lifecycle
- queue content: empty / one record / many records / records after sentinel.
- shutdown: sentinel drains everything before it / records after it are left /
  runtime start-submit-stop-join completes without deadlock or loss.
- input size: zero records (boundary) / the full 89-record simulator timeline.

Shared state and roles
- both role workers consume the same payments record: each applies only its
  own policy, both use the one shared WindowStore and LedgerState.
- event ownership: analyst events carry Role.ANALYST, audit Role.AUDIT.

Atomic edge-triggering
- first true condition (fires) / repeated true (silent) / false (re-arms) /
  true after a false (fires again).
- 16 threads on a barrier crossing one threshold: exactly one event.
- same record delivered twice: one ingestion, one event.

Actions and investigations
- all five business controls exercised by the real simulator: HOLD, REORDER,
  SUSPEND, QUARANTINE, ESCALATE.
- DRILLDOWN and EXPLAIN are handed to the investigator and produce reports;
  every event action has a result and no action remains pending.
- no investigator configured: investigations are skipped, not lost silently.

Stress and invariants
- 8 replays of the simulator timeline through two worker threads: every
  record ingested once, each of the 14 rules fires once per replay,
  WindowStore/LedgerState/ActionExecutor reps pass _check_rep().
- malformed records produce evaluation errors but do not kill the worker.
- worker and runtime _check_rep() accept valid state and reject corruption.

Representation exposure
- runtime workers, records, events and snapshot are tuples / read-only
  mappings; mutating a snapshot cannot change the runtime.
- failure diagnostics, worker failure tuples and RecordOutcome are immutable.

Hardening partitions
- action returns FAILED / action raises part-way: remaining actions are
  recorded FAILED, no action stays unresolved, the failure is published.
- runtime.run raises RuntimeProcessingError after a failed batch; explicit
  start/submit returns a failed RecordReport and exposes succeeded/failed.
- worker exception isolation: the peer continues, shutdown completes, the
  runtime records a WORKER diagnostic and a failed record.
- duplicate ids: identical duplicate accepted once / conflicting duplicate
  rejected / two threads racing with conflicting content produce one winner.
- ledger ownership: sequential and concurrent attempts by two runtimes to use
  one ledger are rejected with LedgerOwnershipError.

Failure partitions
- a non-TelemetryRecord is rejected with TypeError.
- submit after stop is rejected with RuntimeError.

All tests are expected to FAIL before Stage 4A is implemented: the helper
below imports the four new modules and reports exactly which one is missing.
"""

from __future__ import annotations

import dataclasses
import importlib
import queue
import threading
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import read_policy
from ledgerwise.agents.action_executor import ActionExecutor
from ledgerwise.agents.investigator_agent import (
    EXPLAIN_SUBJECTS,
    InvestigationReport,
    InvestigatorAgent,
    OfflineBackend,
)
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import ActionStatus, AuditEvent, Role, TelemetryRecord
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.dsl.ast import FuncCall, SimpleAction, Stream, TargetedAction, Verb, iter_nodes
from ledgerwise.dsl.evaluator import Evaluator
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.streaming.simulator import StreamSimulator

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
FIXED_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
REPETITIONS = 8

POLICIES = (
    (Role.ANALYST, parse_policy(read_policy("analyst")).policy),
    (Role.AUDIT, parse_policy(read_policy("audit")).policy),
)
ALL_RULES = POLICIES[0][1].rule_names + POLICIES[1][1].rule_names


# ---------------------------------------------------------------- Stage 4A API


def stage_4a() -> SimpleNamespace:
    """Imports the four Stage 4A modules, or fails saying which one is absent."""
    modules: dict[str, object] = {}
    missing: tuple[str, ModuleNotFoundError] | None = None
    for short, module_name in (
        ("base", "ledgerwise.agents.base_worker"),
        ("analyst", "ledgerwise.agents.analyst_worker"),
        ("audit", "ledgerwise.agents.audit_worker"),
        ("runtime", "ledgerwise.agents.runtime"),
    ):
        try:
            modules[short] = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            missing = (module_name, exc)
            break
    if missing is not None:
        pytest.fail(
            f"Stage 4A is not implemented yet: cannot import {missing[0]!r} "
            f"({missing[1]}). This failure is expected on feature/concurrent-runtime "
            "before the workers and runtime are added.",
            pytrace=False,
        )
    return SimpleNamespace(**modules)


# ---------------------------------------------------------------- helpers


def payment_record(
    record_id: str,
    at: timedelta = timedelta(0),
    *,
    amount: float = 100.0,
    vendor_id: int = 42,
    overdue_invoices: int = 1,
    overdue_amount: float = 1000.0,
    is_weekend: int = 0,
) -> TelemetryRecord:
    """A payment record with all fields the two payment policies read."""
    return TelemetryRecord(
        Stream.PAYMENTS,
        START + at,
        record_id,
        {
            "vendor_id": vendor_id,
            "amount": amount,
            "overdue_invoices": overdue_invoices,
            "overdue_amount": overdue_amount,
            "is_weekend": is_weekend,
        },
    )


def components(investigator=None) -> tuple[WindowStore, LedgerState, ActionExecutor]:
    """A fresh store, ledger and executor sharing one ledger."""
    store = WindowStore()
    ledger = LedgerState()
    executor = ActionExecutor(ledger, investigator=investigator, clock=lambda: FIXED_NOW)
    return store, ledger, executor


def make_worker(api: SimpleNamespace, kind: str, store: WindowStore, ledger: LedgerState, executor: ActionExecutor):
    """Builds one role worker with the agreed keyword arguments."""
    policy = dict(POLICIES)[Role.ANALYST if kind == "analyst" else Role.AUDIT]
    cls = api.analyst.AnalystAgentWorker if kind == "analyst" else api.audit.AuditAgentWorker
    return cls(policy=policy, window_store=store, ledger=ledger, executor=executor)


class RecordingInvestigator:
    """A deterministic stand-in for InvestigatorAgent; records reports in memory."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._reports: list[InvestigationReport] = []

    def investigate(self, event: AuditEvent, action) -> InvestigationReport:
        if isinstance(action, TargetedAction) and action.verb is Verb.DRILLDOWN:
            subject = action.target
        elif isinstance(action, SimpleAction) and action.verb is Verb.EXPLAIN:
            subject = EXPLAIN_SUBJECTS[event.stream]
        else:
            raise ValueError(f"not an investigation: {action}")
        report = InvestigationReport(
            event_id=event.event_id,
            rule_name=event.rule_name,
            trigger=action.verb,
            subject=subject,
            root_causes=(),
            trace=None,
            exchanges=(),
            documents=(),
            charts=(),
            summary=f"{action.verb.value} {subject} (test investigator)",
            rounds_used=0,
            wrapped_up=True,
        )
        with self._lock:
            self._reports.append(report)
        return report

    def reports(self) -> tuple[InvestigationReport, ...]:
        with self._lock:
            return tuple(self._reports)


class ExplodingInvestigator:
    """An investigator whose failure must not leave an action unresolved."""

    def investigate(self, event: AuditEvent, action) -> InvestigationReport:
        raise RuntimeError("investigator exploded")


def sequential_baseline(records: Sequence[TelemetryRecord], investigator=None):
    """Replays records in one thread with the real evaluator/ledger/executor."""
    store, ledger, executor = components(investigator)
    evaluator = Evaluator(store)
    for record in records:
        store.add(record)
        for role, policy in POLICIES:
            for outcome in evaluator.evaluate(policy, record.stream, record):
                if outcome.fired:
                    event = AuditEvent.from_outcome(f"BASE-{len(ledger) + 1:05d}", role, outcome, record)
                    ledger.append_event(event)
                    executor.execute(event.event_id)
    return store, ledger, executor


def run_runtime(api: SimpleNamespace, records: Sequence[TelemetryRecord], investigator=None):
    """Builds a runtime over injected components and runs one batch to completion."""
    store, ledger, executor = components(investigator)
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )
    processed = runtime.run(records)
    return runtime, processed


def event_key(event: AuditEvent) -> tuple:
    """An event identity that ignores generated event ids and ordering."""
    return (event.rule_name, event.role, event.record_id, event.fired_at, event.actions)


def notification_key(notification) -> tuple:
    return (notification.verb, notification.severity, notification.channel, notification.message)


def analysis_key(report) -> tuple:
    return (report.rule_name, report.trigger, report.subject)


# ================================================================ API shape


def test_stage_4a_public_types_exist_and_share_one_base_class() -> None:
    api = stage_4a()
    assert isinstance(api.base.BaseAgentWorker, type)
    assert issubclass(api.analyst.AnalystAgentWorker, api.base.BaseAgentWorker)
    assert issubclass(api.audit.AuditAgentWorker, api.base.BaseAgentWorker)
    assert api.runtime.LedgerwiseRuntime.__module__ == "ledgerwise.agents.runtime"


def test_workers_keep_their_role_and_the_injected_shared_components() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    analyst = make_worker(api, "analyst", store, ledger, executor)
    audit = make_worker(api, "audit", store, ledger, executor)

    assert analyst.role is Role.ANALYST and audit.role is Role.AUDIT
    assert analyst.policy is POLICIES[0][1] and audit.policy is POLICIES[1][1]
    for worker in (analyst, audit):
        assert worker.window_store is store
        assert worker.ledger is ledger
        assert worker.executor is executor


# ================================================================ producer-consumer


def test_worker_run_drains_every_record_before_the_sentinel() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    records = [
        payment_record(f"PAY-{i:04d}", timedelta(minutes=i), amount=1000.0 + 3 * i, vendor_id=200 + i)
        for i in range(100)
    ]
    inbox: queue.Queue[object] = queue.Queue()
    for record in records:
        inbox.put(record)
    sentinel = object()
    inbox.put(sentinel)

    result: dict[str, object] = {}

    def consume() -> None:
        result["count"] = worker.run(inbox, sentinel)

    thread = threading.Thread(target=consume, daemon=True)
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive(), "worker.run blocked instead of stopping at the sentinel"
    assert result["count"] == len(records)
    assert inbox.empty()
    assert len(store) == len(records)
    ledger._check_rep()


def test_worker_run_on_an_empty_queue_stops_immediately() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    inbox: queue.Queue[object] = queue.Queue()
    sentinel = object()
    inbox.put(sentinel)

    result: dict[str, object] = {}

    def consume() -> None:
        result["count"] = worker.run(inbox, sentinel)

    thread = threading.Thread(target=consume, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert result["count"] == 0
    assert len(store) == 0 and len(ledger) == 0


def test_worker_run_leaves_records_after_the_sentinel_untouched() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    before = payment_record("PAY-BEFORE", amount=1111.0, vendor_id=1)
    after = payment_record("PAY-AFTER", timedelta(minutes=1), amount=2222.0, vendor_id=2)
    inbox: queue.Queue[object] = queue.Queue()
    sentinel = object()
    inbox.put(before)
    inbox.put(sentinel)
    inbox.put(after)

    result: dict[str, object] = {}

    def consume() -> None:
        result["count"] = worker.run(inbox, sentinel)

    thread = threading.Thread(target=consume, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert result["count"] == 1
    assert len(store) == 1
    assert inbox.qsize() == 1, "records after the sentinel must stay in the inbox"


def test_runtime_start_submit_stop_join_drops_nothing() -> None:
    api = stage_4a()
    records = StreamSimulator(START).records()
    store, ledger, executor = components()
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )

    runtime.start()
    for record in records:
        runtime.submit(record)
    runtime.stop()

    assert runtime.join(timeout=20) is True, "worker threads did not stop"
    assert runtime.processed == len(records)
    assert len(store) == len(records)
    assert {record.record_id for record in records} == {
        stored.record_id for stream in Stream for stored in store.records(stream)
    }
    store._check_rep()
    ledger._check_rep()


def test_runtime_run_with_zero_records_is_a_valid_empty_batch() -> None:
    api = stage_4a()
    runtime, processed = run_runtime(api, ())
    assert processed == 0
    assert runtime.processed == 0
    assert len(runtime.window_store) == 0 and len(runtime.ledger) == 0
    snapshot = runtime.snapshot()
    assert snapshot["processed"] == 0
    assert snapshot["events"] == () and snapshot["records"] == ()


def test_runtime_rejects_submit_after_stop() -> None:
    api = stage_4a()
    runtime, _ = run_runtime(api, [payment_record("PAY-1", amount=100.0, vendor_id=9)])
    with pytest.raises(RuntimeError):
        runtime.submit(payment_record("PAY-2", timedelta(minutes=1), amount=200.0, vendor_id=10))


# ================================================================ shared state and roles


def test_both_workers_apply_their_own_policy_to_the_same_payments_record() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    analyst = make_worker(api, "analyst", store, ledger, executor)
    audit = make_worker(api, "audit", store, ledger, executor)
    record = payment_record(
        "PAY-SHARED",
        amount=60000.0,
        overdue_invoices=11,
        overdue_amount=120000.0,
    )

    failures: list[BaseException] = []
    barrier = threading.Barrier(2)

    def consume(worker) -> None:
        try:
            barrier.wait()
            worker.process(record)
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            failures.append(exc)

    threads = [threading.Thread(target=consume, args=(worker,)) for worker in (analyst, audit)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not failures
    assert len(store) == 1, "the same record must be ingested once, not once per worker"
    events = ledger.events()
    assert {event.role for event in events} == {Role.ANALYST, Role.AUDIT}
    assert {(event.rule_name, event.role) for event in events} == {
        ("overdue_ar", Role.ANALYST),
        ("large_txn", Role.AUDIT),
    }
    ledger._check_rep()


# ================================================================ edge triggering


def test_edge_trigger_fires_exactly_once_under_16_thread_barrier_contention() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    record = payment_record("PAY-CONTENDED", amount=60000.0)

    fired: list[AuditEvent] = []
    failures: list[BaseException] = []
    barrier = threading.Barrier(16)

    def contend() -> None:
        try:
            barrier.wait()
            fired.extend(worker.process(record))
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            failures.append(exc)

    threads = [threading.Thread(target=contend) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not failures
    assert len(fired) == 1, f"expected exactly one newly fired event, got {len(fired)}"
    assert len(ledger) == 1
    event = ledger.events()[0]
    assert event.rule_name == "large_txn" and event.role is Role.AUDIT
    assert len(ledger.results_for(event.event_id)) == len(event.actions)
    assert executor.is_held(record.record_id)
    ledger._check_rep()


def test_edge_trigger_rearms_after_a_false_record_and_fires_again() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)

    quiet = payment_record("PAY-QUIET", amount=100.0)
    loud = payment_record("PAY-LOUD", timedelta(minutes=1), amount=60000.0)
    quiet_again = payment_record("PAY-QUIET-2", timedelta(minutes=2), amount=200.0)
    loud_again = payment_record("PAY-LOUD-2", timedelta(minutes=3), amount=70000.0)

    batches = [worker.process(record) for record in (quiet, loud, quiet_again, loud_again)]

    assert [tuple(event.rule_name for event in batch) for batch in batches] == [
        (),
        ("large_txn",),
        (),
        ("large_txn",),
    ]
    assert [event.record_id for event in ledger.events()] == [loud.record_id, loud_again.record_id]
    assert ledger.is_armed("audit:large_txn:PAY-LOUD-2") is False


def test_distinct_consecutive_violating_records_both_fire_and_duplicate_is_suppressed() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    first = payment_record("PAY-BIG-1", amount=60000.0)
    second = payment_record("PAY-BIG-2", timedelta(minutes=1), amount=70000.0)

    first_outcome = worker.process_record(first)
    second_outcome = worker.process_record(second)
    duplicate_outcome = worker.process_record(first)

    assert [event.record_id for event in first_outcome.events] == ["PAY-BIG-1"]
    assert [event.record_id for event in second_outcome.events] == ["PAY-BIG-2"]
    assert duplicate_outcome.events == ()
    assert [event.record_id for event in ledger.events()] == ["PAY-BIG-1", "PAY-BIG-2"]
    assert len({event.event_id for event in ledger.events()}) == 2
    assert executor.is_held("PAY-BIG-1") is True
    assert executor.is_held("PAY-BIG-2") is True
    assert len(executor.escalations()) == 2
    for event in ledger.events():
        assert event.rule_name == "large_txn"
        assert ledger.pending_actions(event.event_id) == ()
    ledger._check_rep()


def test_delivering_one_record_twice_creates_one_event() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    record = payment_record("PAY-TWICE", amount=60000.0)

    first = worker.process(record)
    second = worker.process(record)

    assert len(first) == 1 and second == ()
    assert len(store) == 1 and len(ledger) == 1


# ================================================================ actions and investigations


def test_end_to_end_executes_every_business_control_action() -> None:
    api = stage_4a()
    records = StreamSimulator(START).records()
    base_investigator = RecordingInvestigator()
    _, base_ledger, base = sequential_baseline(records, base_investigator)

    investigator = RecordingInvestigator()
    runtime, processed = run_runtime(api, records, investigator)

    assert processed == len(records)
    assert Counter(map(event_key, runtime.ledger.events())) == Counter(map(event_key, base_ledger.events()))

    executor = runtime.executor
    assert set(executor.held_payments()) == set(base.held_payments())
    assert Counter((order.sku, order.quantity) for order in executor.purchase_orders()) == Counter(
        (order.sku, order.quantity) for order in base.purchase_orders()
    )
    assert executor.process_enabled("auto_refunds") is base.process_enabled("auto_refunds") is False
    assert set(executor.quarantined()) == set(base.quarantined())
    assert Counter(
        (path.start, path.amount, path.approver, path.path, path.skipped) for path in executor.escalations()
    ) == Counter((path.start, path.amount, path.approver, path.path, path.skipped) for path in base.escalations())
    assert Counter(map(notification_key, executor.notifications())) == Counter(
        map(notification_key, base.notifications())
    )
    assert Counter(map(analysis_key, executor.investigations())) == Counter(
        map(analysis_key, base.investigations())
    )

    # Every category really happened, not just agreed with the baseline.
    assert executor.held_payments()
    assert executor.purchase_orders()
    assert executor.quarantined()
    assert executor.escalations()
    assert executor.notifications()
    assert executor.investigations()


def test_end_to_end_investigates_drilldown_and_explain() -> None:
    api = stage_4a()
    investigator = RecordingInvestigator()
    runtime, _ = run_runtime(api, StreamSimulator(START).records(), investigator)

    reports = runtime.executor.investigations()
    assert Counter(report.trigger for report in reports) == Counter({Verb.DRILLDOWN: 2, Verb.EXPLAIN: 1})
    assert Counter((report.rule_name, report.subject) for report in reports) == Counter(
        {
            ("revenue_drop", "revenue"): 1,
            ("revenue_spike", "revenue"): 1,
            ("margin_squeeze", "gross_margin"): 1,
        }
    )
    assert Counter(map(analysis_key, investigator.reports())) == Counter(map(analysis_key, reports))


def test_every_action_of_every_event_is_resolved() -> None:
    api = stage_4a()
    runtime, _ = run_runtime(api, StreamSimulator(START).records(), RecordingInvestigator())

    for event in runtime.ledger.events():
        results = runtime.ledger.results_for(event.event_id)
        assert runtime.ledger.pending_actions(event.event_id) == ()
        assert len(results) == len(event.actions)
        assert all(result.event_id == event.event_id for result in results)


def test_real_investigator_drilldown_end_to_end(tmp_path: Path) -> None:
    api = stage_4a()
    simulator = StreamSimulator(START)
    records = tuple(
        sorted(
            simulator.scenario("revenue_drop") + simulator.scenario("revenue_spike"),
            key=lambda record: record.timestamp,
        )
    )
    backend = OfflineBackend(out_dir=tmp_path / "charts")
    investigator = InvestigatorAgent(backend=backend)
    runtime, processed = run_runtime(api, records, investigator)

    assert processed == len(records)
    reports = runtime.executor.investigations()
    assert len(reports) == 2
    assert {report.trigger for report in reports} == {Verb.DRILLDOWN, Verb.EXPLAIN}
    assert all(report.rounds_used >= 1 for report in reports)
    assert any(report.charts for report in reports)
    assert list((tmp_path / "charts").glob("*.png"))


# ================================================================ stress and invariants


def test_high_volume_stress_keeps_reps_valid_and_loses_nothing() -> None:
    api = stage_4a()
    simulator = StreamSimulator(START)
    records = [
        replace(record, record_id=f"{record.record_id}-{copy}", timestamp=record.timestamp + timedelta(days=365 * copy))
        for copy in range(REPETITIONS)
        for record in simulator.records()
    ]
    runtime, processed = run_runtime(api, records, RecordingInvestigator())

    assert processed == len(records)
    assert len(runtime.window_store) == len(records)
    assert len({record.record_id for record in records}) == len(records)

    runtime.window_store._check_rep()
    runtime.ledger._check_rep()
    runtime.executor._check_rep()

    window_rules = {
        rule.name
        for _, policy in POLICIES
        for rule in policy.rules
        if any(isinstance(node, FuncCall) for node in iter_nodes(rule.condition))
    }
    per_record_rules = set(ALL_RULES) - window_rules
    counts = Counter(event.rule_name for event in runtime.ledger.events())
    # Every replay has one violating record for each per-record scenario, so
    # each per-record rule fires once per replay; aggregate rules edge-trigger
    # once per replay until their window condition resets.
    assert {rule: counts[rule] for rule in per_record_rules} == {
        rule: REPETITIONS for rule in per_record_rules
    }
    assert {rule: counts[rule] for rule in window_rules} == {
        rule: REPETITIONS for rule in window_rules
    }
    assert set(counts) == set(ALL_RULES)
    assert len({event.event_id for event in runtime.ledger.events()}) == REPETITIONS * len(ALL_RULES)
    for event in runtime.ledger.events():
        assert runtime.ledger.pending_actions(event.event_id) == ()
        assert len(runtime.ledger.results_for(event.event_id)) == len(event.actions)


def test_evaluation_errors_are_isolated_and_do_not_kill_the_worker() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "analyst", store, ledger, executor)
    malformed = TelemetryRecord(Stream.SALES, START, "TXN-MALFORMED", {})
    healthy = TelemetryRecord(
        Stream.SALES,
        START + timedelta(minutes=1),
        "TXN-HEALTHY",
        {
            "region": "north",
            "revenue": 10000.0,
            "gross_margin": 35.0,
            "unit_cost": 40.0,
            "monthly_target": 1_000_000.0,
            "missing_fields": 0,
        },
    )

    assert worker.process(malformed) == ()
    assert worker.process(healthy) == ()
    assert len(store) == 2
    assert len(ledger) == 0
    ledger._check_rep()


# ================================================================ representation exposure


def test_runtime_snapshot_is_read_only_and_detached() -> None:
    api = stage_4a()
    records = StreamSimulator(START).records()
    runtime, _ = run_runtime(api, records, RecordingInvestigator())

    snapshot = runtime.snapshot()
    assert isinstance(snapshot, Mapping)
    assert snapshot["processed"] == len(records)
    assert snapshot["events"] == runtime.ledger.events()
    assert isinstance(snapshot["events"], tuple)
    assert set(snapshot["records"]) == set(records)
    with pytest.raises(TypeError):
        snapshot["processed"] = 0  # type: ignore[index]
    with pytest.raises(AttributeError):
        snapshot["events"].append(())  # type: ignore[union-attr]

    again = runtime.snapshot()
    assert again is not snapshot and again == snapshot

    assert isinstance(runtime.workers, tuple) and len(runtime.workers) == 2
    assert {worker.role for worker in runtime.workers} == {Role.ANALYST, Role.AUDIT}
    for worker in runtime.workers:
        assert worker.window_store is runtime.window_store
        assert worker.ledger is runtime.ledger
        assert worker.executor is runtime.executor

    events = runtime.ledger.events()
    assert isinstance(events, tuple)
    with pytest.raises(AttributeError):
        events.append(())  # type: ignore[union-attr]
    for stream in Stream:
        assert isinstance(runtime.window_store.records(stream), tuple)


# ================================================================ failure partitions


def test_worker_rejects_a_plain_mapping_as_a_record() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    with pytest.raises(TypeError):
        worker.process({"amount": 60000.0})
    assert len(store) == 0 and len(ledger) == 0

# ================================================================ hardening


def test_hardening_identical_duplicate_is_ingested_once_and_stays_successful() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    record = payment_record("PAY-DUP-SAME", amount=60000.0)

    first = worker.process_record(record)
    second = worker.process_record(record)

    assert len(first.events) == 1 and first.successful
    assert second.events == () and second.failures == () and second.successful
    assert len(store) == 1 and len(ledger) == 1
    assert worker.failures == ()


def test_hardening_conflicting_duplicate_id_is_rejected_without_mutating_history() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    first = payment_record("PAY-CONFLICT", amount=100.0, vendor_id=1)
    conflict = payment_record("PAY-CONFLICT", amount=60000.0, vendor_id=2)
    worker.process_record(first)

    with pytest.raises(api.base.ConflictingRecordError) as caught:
        worker.process_record(conflict)

    assert caught.value.record_id == "PAY-CONFLICT"
    assert caught.value.existing == first and caught.value.incoming == conflict
    stored = store.records(Stream.PAYMENTS)
    assert len(stored) == 1 and stored[0] == first
    assert ledger.events() == ()


def test_hardening_concurrent_conflicting_ids_have_exactly_one_winner() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    candidates = (
        payment_record("PAY-RACE", amount=100.0, vendor_id=1),
        payment_record("PAY-RACE", amount=200.0, vendor_id=2),
    )
    outcomes = []
    errors = []
    barrier = threading.Barrier(2)

    def attempt(record: TelemetryRecord) -> None:
        try:
            barrier.wait()
            outcomes.append(worker.process_record(record))
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=attempt, args=(record,)) for record in candidates]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(outcomes) == 1
    assert len(errors) == 1 and isinstance(errors[0], api.base.ConflictingRecordError)
    stored = store.records(Stream.PAYMENTS)
    assert len(stored) == 1
    assert errors[0].existing == stored[0]
    assert errors[0].incoming in candidates
    assert ledger.events() == ()


def test_hardening_failed_action_status_is_reported_and_resolved() -> None:
    api = stage_4a()
    policy = parse_policy('RULE hold_sales ON sales WHEN revenue > 0 THEN HOLD transaction END').policy
    store, ledger, executor = components()
    worker = api.analyst.AnalystAgentWorker(
        policy=policy,
        window_store=store,
        ledger=ledger,
        executor=executor,
    )
    record = TelemetryRecord(Stream.SALES, START, "TXN-HOLD", {"revenue": 1.0})

    outcome = worker.process_record(record)

    assert outcome.processing_successful is True
    assert outcome.action_successful is False
    assert outcome.successful is False
    assert outcome.unresolved_actions == ()
    (event,) = outcome.events
    assert ledger.pending_actions(event.event_id) == ()
    (result,) = ledger.results_for(event.event_id)
    assert result.status is ActionStatus.FAILED
    (failure,) = outcome.failures
    assert failure.category is api.base.FailureCategory.ACTION
    assert failure.worker is Role.ANALYST
    assert failure.record_id == record.record_id
    assert failure.event_id == event.event_id
    assert failure.action == TargetedAction(Verb.HOLD, "transaction")
    assert worker.failures == (failure,)


def test_hardening_action_exception_marks_pending_actions_failed() -> None:
    api = stage_4a()
    store, ledger, executor = components(ExplodingInvestigator())
    worker = make_worker(api, "analyst", store, ledger, executor)
    records = StreamSimulator(START).scenario("revenue_drop")

    outcomes = [worker.process_record(record) for record in records]
    outcome = outcomes[-1]

    assert outcome.processing_successful is True
    assert outcome.action_successful is False
    assert outcome.successful is False
    assert outcome.unresolved_actions == ()
    (event,) = outcome.events
    assert ledger.pending_actions(event.event_id) == ()
    results = ledger.results_for(event.event_id)
    assert [result.status for result in results] == [ActionStatus.EXECUTED, ActionStatus.FAILED]
    (failure,) = outcome.failures
    assert failure.category is api.base.FailureCategory.ACTION
    assert failure.action == TargetedAction(Verb.DRILLDOWN, "revenue")
    assert "investigator exploded" in failure.message
    assert worker.failures == (failure,)
    with pytest.raises(AttributeError):
        worker.failures.append(failure)  # type: ignore[union-attr]


def test_hardening_runtime_run_raises_after_action_failure_and_exposes_diagnostics() -> None:
    api = stage_4a()
    records = StreamSimulator(START).scenario("revenue_drop")
    store, ledger, executor = components(ExplodingInvestigator())
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )

    with pytest.raises(api.runtime.RuntimeProcessingError) as caught:
        runtime.run(records)

    assert runtime.processed == len(records)
    assert runtime.failed == 1
    assert runtime.succeeded == len(records) - 1
    assert runtime.join(timeout=0) is True
    assert len(caught.value.failures) == 1
    (failure,) = caught.value.failures
    assert failure.category is api.base.FailureCategory.ACTION
    assert failure.worker is Role.ANALYST
    assert failure.record_id == records[-1].record_id
    assert failure.action == TargetedAction(Verb.DRILLDOWN, "revenue")

    snapshot = runtime.snapshot()
    assert snapshot["failed"] == 1 and snapshot["succeeded"] == len(records) - 1
    assert snapshot["failures"] == runtime.failures == caught.value.failures
    assert isinstance(snapshot["failures"], tuple)
    with pytest.raises(TypeError):
        snapshot["failed"] = 0  # type: ignore[index]
    with pytest.raises(AttributeError):
        snapshot["failures"].append(failure)  # type: ignore[union-attr]
    with pytest.raises(dataclasses.FrozenInstanceError):
        failure.message = "changed"  # type: ignore[misc]


def test_hardening_record_report_separates_processing_from_action_success() -> None:
    api = stage_4a()
    records = StreamSimulator(START).scenario("revenue_drop")
    store, ledger, executor = components(ExplodingInvestigator())
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )

    runtime.start()
    reports = []
    try:
        for record in records:
            reports.append(runtime.submit(record))
    finally:
        runtime.stop()
    assert runtime.join(timeout=5) is True

    last = reports[-1]
    assert isinstance(last, api.runtime.RecordReport)
    assert last.processing_successful is True
    assert last.action_successful is False
    assert last.successful is False
    assert len(last.outcomes) == 2
    assert runtime.processed == len(records)
    assert runtime.succeeded == len(records) - 1
    assert runtime.failed == 1


def test_hardening_worker_exception_is_isolated_and_shutdown_succeeds() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )
    analyst = runtime.workers[0]
    original = analyst.process_record
    calls: list[str] = []

    def flaky(record: TelemetryRecord):
        calls.append(record.record_id)
        if len(calls) == 1:
            raise RuntimeError("analyst exploded")
        return original(record)

    analyst.process_record = flaky  # type: ignore[method-assign]
    runtime.start()
    try:
        failed_report = runtime.submit(payment_record("PAY-WORKER-FAIL", amount=100.0))
        ok_report = runtime.submit(payment_record("PAY-WORKER-OK", timedelta(minutes=1), amount=200.0))
    finally:
        runtime.stop()
    assert runtime.join(timeout=5) is True

    assert failed_report.successful is False and failed_report.processing_successful is False
    assert ok_report.successful is True
    assert runtime.processed == 2 and runtime.failed == 1 and runtime.succeeded == 1
    (failure,) = runtime.failures
    assert failure.category is api.base.FailureCategory.WORKER
    assert failure.worker is Role.ANALYST
    assert failure.record_id == "PAY-WORKER-FAIL"
    assert "analyst exploded" in failure.message
    assert len(store) == 2


def test_hardening_two_runtimes_cannot_share_one_ledger() -> None:
    api = stage_4a()
    ledger = LedgerState()
    executor = ActionExecutor(ledger)
    first = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        ledger=ledger,
        executor=executor,
    )

    with pytest.raises(api.runtime.LedgerOwnershipError):
        api.runtime.LedgerwiseRuntime(simulator=StreamSimulator(START), ledger=ledger)

    assert first.run(()) == 0
    second = api.runtime.LedgerwiseRuntime(simulator=StreamSimulator(START), ledger=ledger)
    assert second.ledger is ledger
    assert second.run(()) == 0


def test_hardening_concurrent_runtime_construction_has_one_ledger_owner() -> None:
    api = stage_4a()
    ledger = LedgerState()
    barrier = threading.Barrier(2)
    created = []
    errors = []

    def build() -> None:
        try:
            barrier.wait()
            created.append(
                api.runtime.LedgerwiseRuntime(simulator=StreamSimulator(START), ledger=ledger)
            )
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=build) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(created) == 1
    assert len(errors) == 1 and isinstance(errors[0], api.runtime.LedgerOwnershipError)


def test_hardening_worker_and_runtime_invariants_reject_corruption() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    worker = make_worker(api, "audit", store, ledger, executor)
    worker._check_rep()
    worker._event_prefix = ""
    with pytest.raises(AssertionError):
        worker._check_rep()
    worker._event_prefix = "AUDIT"
    worker._failures.append("not a WorkerFailure")  # type: ignore[arg-type]
    with pytest.raises(AssertionError):
        worker._check_rep()

    runtime, _ = run_runtime(api, ())
    runtime._check_rep()
    runtime._processed += 1
    with pytest.raises(AssertionError):
        runtime._check_rep()

def test_hardening_runtime_reports_conflicting_duplicate_as_ingestion_failure() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
    )
    first = payment_record("PAY-RUNTIME-CONFLICT", amount=100.0, vendor_id=1)
    conflict = payment_record("PAY-RUNTIME-CONFLICT", amount=60000.0, vendor_id=2)

    runtime.start()
    try:
        first_report = runtime.submit(first)
        conflict_report = runtime.submit(conflict)
    finally:
        runtime.stop()
    assert runtime.join(timeout=5) is True

    assert first_report.successful is True
    assert conflict_report.successful is False
    assert conflict_report.processing_successful is False
    assert conflict_report.outcomes == ()
    assert conflict_report.failures
    assert all(
        failure.category is api.base.FailureCategory.INGESTION for failure in conflict_report.failures
    )
    assert {failure.worker for failure in conflict_report.failures} == {Role.ANALYST, Role.AUDIT}
    assert runtime.processed == 2 and runtime.succeeded == 1 and runtime.failed == 1
    assert len(store) == 1 and store.records(Stream.PAYMENTS)[0] == first
    assert ledger.events() == ()

def test_hardening_submit_timeout_poisons_the_runtime() -> None:
    api = stage_4a()
    store, ledger, executor = components()
    runtime = api.runtime.LedgerwiseRuntime(
        simulator=StreamSimulator(START),
        window_store=store,
        ledger=ledger,
        executor=executor,
        ack_timeout=0.05,
    )
    analyst = runtime.workers[0]
    original = analyst.process_record
    release = threading.Event()

    def slow(record: TelemetryRecord):
        release.wait(timeout=5)
        return original(record)

    analyst.process_record = slow  # type: ignore[method-assign]
    runtime.start()
    try:
        with pytest.raises(RuntimeError, match="acknowledge"):
            runtime.submit(payment_record("PAY-TIMEOUT", amount=100.0))
        with pytest.raises(RuntimeError):
            runtime.submit(payment_record("PAY-AFTER-TIMEOUT", timedelta(minutes=1), amount=200.0))
        (failure,) = runtime.failures
        assert failure.category is api.base.FailureCategory.WORKER
        assert failure.record_id == "PAY-TIMEOUT"
        assert "acknowledge" in failure.message
    finally:
        release.set()
        runtime.stop()
    assert runtime.join(timeout=5) is True


def test_hardening_successful_run_reports_every_record_succeeded() -> None:
    api = stage_4a()
    records = StreamSimulator(START).records()
    runtime, processed = run_runtime(api, records, RecordingInvestigator())

    assert processed == len(records)
    assert runtime.processed == len(records)
    assert runtime.succeeded == len(records)
    assert runtime.failed == 0
    assert runtime.failures == ()
    snapshot = runtime.snapshot()
    assert snapshot["succeeded"] == len(records)
    assert snapshot["failed"] == 0 and snapshot["failures"] == ()
