"""Tests for the domain layer: immutable records and the two thread-safe ADTs.

Covers ledgerwise.domain.records (TelemetryRecord, AuditEvent,
ControlActionResult, Role, ActionStatus), ledgerwise.domain.window_store
(WindowStore) and ledgerwise.domain.ledger_state (LedgerState).

Testing strategy (partitions):

records
- field values: int / float / str / bool accepted; list, dict, None rejected.
- field keys: identifier str / empty or non-str rejected.
- timestamps: UTC / other time zone (normalised to UTC) / naive (rejected).
- ids and names: non-empty / empty (rejected).
- sequences: tuple / list (rejected); actions empty (rejected).
- rep exposure: caller's dict changed after construction; mapping item
  assignment; attribute assignment (FrozenInstanceError).
- TelemetryRecord as a Mapping: present key / absent key / iteration / len.
- AuditEvent.from_outcome: fired outcome / unfired outcome (rejected).

WindowStore (implements WindowFunctions)
- history size: empty / one record / many records.
- window boundary: record exactly one window old (excluded) / one second
  inside (included) / after the current record (excluded) / on another
  stream (excluded) / hour and day units.
- current record: excluded from the avg/sum/count/stddev baseline whether
  or not it is already stored; pct_change ends at it; count_same counts it.
- avg, stddev: empty baseline (LookupError) / one value / many values.
- sum, count: empty baseline (0) / many values.
- pct_change: empty baseline (LookupError) / earliest value 0 (LookupError) /
  current record lacks the metric (LookupError) / rise / fall.
- count_same: current only (1) / duplicates / one field differs / current
  record lacks a field (LookupError).
- bad calls: no window / wrong arity / non-numeric metric / record that is
  not a TelemetryRecord -> LookupError.
- mutators: in-order / out-of-order arrival; duplicate id (ValueError);
  retention prunes old records / None keeps all.
- rep exposure: observers return tuples, never the internal lists.
- _check_rep: called before and after public methods; corrupted rep
  (order, bucket, id index) raises AssertionError.
- concurrency: many threads adding at once keep the RI.
- integration: the Assignment 2 Evaluator over real history.

LedgerState
- events: append in order / equal times / earlier time (ValueError) /
  duplicate id (ValueError); lookup known / unknown (KeyError).
- results: for a listed action / unknown event / action not in event /
  action already resolved (ValueError) / repeated action resolved twice.
- pending actions: none resolved / some / all.
- edge trigger: armed + true (fires, disarms) / disarmed + true (silent) /
  false (silent, re-arms) / keys independent.
- rep exposure, _check_rep corruption, concurrency (one fire for N threads).

docstrings: every public domain class, method and function states
Requires, Effects, Returns and Raises.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import threading
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone

import pytest

from ledgerwise.dsl.ast import (
    Finding,
    FuncCall,
    FuncName,
    Severity,
    SimpleAction,
    Stream,
    TargetedAction,
    Verb,
    Window,
)
from ledgerwise.dsl.evaluator import Evaluator, RuleOutcome, WindowFunctions
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import (
    ActionStatus,
    AuditEvent,
    ControlActionResult,
    Role,
    TelemetryRecord,
)
from ledgerwise.domain.window_store import WindowStore

from conftest import read_policy

T0 = datetime(2026, 1, 31, 12, 0, tzinfo=UTC)
HOLD = TargetedAction(Verb.HOLD, "transaction")
FINDING = Finding(Severity.HIGH, "Large payment")
ESCALATE = TargetedAction(Verb.ESCALATE, "cfo")


def rec(record_id: str, at: timedelta = timedelta(0), stream: Stream = Stream.SALES, **fields) -> TelemetryRecord:
    """A record ``at`` after T0 (negative = before)."""
    return TelemetryRecord(stream, T0 + at, record_id, fields)


def call(func: FuncName, *args: str, window: Window | None = Window(30, "d")) -> FuncCall:
    return FuncCall(func, args, window)


def event(event_id: str = "e1", at: timedelta = timedelta(0), actions=(FINDING, HOLD)) -> AuditEvent:
    return AuditEvent(
        event_id=event_id,
        rule_name="large_txn",
        role=Role.AUDIT,
        stream=Stream.PAYMENTS,
        record_id="p1",
        fired_at=T0 + at,
        actions=tuple(actions),
        context={"amount": 75000},
    )


def result(event_id: str = "e1", action=HOLD, status: ActionStatus = ActionStatus.EXECUTED) -> ControlActionResult:
    return ControlActionResult(event_id, action, status, "done", T0)


DAY = timedelta(days=1)


# ================================================================ records


class TestTelemetryRecord:
    def test_is_a_read_only_mapping_of_metrics(self) -> None:
        r = rec("s1", revenue=100, region="North", is_weekend=True, ratio=0.5)
        assert isinstance(r, Mapping)
        assert r["revenue"] == 100 and "region" in r and "missing" not in r
        assert len(r) == 4 and set(r) == {"revenue", "region", "is_weekend", "ratio"}
        with pytest.raises(KeyError):
            r["missing"]

    @pytest.mark.parametrize("value", [[1, 2], {"a": 1}, None, object()])
    def test_rejects_mutable_or_non_scalar_values(self, value) -> None:
        with pytest.raises(TypeError):
            rec("s1", revenue=value)

    @pytest.mark.parametrize("key", ["", 7])
    def test_rejects_bad_keys(self, key) -> None:
        with pytest.raises((TypeError, ValueError)):
            TelemetryRecord(Stream.SALES, T0, "s1", {key: 1})

    def test_caller_dict_changes_do_not_leak_in(self) -> None:
        source = {"revenue": 100}
        r = TelemetryRecord(Stream.SALES, T0, "s1", source)
        source["revenue"] = 999
        source["extra"] = 1
        assert r["revenue"] == 100 and "extra" not in r

    def test_fields_cannot_be_mutated(self) -> None:
        r = rec("s1", revenue=100)
        with pytest.raises(TypeError):
            r.fields["revenue"] = 5  # type: ignore[index]
        with pytest.raises(dataclasses.FrozenInstanceError):
            r.record_id = "other"  # type: ignore[misc]

    def test_naive_timestamp_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            TelemetryRecord(Stream.SALES, datetime(2026, 1, 1), "s1", {})

    def test_other_time_zone_is_normalised_to_utc(self) -> None:
        karachi = timezone(timedelta(hours=5))
        r = TelemetryRecord(Stream.SALES, datetime(2026, 1, 31, 17, 0, tzinfo=karachi), "s1", {})
        assert r.timestamp == T0 and r.timestamp.tzinfo == UTC

    def test_empty_id_and_wrong_stream_type_are_rejected(self) -> None:
        with pytest.raises(ValueError):
            rec("")
        with pytest.raises(TypeError):
            TelemetryRecord("sales", T0, "s1", {})  # type: ignore[arg-type]

    def test_equal_records_are_equal_and_hashable(self) -> None:
        assert rec("s1", revenue=1) == rec("s1", revenue=1)
        assert hash(rec("s1", revenue=1)) == hash(rec("s1", revenue=1))
        assert rec("s1", revenue=1) != rec("s1", revenue=2)


class TestAuditEventAndResult:
    def test_valid_event(self) -> None:
        e = event()
        assert e.actions == (FINDING, HOLD) and e.context["amount"] == 75000

    def test_actions_must_be_a_non_empty_tuple(self) -> None:
        with pytest.raises(TypeError):
            AuditEvent("e1", "r", Role.AUDIT, Stream.PAYMENTS, "p1", T0, [HOLD], {})  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            event(actions=())

    def test_context_is_copied_and_read_only(self) -> None:
        context = {"amount": 1}
        e = AuditEvent("e1", "r", Role.AUDIT, Stream.PAYMENTS, "p1", T0, (HOLD,), context)
        context["amount"] = 2
        assert e.context["amount"] == 1
        with pytest.raises(TypeError):
            e.context["amount"] = 3  # type: ignore[index]

    def test_naive_time_and_empty_names_rejected(self) -> None:
        with pytest.raises(ValueError):
            AuditEvent("e1", "r", Role.AUDIT, Stream.PAYMENTS, "p1", datetime(2026, 1, 1), (HOLD,), {})
        with pytest.raises(ValueError):
            AuditEvent("", "r", Role.AUDIT, Stream.PAYMENTS, "p1", T0, (HOLD,), {})
        with pytest.raises(ValueError):
            ControlActionResult("e1", HOLD, ActionStatus.EXECUTED, "x", datetime(2026, 1, 1))

    def test_from_outcome_snapshots_the_record(self) -> None:
        rule = parse_policy(read_policy("audit")).policy.rules[0]  # large_txn
        record = rec("p1", stream=Stream.PAYMENTS, amount=75000)
        e = AuditEvent.from_outcome("e9", Role.AUDIT, RuleOutcome(rule, True), record)
        assert (e.rule_name, e.stream, e.record_id, e.fired_at) == ("large_txn", Stream.PAYMENTS, "p1", T0)
        assert e.actions == rule.actions and dict(e.context) == {"amount": 75000}

    def test_from_outcome_rejects_an_unfired_outcome(self) -> None:
        rule = parse_policy(read_policy("audit")).policy.rules[0]
        with pytest.raises(ValueError):
            AuditEvent.from_outcome("e9", Role.AUDIT, RuleOutcome(rule, False), rec("p1", stream=Stream.PAYMENTS))

    def test_result_fields_and_frozen(self) -> None:
        r = result()
        assert r.status is ActionStatus.EXECUTED
        with pytest.raises(dataclasses.FrozenInstanceError):
            r.detail = "changed"  # type: ignore[misc]


# ================================================================ WindowStore


@pytest.fixture
def store() -> WindowStore:
    s = WindowStore()
    for i, revenue in enumerate([100, 200, 300]):
        s.add(rec(f"h{i}", -(3 - i) * DAY, revenue=revenue))  # T0-3d, -2d, -1d
    return s


class TestWindowFunctions:
    def test_implements_the_protocol(self) -> None:
        assert isinstance(WindowStore(), WindowFunctions)

    # ---- avg
    def test_avg_is_over_the_baseline_without_the_current_record(self, store: WindowStore) -> None:
        current = rec("now", revenue=400)
        assert store.value(call(FuncName.AVG, "revenue"), Stream.SALES, current) == 200
        store.add(current)  # already stored: still excluded from its own baseline
        assert store.value(call(FuncName.AVG, "revenue"), Stream.SALES, current) == 200

    def test_avg_with_empty_baseline_raises(self) -> None:
        with pytest.raises(LookupError):
            WindowStore().value(call(FuncName.AVG, "revenue"), Stream.SALES, rec("now", revenue=7))

    # ---- sum / count
    def test_sum_and_count(self, store: WindowStore) -> None:
        current = rec("now", revenue=400)
        assert store.value(call(FuncName.SUM, "revenue"), Stream.SALES, current) == 600
        assert store.value(call(FuncName.COUNT, "revenue"), Stream.SALES, current) == 3

    def test_sum_and_count_of_nothing_are_zero(self) -> None:
        empty = WindowStore()
        assert empty.value(call(FuncName.SUM, "revenue"), Stream.SALES, rec("now")) == 0
        assert empty.value(call(FuncName.COUNT, "revenue"), Stream.SALES, rec("now")) == 0

    def test_count_counts_presence_of_any_type(self) -> None:
        s = WindowStore()
        s.add(rec("a", -DAY, region="North"))
        assert s.value(call(FuncName.COUNT, "region"), Stream.SALES, rec("now", region="South")) == 1

    # ---- stddev
    def test_stddev_is_the_population_standard_deviation(self, store: WindowStore) -> None:
        # baseline 100, 200, 300: mean 200, population variance 20000 / 3
        value = store.value(call(FuncName.STDDEV, "revenue"), Stream.SALES, rec("now", revenue=400))
        assert value == pytest.approx((20000 / 3) ** 0.5)

    def test_stddev_of_one_value_is_zero(self) -> None:
        s = WindowStore()
        s.add(rec("a", -DAY, revenue=5))
        assert s.value(call(FuncName.STDDEV, "revenue"), Stream.SALES, rec("now", revenue=9)) == 0

    def test_stddev_without_values_raises(self) -> None:
        with pytest.raises(LookupError):
            WindowStore().value(call(FuncName.STDDEV, "revenue"), Stream.SALES, rec("now"))

    # ---- pct_change
    def test_pct_change_rise_and_fall(self, store: WindowStore) -> None:
        f = call(FuncName.PCT_CHANGE, "revenue")
        assert store.value(f, Stream.SALES, rec("now", revenue=400)) == pytest.approx(300.0)
        assert store.value(f, Stream.SALES, rec("now", revenue=85)) == pytest.approx(-15.0)

    def test_pct_change_needs_a_baseline(self) -> None:
        with pytest.raises(LookupError):
            WindowStore().value(call(FuncName.PCT_CHANGE, "revenue"), Stream.SALES, rec("now", revenue=5))

    def test_pct_change_needs_the_metric_on_the_current_record(self, store: WindowStore) -> None:
        with pytest.raises(LookupError):
            store.value(call(FuncName.PCT_CHANGE, "revenue"), Stream.SALES, rec("now"))

    def test_pct_change_from_zero_is_undefined(self) -> None:
        s = WindowStore()
        s.add(rec("a", -DAY, revenue=0))
        with pytest.raises(LookupError):
            s.value(call(FuncName.PCT_CHANGE, "revenue"), Stream.SALES, rec("now", revenue=5))

    # ---- count_same
    def test_count_same_current_only_is_one(self) -> None:
        f = call(FuncName.COUNT_SAME, "vendor_id", "amount", window=Window(7, "d"))
        assert WindowStore().value(f, Stream.PAYMENTS, rec("now", stream=Stream.PAYMENTS, vendor_id="V1", amount=500)) == 1

    def test_count_same_counts_exact_matches_only(self) -> None:
        s = WindowStore()
        s.add(rec("a", -DAY, stream=Stream.PAYMENTS, vendor_id="V1", amount=500))
        s.add(rec("b", -2 * DAY, stream=Stream.PAYMENTS, vendor_id="V1", amount=500))
        s.add(rec("c", -DAY, stream=Stream.PAYMENTS, vendor_id="V1", amount=501))  # differs
        s.add(rec("d", -DAY, stream=Stream.PAYMENTS, vendor_id="V2", amount=500))  # differs
        f = call(FuncName.COUNT_SAME, "vendor_id", "amount", window=Window(7, "d"))
        assert s.value(f, Stream.PAYMENTS, rec("now", stream=Stream.PAYMENTS, vendor_id="V1", amount=500)) == 3

    def test_count_same_needs_the_fields_on_the_current_record(self) -> None:
        f = call(FuncName.COUNT_SAME, "vendor_id", "amount", window=Window(7, "d"))
        with pytest.raises(LookupError):
            WindowStore().value(f, Stream.PAYMENTS, rec("now", stream=Stream.PAYMENTS, vendor_id="V1"))

    # ---- window boundaries
    def test_record_exactly_one_window_old_is_excluded(self) -> None:
        s = WindowStore()
        s.add(rec("edge", -7 * DAY, revenue=1000))
        s.add(rec("inside", -7 * DAY + timedelta(seconds=1), revenue=10))
        f = call(FuncName.SUM, "revenue", window=Window(7, "d"))
        assert s.value(f, Stream.SALES, rec("now", revenue=0)) == 10

    def test_hour_windows(self) -> None:
        s = WindowStore()
        s.add(rec("old", -timedelta(hours=2), revenue=1000))
        s.add(rec("new", -timedelta(minutes=30), revenue=10))
        f = call(FuncName.SUM, "revenue", window=Window(1, "h"))
        assert s.value(f, Stream.SALES, rec("now", revenue=0)) == 10

    def test_future_and_other_stream_records_are_excluded(self) -> None:
        s = WindowStore()
        s.add(rec("future", DAY, revenue=1000))
        s.add(rec("other", -DAY, stream=Stream.RETURNS, revenue=1000))
        assert s.value(call(FuncName.SUM, "revenue"), Stream.SALES, rec("now", revenue=1)) == 0

    # ---- bad calls
    def test_call_without_window_raises(self, store: WindowStore) -> None:
        with pytest.raises(LookupError):
            store.value(call(FuncName.AVG, "revenue", window=None), Stream.SALES, rec("now", revenue=1))

    @pytest.mark.parametrize("func,args", [(FuncName.AVG, ("revenue", "units")), (FuncName.COUNT_SAME, ("vendor_id",))])
    def test_wrong_arity_raises(self, store: WindowStore, func: FuncName, args: tuple[str, ...]) -> None:
        with pytest.raises(LookupError):
            store.value(call(func, *args), Stream.SALES, rec("now", revenue=1, units=1, vendor_id="V"))

    def test_non_numeric_metric_raises(self) -> None:
        s = WindowStore()
        s.add(rec("a", -DAY, region="North"))
        with pytest.raises(LookupError):
            s.value(call(FuncName.AVG, "region"), Stream.SALES, rec("now", region="South"))

    def test_plain_mapping_record_raises(self) -> None:
        with pytest.raises(LookupError):
            WindowStore().value(call(FuncName.AVG, "revenue"), Stream.SALES, {"revenue": 1})

    def test_value_does_not_change_the_store(self, store: WindowStore) -> None:
        before = store.records(Stream.SALES)
        store.value(call(FuncName.AVG, "revenue"), Stream.SALES, rec("now", revenue=1))
        assert store.records(Stream.SALES) == before


class TestWindowStoreMutators:
    def test_out_of_order_arrival_is_kept_sorted(self) -> None:
        s = WindowStore()
        s.add(rec("late", -DAY))
        s.add(rec("early", -3 * DAY))
        s.add(rec("middle", -2 * DAY))
        assert [r.record_id for r in s.records(Stream.SALES)] == ["early", "middle", "late"]

    def test_duplicate_id_is_rejected(self) -> None:
        s = WindowStore()
        s.add(rec("a"))
        with pytest.raises(ValueError):
            s.add(rec("a", DAY))

    def test_retention_prunes_old_records_of_that_stream(self) -> None:
        s = WindowStore(retention=timedelta(days=30))
        s.add(rec("ancient", -40 * DAY))
        s.add(rec("other_stream", -40 * DAY, stream=Stream.RETURNS))
        s.add(rec("now"))
        assert [r.record_id for r in s.records(Stream.SALES)] == ["now"]
        assert len(s) == 2
        s.add(rec("ancient", -40 * DAY + timedelta(seconds=1)))  # its id is free again; still too old
        assert [r.record_id for r in s.records(Stream.SALES)] == ["now"]

    def test_no_retention_keeps_everything(self) -> None:
        s = WindowStore()
        s.add(rec("ancient", -400 * DAY))
        s.add(rec("now"))
        assert len(s) == 2

    def test_retention_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            WindowStore(retention=timedelta(0))

    def test_observers_return_tuples_not_internal_lists(self, store: WindowStore) -> None:
        records = store.records(Stream.SALES)
        assert isinstance(records, tuple)
        assert records is not store._buckets[Stream.SALES]  # whitebox: no aliasing
        assert store.records(Stream.CUSTOMERS) == ()


class TestWindowStoreRep:
    def test_check_rep_runs_before_and_after_public_methods(self, store: WindowStore, monkeypatch) -> None:
        calls: list[int] = []
        original = WindowStore._check_rep
        monkeypatch.setattr(WindowStore, "_check_rep", lambda self: calls.append(1) or original(self))
        store.add(rec("x"))
        store.value(call(FuncName.SUM, "revenue"), Stream.SALES, rec("now", revenue=1))
        store.records(Stream.SALES)
        len(store)
        assert len(calls) == 8

    def test_corrupted_order_is_caught(self, store: WindowStore) -> None:
        store._buckets[Stream.SALES].reverse()
        with pytest.raises(AssertionError):
            store.records(Stream.SALES)

    def test_record_in_the_wrong_bucket_is_caught(self, store: WindowStore) -> None:
        store._buckets[Stream.RETURNS] = [store._buckets[Stream.SALES].pop()]
        with pytest.raises(AssertionError):
            len(store)

    def test_id_index_out_of_step_is_caught(self, store: WindowStore) -> None:
        store._ids.add("ghost")
        with pytest.raises(AssertionError):
            store.add(rec("new"))

    def test_concurrent_adds_keep_the_invariant(self) -> None:
        s = WindowStore()

        def worker(n: int) -> None:
            for i in range(200):
                s.add(rec(f"t{n}-{i}", timedelta(seconds=(i * 7 + n) % 500)))

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(s) == 1600
        stamps = [r.timestamp for r in s.records(Stream.SALES)]
        assert stamps == sorted(stamps)
        s._check_rep()


class TestEvaluatorOverRealHistory:
    def test_duplicate_payment_fires_on_the_second_identical_payment(self) -> None:
        rule = next(r for r in parse_policy(read_policy("audit")).policy.rules if r.name == "duplicate_payment")
        s = WindowStore()
        evaluator = Evaluator(s)
        first = rec("p1", -DAY, stream=Stream.PAYMENTS, vendor_id="V-1042", amount=4800)
        assert evaluator.fires(rule, first) is False
        s.add(first)
        second = rec("p2", stream=Stream.PAYMENTS, vendor_id="V-1042", amount=4800)
        assert evaluator.fires(rule, second) is True

    def test_revenue_spike_against_a_stable_history(self) -> None:
        rule = next(r for r in parse_policy(read_policy("analyst")).policy.rules if r.name == "revenue_spike")
        s = WindowStore()
        for day, revenue in enumerate([1000, 1020, 980, 1010, 990, 1000]):
            s.add(rec(f"d{day}", -(10 - day) * DAY, revenue=revenue))
        evaluator = Evaluator(s)
        assert evaluator.fires(rule, rec("normal", revenue=1015)) is False
        assert evaluator.fires(rule, rec("spike", revenue=5000)) is True


# ================================================================ LedgerState


class TestLedgerEvents:
    def test_events_are_kept_in_order(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        ledger.append_event(event("e2"))  # equal time is fine
        ledger.append_event(event("e3", DAY))
        assert [e.event_id for e in ledger.events()] == ["e1", "e2", "e3"]
        assert ledger.event("e2").event_id == "e2" and len(ledger) == 3

    def test_earlier_event_is_rejected(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1", DAY))
        with pytest.raises(ValueError):
            ledger.append_event(event("e2"))

    def test_duplicate_event_id_is_rejected(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        with pytest.raises(ValueError):
            ledger.append_event(event("e1", DAY))

    def test_unknown_event_lookup_raises_key_error(self) -> None:
        with pytest.raises(KeyError):
            LedgerState().event("nope")


class TestLedgerResults:
    def test_results_and_pending_actions(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1", actions=(FINDING, HOLD, ESCALATE)))
        assert ledger.pending_actions("e1") == (FINDING, HOLD, ESCALATE)
        ledger.record_result(result("e1", HOLD))
        assert ledger.pending_actions("e1") == (FINDING, ESCALATE)
        ledger.record_result(result("e1", FINDING))
        ledger.record_result(result("e1", ESCALATE, ActionStatus.FAILED))
        assert ledger.pending_actions("e1") == ()
        assert [r.action for r in ledger.results_for("e1")] == [HOLD, FINDING, ESCALATE]

    def test_result_for_unknown_event_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            LedgerState().record_result(result("ghost"))

    def test_result_for_action_not_in_event_is_rejected(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1", actions=(FINDING,)))
        with pytest.raises(ValueError):
            ledger.record_result(result("e1", HOLD))

    def test_an_action_is_resolved_once(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        ledger.record_result(result("e1", HOLD))
        with pytest.raises(ValueError):
            ledger.record_result(result("e1", HOLD, ActionStatus.SKIPPED))

    def test_a_repeated_action_can_be_resolved_twice(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1", actions=(HOLD, HOLD)))
        ledger.record_result(result("e1", HOLD))
        ledger.record_result(result("e1", HOLD))
        assert ledger.pending_actions("e1") == ()

    def test_results_for_unknown_event_raises_key_error(self) -> None:
        with pytest.raises(KeyError):
            LedgerState().results_for("ghost")


class TestLedgerTrigger:
    def test_fires_once_then_rearms_when_false(self) -> None:
        ledger = LedgerState()
        assert ledger.is_armed("large_txn")
        assert ledger.trigger("large_txn", True) is True
        assert not ledger.is_armed("large_txn")
        assert ledger.trigger("large_txn", True) is False  # still true: silent
        assert ledger.trigger("large_txn", False) is False  # re-arms
        assert ledger.is_armed("large_txn")
        assert ledger.trigger("large_txn", True) is True

    def test_false_on_an_armed_rule_stays_armed(self) -> None:
        ledger = LedgerState()
        assert ledger.trigger("r", False) is False and ledger.is_armed("r")

    def test_keys_are_independent(self) -> None:
        ledger = LedgerState()
        ledger.trigger("a", True)
        assert ledger.trigger("b", True) is True

    def test_empty_key_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            LedgerState().trigger("", True)

    def test_concurrent_triggers_fire_exactly_once(self) -> None:
        ledger = LedgerState()
        fired: list[bool] = []
        barrier = threading.Barrier(16)

        def worker() -> None:
            barrier.wait()
            fired.append(ledger.trigger("large_txn", True))

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert fired.count(True) == 1


class TestLedgerRep:
    def test_observers_return_tuples_not_internal_lists(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        ledger.record_result(result("e1"))
        assert isinstance(ledger.events(), tuple) and ledger.events() is not ledger._events
        assert isinstance(ledger.results_for("e1"), tuple)

    def test_check_rep_runs_before_and_after_public_methods(self, monkeypatch) -> None:
        ledger = LedgerState()
        calls: list[int] = []
        original = LedgerState._check_rep
        monkeypatch.setattr(LedgerState, "_check_rep", lambda self: calls.append(1) or original(self))
        ledger.append_event(event("e1"))
        ledger.events()
        ledger.trigger("r", True)
        assert len(calls) == 6

    def test_out_of_order_events_are_caught(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        ledger.append_event(event("e2", DAY))
        ledger._events.reverse()
        with pytest.raises(AssertionError):
            ledger.events()

    def test_index_out_of_step_is_caught(self) -> None:
        ledger = LedgerState()
        ledger.append_event(event("e1"))
        del ledger._by_id["e1"]
        with pytest.raises(AssertionError):
            len(ledger)

    def test_orphan_result_is_caught(self) -> None:
        ledger = LedgerState()
        ledger._results["ghost"] = [result("ghost")]
        with pytest.raises(AssertionError):
            ledger.is_armed("r")


# ================================================================ docstrings

DOMAIN_MODULES = ["ledgerwise.domain.records", "ledgerwise.domain.ledger_state", "ledgerwise.domain.window_store"]


def _domain_public_api() -> list[tuple[str, object]]:
    found: list[tuple[str, object]] = []
    for module_name in DOMAIN_MODULES:
        module = importlib.import_module(module_name)
        for name, obj in vars(module).items():
            if name.startswith("_") or getattr(obj, "__module__", None) != module_name:
                continue
            if inspect.isfunction(obj) or inspect.isclass(obj):
                found.append((f"{module_name}.{name}", obj))
            if inspect.isclass(obj):
                for member_name, member in vars(obj).items():
                    if member_name.startswith("_"):
                        continue
                    target = member.fget if isinstance(member, property) else member
                    if isinstance(member, (classmethod, staticmethod)):
                        target = member.__func__
                    if inspect.isfunction(target):
                        found.append((f"{module_name}.{name}.{member_name}", target))
    return found


@pytest.mark.parametrize("qualname,obj", _domain_public_api(), ids=lambda v: v if isinstance(v, str) else "")
def test_domain_docstrings_have_all_four_sections(qualname: str, obj: object) -> None:
    doc = inspect.getdoc(obj) or ""
    for section in ("Requires:", "Effects:", "Returns:", "Raises:"):
        assert section in doc, f"{qualname}: missing {section}"


def test_classes_state_af_and_ri() -> None:
    for cls in (WindowStore, LedgerState):
        doc = inspect.getdoc(cls) or ""
        assert "Abstraction Function" in doc and "Representation Invariant" in doc
