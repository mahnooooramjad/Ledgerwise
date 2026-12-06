"""Tests for syntax: the ANTLR grammar, error collection and AST building.

Covers ledgerwise.dsl.errors (CollectingErrorListener, SyntaxIssue),
ledgerwise.dsl.parser (parse_policy, parse_tree) and
ledgerwise.dsl.builder (AstBuilder).

Testing strategy (partitions):
- input validity: all rules valid (analyst, audit, demo) / some rules broken
  (broken.policy) / nothing valid (empty text, garbage characters).
- error kind: missing token (END removed) / misspelled keyword (WHN) /
  unknown character / lower-case keyword.
- lexer ties: keyword prefix of an ID ("avg" vs "avg_cost"); "revenue -5"
  is subtraction, not a negative literal; window vs number ("7d" vs "7").
- precedence: * over +, AND over OR, NOT over AND, left-associativity,
  parentheses overriding precedence; ParenCond vs ParenExpr lookahead.
- AST shape: revenue_spike, refund_surge, folded unary minus in revenue_drop.
- round trip: parse(str(rule)) == rule for all 14 rules and both policies.
- language coverage: the two policy files together use every stream, every
  function, every severity, every action verb, NOT/AND/OR, parentheses,
  unary minus, % and mixed precedence.
- result values: ParseResult and SyntaxIssue are frozen; parsing never raises.
"""

from __future__ import annotations

import dataclasses

import pytest

from ledgerwise.dsl.ast import (
    And,
    ArithOp,
    BinOp,
    CompOp,
    Comparison,
    Finding,
    FuncCall,
    FuncName,
    MetricRef,
    Neg,
    Not,
    Number,
    Or,
    Policy,
    Rule,
    Severity,
    SourcePos,
    Stream,
    TargetedAction,
    Verb,
    Window,
    iter_nodes,
)
from ledgerwise.dsl.errors import CollectingErrorListener, SyntaxIssue
from ledgerwise.dsl.generated.LedgerPolicyParser import LedgerPolicyParser
from ledgerwise.dsl.parser import ParseResult, parse_policy, parse_tree

from conftest import read_policy

ANALYST_RULES = (
    "revenue_drop", "revenue_spike", "margin_squeeze", "target_hit",
    "stockout_risk", "dead_stock", "overdue_ar", "churn_signal",
)
AUDIT_RULES = (
    "large_txn", "duplicate_payment", "weekend_round_payment",
    "over_limit_approval", "refund_surge", "bad_record",
)


def one_rule(condition: str, stream: str = "sales") -> Rule:
    """Parses a one-rule policy and returns its rule; fails on any error."""
    result = parse_policy(f"RULE r ON {stream} WHEN {condition} THEN EXPLAIN END")
    assert result.errors == (), result.errors
    (rule,) = result.policy.rules
    return rule


def rule_named(policy: Policy, name: str) -> Rule:
    return next(r for r in policy.rules if r.name == name)


# ---------------------------------------------------------------- valid files


def test_analyst_policy_parses_with_zero_errors(analyst_text: str) -> None:
    result = parse_policy(analyst_text)
    assert result.errors == ()
    assert result.valid_rule_names == ANALYST_RULES
    assert result.policy.rule_names == ANALYST_RULES


def test_audit_policy_parses_with_zero_errors(audit_text: str) -> None:
    result = parse_policy(audit_text)
    assert result.errors == ()
    assert result.valid_rule_names == AUDIT_RULES


def test_all_fourteen_rules_parse(analyst_text: str, audit_text: str) -> None:
    rules = parse_policy(analyst_text).policy.rules + parse_policy(audit_text).policy.rules
    assert len(rules) == 14
    assert len({r.name for r in rules}) == 14


def test_demo_policy_holds_only_revenue_spike() -> None:
    result = parse_policy(read_policy("demo"))
    assert result.errors == ()
    assert result.valid_rule_names == ("revenue_spike",)


# ---------------------------------------------------------------- error recovery


def test_broken_policy_reports_two_errors_on_the_right_lines() -> None:
    result = parse_policy(read_policy("broken"))
    assert len(result.errors) == 2
    missing_end, misspelled = result.errors
    # stockout_risk (lines 10-12) has no END: detected at the next RULE, line 15.
    assert (missing_end.line, missing_end.column) == (15, 0)
    assert "'RULE'" in missing_end.message and "'END'" in missing_end.message
    # large_txn spells WHEN as WHN on line 16, column 2.
    assert (misspelled.line, misspelled.column) == (16, 2)
    assert "'WHN'" in misspelled.message and "'WHEN'" in misspelled.message


def test_broken_policy_recovers_three_of_five_rules() -> None:
    result = parse_policy(read_policy("broken"))
    assert result.valid_rule_names == ("revenue_drop", "bad_record", "overdue_ar")
    assert result.policy.rule_names == result.valid_rule_names


def test_recovered_rule_equals_the_same_rule_from_a_clean_file(analyst_text: str) -> None:
    broken = parse_policy(read_policy("broken")).policy
    clean = parse_policy(analyst_text).policy
    assert rule_named(broken, "overdue_ar") == rule_named(clean, "overdue_ar")


@pytest.mark.parametrize("text", ["", "   \n# only a comment\n", "@@@ $$$", "RULE", "END END"])
def test_hopeless_input_reports_errors_without_raising(text: str) -> None:
    result = parse_policy(text)
    assert result.errors
    assert result.policy == Policy(())
    assert result.valid_rule_names == ()


def test_unknown_character_is_reported_by_the_parser() -> None:
    result = parse_policy("RULE r ON sales WHEN revenue > 5 $ THEN EXPLAIN END")
    assert len(result.errors) >= 1
    assert result.errors[0].line == 1 and "'$'" in result.errors[0].message
    assert result.valid_rule_names == ()


def test_lower_case_keyword_is_an_error() -> None:
    result = parse_policy("RULE r ON sales when revenue > 5 THEN EXPLAIN END")
    assert "'when'" in result.errors[0].message


def test_upper_case_metric_is_one_unknown_word_error() -> None:
    result = parse_policy("RULE r ON sales WHEN Revenue > 5 THEN EXPLAIN END")
    assert len(result.errors) == 1
    assert "'Revenue'" in result.errors[0].message


def test_listener_collects_instead_of_raising() -> None:
    listener = CollectingErrorListener()
    listener.syntaxError(None, None, 3, 7, "boom", None)
    listener.syntaxError(None, None, 4, 0, "bang", None)
    assert listener.issues == (SyntaxIssue(3, 7, "boom"), SyntaxIssue(4, 0, "bang"))


def test_syntax_issue_prints_like_antlr() -> None:
    assert str(SyntaxIssue(15, 0, "missing 'END'")) == "line 15:0 missing 'END'"


def test_result_values_are_frozen() -> None:
    result = parse_policy("RULE r ON sales WHEN a > 1 THEN EXPLAIN END")
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.errors = ()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        SyntaxIssue(1, 0, "x").line = 2  # type: ignore[misc]
    assert isinstance(result, ParseResult)
    assert isinstance(result.errors, tuple)
    assert isinstance(result.valid_rule_names, tuple)


# ---------------------------------------------------------------- lexer ties


def test_function_name_prefix_stays_an_identifier() -> None:
    rule = one_rule("avg_cost > avg(avg_cost, 7d)")
    assert rule.condition == Comparison(
        CompOp.GT,
        MetricRef("avg_cost"),
        FuncCall(FuncName.AVG, ("avg_cost",), Window(7, "d")),
    )


def test_minus_before_number_is_subtraction() -> None:
    rule = one_rule("revenue -5 > 0")
    assert rule.condition.left == BinOp(ArithOp.SUB, MetricRef("revenue"), Number(5))


def test_window_units_and_decimals() -> None:
    rule = one_rule("count(refund_amount, 24h) > 2.5", stream="returns")
    assert rule.condition == Comparison(
        CompOp.GT, FuncCall(FuncName.COUNT, ("refund_amount",), Window(24, "h")), Number(2.5)
    )


# ---------------------------------------------------------------- precedence


def test_multiplication_binds_tighter_than_addition() -> None:
    expr = one_rule("a + b * c > 0").condition.left
    assert expr == BinOp(ArithOp.ADD, MetricRef("a"), BinOp(ArithOp.MUL, MetricRef("b"), MetricRef("c")))


def test_parentheses_override_precedence() -> None:
    expr = one_rule("(a + b) * c > 0").condition.left
    assert expr == BinOp(ArithOp.MUL, BinOp(ArithOp.ADD, MetricRef("a"), MetricRef("b")), MetricRef("c"))


def test_subtraction_is_left_associative() -> None:
    expr = one_rule("a - b - c > 0").condition.left
    assert expr == BinOp(ArithOp.SUB, BinOp(ArithOp.SUB, MetricRef("a"), MetricRef("b")), MetricRef("c"))


def test_unary_minus_binds_tighter_than_multiplication() -> None:
    expr = one_rule("-a * b > 0").condition.left
    assert expr == BinOp(ArithOp.MUL, Neg(MetricRef("a")), MetricRef("b"))


def test_and_binds_tighter_than_or() -> None:
    cond = one_rule("a > 1 OR b > 1 AND c > 1").condition
    assert isinstance(cond, Or) and isinstance(cond.right, And)


def test_not_binds_tighter_than_and() -> None:
    cond = one_rule("NOT a > 1 AND b > 1").condition
    assert isinstance(cond, And) and isinstance(cond.left, Not)


def test_paren_condition_vs_paren_expression() -> None:
    cond = one_rule("(a > 1 OR b > 1) AND (a + b) > 2").condition
    assert isinstance(cond, And)
    assert isinstance(cond.left, Or)
    assert cond.right.left == BinOp(ArithOp.ADD, MetricRef("a"), MetricRef("b"))


# ---------------------------------------------------------------- AST shapes


def test_revenue_spike_shape(analyst_text: str) -> None:
    rule = rule_named(parse_policy(analyst_text).policy, "revenue_spike")
    window = Window(30, "d")
    assert rule.stream is Stream.SALES
    assert rule.condition == Comparison(
        CompOp.GT,
        MetricRef("revenue"),
        BinOp(
            ArithOp.ADD,
            FuncCall(FuncName.AVG, ("revenue",), window),
            BinOp(ArithOp.MUL, Number(3), FuncCall(FuncName.STDDEV, ("revenue",), window)),
        ),
    )
    assert [str(a) for a in rule.actions] == ["FLAG anomaly", "EXPLAIN"]


def test_refund_surge_shape(audit_text: str) -> None:
    rule = rule_named(parse_policy(audit_text).policy, "refund_surge")
    assert rule.condition == Or(
        Comparison(
            CompOp.GT,
            MetricRef("refund_rate"),
            BinOp(ArithOp.MUL, Number(2), FuncCall(FuncName.AVG, ("refund_rate",), Window(30, "d"))),
        ),
        Comparison(CompOp.GT, FuncCall(FuncName.COUNT, ("refund_amount",), Window(1, "d")), Number(50)),
    )
    assert rule.actions == (
        Finding(Severity.HIGH, "Refund surge"),
        TargetedAction(Verb.SUSPEND, "auto_refunds"),
    )


def test_unary_minus_on_a_literal_is_folded(analyst_text: str) -> None:
    rule = rule_named(parse_policy(analyst_text).policy, "revenue_drop")
    assert rule.condition.right == Number(-15)


def test_builder_records_source_positions(analyst_text: str) -> None:
    rule = rule_named(parse_policy(analyst_text).policy, "revenue_drop")
    assert rule.pos == SourcePos(5, 0)
    assert rule.condition.left.pos == SourcePos(6, 7)


# ---------------------------------------------------------------- round trip


@pytest.mark.parametrize("name", ANALYST_RULES + AUDIT_RULES)
def test_round_trip_each_rule(name: str, analyst_text: str, audit_text: str) -> None:
    text = analyst_text if name in ANALYST_RULES else audit_text
    rule = rule_named(parse_policy(text).policy, name)
    again = parse_policy(str(rule))
    assert again.errors == ()
    assert again.policy.rules == (rule,)


@pytest.mark.parametrize("name", ["analyst", "audit"])
def test_round_trip_whole_policy(name: str) -> None:
    policy = parse_policy(read_policy(name)).policy
    assert parse_policy(str(policy)).policy == policy


# ---------------------------------------------------------------- coverage


def test_policies_cover_the_whole_language(analyst_text: str, audit_text: str) -> None:
    policies = [parse_policy(analyst_text).policy, parse_policy(audit_text).policy]
    rules = [r for p in policies for r in p.rules]
    nodes = [n for p in policies for n in iter_nodes(p)]

    assert {r.stream for r in rules} == set(Stream)
    assert {n.name for n in nodes if isinstance(n, FuncCall)} == set(FuncName)
    assert {a.severity for r in rules for a in r.actions if hasattr(a, "severity")} == set(Severity)
    assert {a.verb for r in rules for a in r.actions} == set(Verb)
    assert any(isinstance(n, Not) for n in nodes)
    assert any(isinstance(n, And) for n in nodes)
    assert any(isinstance(n, Or) for n in nodes)
    assert any(isinstance(n, BinOp) and n.op is ArithOp.MOD for n in nodes)
    # Mixed precedence: an addition with a multiplication as an operand.
    assert any(
        isinstance(n, BinOp)
        and n.op.precedence == 1
        and any(isinstance(c, BinOp) and c.op.precedence == 2 for c in (n.left, n.right))
        for n in nodes
    )


def _contexts(tree, ctx_type) -> list:
    found = [tree] if isinstance(tree, ctx_type) else []
    for child in getattr(tree, "children", None) or []:
        found += _contexts(child, ctx_type)
    return found


def test_policies_use_parentheses_and_unary_minus(analyst_text: str, audit_text: str) -> None:
    # Both vanish from the AST (parentheses become structure, -15 is folded),
    # so they are checked on the ANTLR parse tree.
    analyst_tree, _ = parse_tree(analyst_text)
    audit_tree, _ = parse_tree(audit_text)
    trees = [analyst_tree, audit_tree]
    assert any(_contexts(t, LedgerPolicyParser.ParenCondContext) for t in trees)
    assert any(_contexts(t, LedgerPolicyParser.NegExprContext) for t in trees)


def test_parse_tree_returns_errors_too() -> None:
    tree, errors = parse_tree(read_policy("broken"))
    assert isinstance(tree, LedgerPolicyParser.PolicyContext)
    assert len(errors) == 2
