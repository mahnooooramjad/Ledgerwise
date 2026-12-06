"""Tests for semantic validation (ledgerwise.dsl.validator).

Testing strategy (partitions):
- whole files: valid (analyst, audit: zero issues) / invalid_semantics
  (exactly three issues, one per rule, all three rules excluded).
- single-metric functions (avg, sum, count, stddev, pct_change):
  window present / missing; argument count 1 / 2.
- count_same: field count 1 / 2 / 3; window present / missing.
- schema: metric in its stream's schema / in another stream's schema / in
  no schema; metric used directly / as a function argument.
- REORDER quantity: positive whole / zero / fractional.
- rule names: unique / duplicated (later duplicate excluded).
- mixtures: valid rules keep their order when invalid ones are dropped.
- STREAM_SCHEMAS: has every stream, lists exactly the metrics the 14 rules
  use, cannot be modified.
- SemanticIssue: frozen value, prints with its position and rule.
"""

from __future__ import annotations

import dataclasses

import pytest

from ledgerwise.dsl.ast import FuncCall, MetricRef, Stream, iter_nodes
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.dsl.validator import STREAM_SCHEMAS, SemanticIssue, ValidationResult, validate

from conftest import read_policy


def check(text: str) -> ValidationResult:
    """Parses (asserting no syntax errors) and validates policy text."""
    parsed = parse_policy(text)
    assert parsed.errors == (), parsed.errors
    return validate(parsed.policy)


def rule(condition: str, stream: str = "sales", actions: str = "EXPLAIN", name: str = "r") -> str:
    return f"RULE {name} ON {stream} WHEN {condition} THEN {actions} END\n"


# ---------------------------------------------------------------- whole files


@pytest.mark.parametrize("name", ["analyst", "audit", "demo"])
def test_valid_policies_have_no_semantic_issues(name: str) -> None:
    text = read_policy(name)
    result = check(text)
    assert result.issues == ()
    assert result.policy == parse_policy(text).policy


def test_invalid_semantics_policy_has_exactly_three_issues() -> None:
    result = check(read_policy("invalid_semantics"))
    assert len(result.issues) == 3
    no_window, one_field, wrong_stream = result.issues

    assert (no_window.line, no_window.column, no_window.rule) == (6, 17, "avg_without_window")
    assert "window" in no_window.message

    assert (one_field.line, one_field.column, one_field.rule) == (12, 7, "count_same_one_field")
    assert "at least 2" in one_field.message

    assert (wrong_stream.line, wrong_stream.column, wrong_stream.rule) == (18, 7, "wrong_stream_metric")
    assert "overdue_amount" in wrong_stream.message and "inventory" in wrong_stream.message

    assert result.policy.rules == ()
    assert result.valid_rule_names == ()


# ---------------------------------------------------------------- functions

SINGLE = ["avg", "sum", "count", "stddev", "pct_change"]


@pytest.mark.parametrize("func", SINGLE)
def test_single_metric_function_with_window_is_valid(func: str) -> None:
    assert check(rule(f"{func}(revenue, 7d) > 1")).issues == ()


@pytest.mark.parametrize("func", SINGLE)
def test_single_metric_function_without_window_is_invalid(func: str) -> None:
    (issue,) = check(rule(f"{func}(revenue) > 1")).issues
    assert func in issue.message and "window" in issue.message


@pytest.mark.parametrize("func", SINGLE)
def test_single_metric_function_with_two_metrics_is_invalid(func: str) -> None:
    (issue,) = check(rule(f"{func}(revenue, unit_cost, 7d) > 1")).issues
    assert "exactly 1" in issue.message


def test_single_metric_function_can_break_both_checks() -> None:
    assert len(check(rule("avg(revenue, unit_cost) > 1")).issues) == 2


@pytest.mark.parametrize("fields", ["vendor_id, amount", "vendor_id, amount, is_weekend"])
def test_count_same_with_two_or_more_fields_is_valid(fields: str) -> None:
    assert check(rule(f"count_same({fields}, 7d) > 1", stream="payments")).issues == ()


def test_count_same_without_window_is_invalid() -> None:
    (issue,) = check(rule("count_same(vendor_id, amount) > 1", stream="payments")).issues
    assert "window" in issue.message


# ---------------------------------------------------------------- schema


def test_metric_from_another_stream_is_invalid() -> None:
    (issue,) = check(rule("stock_level < 5", stream="sales")).issues
    assert "stock_level" in issue.message and "sales" in issue.message


def test_unknown_metric_is_invalid() -> None:
    (issue,) = check(rule("profit_after_tax > 5")).issues
    assert "profit_after_tax" in issue.message


def test_function_argument_must_be_in_schema() -> None:
    (issue,) = check(rule("avg(stock_level, 7d) > 5")).issues
    assert "stock_level" in issue.message


# ---------------------------------------------------------------- actions and names


@pytest.mark.parametrize("quantity", ["0", "2.5"])
def test_reorder_needs_a_positive_whole_number(quantity: str) -> None:
    (issue,) = check(rule("stock_level < 5", stream="inventory", actions=f"REORDER {quantity}")).issues
    assert "REORDER" in issue.message


def test_duplicate_rule_name_is_reported_and_later_copy_dropped() -> None:
    text = rule("revenue > 1", name="dup") + rule("revenue > 2", name="dup")
    result = check(text)
    (issue,) = result.issues
    assert issue.rule == "dup" and issue.line == 2 and "duplicate" in issue.message
    assert len(result.policy.rules) == 1
    assert str(result.policy.rules[0].condition) == "revenue > 1"


def test_valid_rules_survive_and_keep_their_order() -> None:
    text = (
        rule("revenue > 1", name="first")
        + rule("avg(revenue) > 1", name="bad")
        + rule("revenue > 3", name="last")
    )
    result = check(text)
    assert result.valid_rule_names == ("first", "last")
    assert result.policy.rule_names == ("first", "last")
    assert [i.rule for i in result.issues] == ["bad"]


# ---------------------------------------------------------------- schema table


def test_schemas_list_exactly_the_metrics_the_fourteen_rules_use() -> None:
    assert set(STREAM_SCHEMAS) == set(Stream)
    used: dict[Stream, set[str]] = {s: set() for s in Stream}
    for name in ("analyst", "audit"):
        for r in parse_policy(read_policy(name)).policy.rules:
            for node in iter_nodes(r):
                if isinstance(node, MetricRef):
                    used[r.stream].add(node.name)
                elif isinstance(node, FuncCall):
                    used[r.stream].update(node.args)
    assert {s: set(m) for s, m in STREAM_SCHEMAS.items()} == used


def test_schemas_cannot_be_modified() -> None:
    with pytest.raises(TypeError):
        STREAM_SCHEMAS[Stream.SALES] = frozenset()  # type: ignore[index]
    assert isinstance(STREAM_SCHEMAS[Stream.SALES], frozenset)


def test_semantic_issue_is_a_frozen_value() -> None:
    issue = SemanticIssue(6, 17, "r", "avg needs a window")
    assert str(issue) == "line 6:17 rule r: avg needs a window"
    with pytest.raises(dataclasses.FrozenInstanceError):
        issue.line = 1  # type: ignore[misc]
