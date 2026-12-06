"""Tests for semantics and evaluation (ledgerwise.dsl.evaluator).

Testing strategy (partitions):
- comparison outcome per rule: true / false / exactly at the threshold,
  for large_txn (>), stockout_risk (<) and overdue_ar (OR of two >).
- operators: + - * / %, unary minus, NOT, AND, OR; == on floats.
- window functions: value supplied by WindowFunctions (revenue_spike,
  revenue_drop with pct_change as a percentage); call not configured.
- failures: metric missing from the record; metric not numeric; division
  by zero; modulo by zero. Each raises EvaluationError naming the rule.
- short-circuit: OR with a true left side, AND with a false left side, do
  not evaluate (or fail on) the right side.
- routing: evaluate() runs only the rules on the record's stream, in policy
  order; a failing rule is reported in its outcome and does not stop the
  others; a fired outcome carries the rule's actions, others carry none.
"""

from __future__ import annotations

import pytest

from ledgerwise.dsl.ast import Policy, Rule, Stream
from ledgerwise.dsl.evaluator import (
    EvaluationError,
    Evaluator,
    FixedWindowFunctions,
    RuleOutcome,
    WindowFunctions,
)
from ledgerwise.dsl.parser import parse_policy

from conftest import read_policy

ANALYST = parse_policy(read_policy("analyst")).policy
AUDIT = parse_policy(read_policy("audit")).policy

NO_WINDOWS = Evaluator(FixedWindowFunctions({}))


def named(name: str) -> Rule:
    return next(r for r in ANALYST.rules + AUDIT.rules if r.name == name)


def one_rule(condition: str, stream: str = "sales") -> Rule:
    result = parse_policy(f"RULE probe ON {stream} WHEN {condition} THEN EXPLAIN END")
    assert result.errors == ()
    return result.policy.rules[0]


# ---------------------------------------------------------------- thresholds


@pytest.mark.parametrize("amount,expected", [(50001, True), (49999, False), (50000, False)])
def test_large_txn(amount: float, expected: bool) -> None:
    assert NO_WINDOWS.fires(named("large_txn"), {"amount": amount}) is expected


@pytest.mark.parametrize("stock,expected", [(49, True), (51, False), (50, False)])
def test_stockout_risk(stock: float, expected: bool) -> None:
    record = {"stock_level": stock, "reorder_point": 50}
    assert NO_WINDOWS.fires(named("stockout_risk"), record) is expected


@pytest.mark.parametrize(
    "invoices,amount,expected",
    [
        (11, 0, True),            # left side true
        (0, 100001, True),        # right side true
        (3, 2000, False),         # both false
        (10, 100000, False),      # both exactly at threshold
    ],
)
def test_overdue_ar(invoices: float, amount: float, expected: bool) -> None:
    record = {"overdue_invoices": invoices, "overdue_amount": amount}
    assert NO_WINDOWS.fires(named("overdue_ar"), record) is expected


# ---------------------------------------------------------------- operators


@pytest.mark.parametrize(
    "condition,record,expected",
    [
        ("a + b == 5", {"a": 2, "b": 3}, True),
        ("a - b == -1", {"a": 2, "b": 3}, True),
        ("a * b == 6", {"a": 2, "b": 3}, True),
        ("a / b == 0.5", {"a": 1, "b": 2}, True),
        ("a % b == 1", {"a": 7, "b": 3}, True),
        ("-a < 0", {"a": 4}, True),
        ("a != 1", {"a": 1}, False),
        ("a <= 1 AND a >= 1", {"a": 1}, True),
        ("NOT (a > 0)", {"a": 1}, False),
        ("a > 5 OR a < 0", {"a": 1}, False),
    ],
)
def test_operators(condition: str, record: dict, expected: bool) -> None:
    assert NO_WINDOWS.fires(one_rule(condition), record) is expected


@pytest.mark.parametrize("amount,expected", [(20000, True), (20500, False), (9000, False)])
def test_weekend_round_payment_uses_modulo(amount: float, expected: bool) -> None:
    record = {"is_weekend": 1, "amount": amount}
    assert NO_WINDOWS.fires(named("weekend_round_payment"), record) is expected


@pytest.mark.parametrize("missing,expected", [(0, False), (2, True)])
def test_bad_record_uses_not(missing: int, expected: bool) -> None:
    assert NO_WINDOWS.fires(named("bad_record"), {"missing_fields": missing}) is expected


# ---------------------------------------------------------------- window functions


@pytest.mark.parametrize("revenue,expected", [(1301, True), (1300, False), (900, False)])
def test_revenue_spike_uses_window_functions(revenue: float, expected: bool) -> None:
    windows = FixedWindowFunctions({"avg(revenue, 30d)": 1000, "stddev(revenue, 30d)": 100})
    assert Evaluator(windows).fires(named("revenue_spike"), {"revenue": revenue}) is expected


@pytest.mark.parametrize("pct,expected", [(-15.5, True), (-15, False), (3, False)])
def test_pct_change_is_a_percentage(pct: float, expected: bool) -> None:
    windows = FixedWindowFunctions({"pct_change(revenue, 7d)": pct})
    assert Evaluator(windows).fires(named("revenue_drop"), {}) is expected


def test_unconfigured_window_function_raises() -> None:
    with pytest.raises(EvaluationError) as info:
        NO_WINDOWS.fires(named("revenue_drop"), {})
    assert info.value.rule == "revenue_drop"
    assert "pct_change(revenue, 7d)" in str(info.value)


def test_fixed_window_functions_satisfy_the_protocol() -> None:
    assert isinstance(FixedWindowFunctions({}), WindowFunctions)


# ---------------------------------------------------------------- failures


def test_missing_metric_names_rule_and_metric() -> None:
    with pytest.raises(EvaluationError) as info:
        NO_WINDOWS.fires(named("large_txn"), {"vendor_id": "V-1"})
    assert info.value.rule == "large_txn"
    assert info.value.metric == "amount"
    assert "large_txn" in str(info.value) and "amount" in str(info.value)


def test_non_numeric_metric_raises() -> None:
    with pytest.raises(EvaluationError):
        NO_WINDOWS.fires(named("large_txn"), {"amount": "lots"})


@pytest.mark.parametrize("condition", ["a / b > 1", "a % b == 0"])
def test_division_or_modulo_by_zero_raises(condition: str) -> None:
    with pytest.raises(EvaluationError) as info:
        NO_WINDOWS.fires(one_rule(condition), {"a": 10, "b": 0})
    assert "zero" in str(info.value) and info.value.rule == "probe"


def test_or_short_circuits() -> None:
    assert NO_WINDOWS.fires(one_rule("a > 0 OR missing > 0"), {"a": 1}) is True


def test_and_short_circuits() -> None:
    assert NO_WINDOWS.fires(one_rule("a > 5 AND missing > 0"), {"a": 1}) is False


# ---------------------------------------------------------------- routing


def test_evaluate_runs_only_rules_on_the_stream_and_isolates_errors() -> None:
    windows = FixedWindowFunctions({"count_same(vendor_id, amount, 7d)": 1})
    record = {"amount": 60000, "is_weekend": 0}  # no vendor_id needed by the stub
    outcomes = Evaluator(windows).evaluate(AUDIT, Stream.PAYMENTS, record)

    assert [o.rule.name for o in outcomes] == ["large_txn", "duplicate_payment", "weekend_round_payment"]
    large, duplicate, weekend = outcomes
    assert large.fired and large.error is None and large.actions == large.rule.actions
    assert not duplicate.fired and duplicate.actions == ()
    assert not weekend.fired


def test_evaluate_reports_a_failing_rule_without_stopping() -> None:
    outcomes = NO_WINDOWS.evaluate(ANALYST, Stream.PAYMENTS, {"overdue_invoices": 1})
    (overdue,) = outcomes
    assert not overdue.fired
    assert overdue.error is not None and "overdue_amount" in overdue.error


def test_evaluate_on_a_stream_without_rules_is_empty() -> None:
    assert NO_WINDOWS.evaluate(Policy(()), Stream.SALES, {}) == ()


def test_outcome_is_a_frozen_value() -> None:
    outcome = RuleOutcome(named("large_txn"), True)
    assert outcome.error is None
    assert outcome.actions == named("large_txn").actions
