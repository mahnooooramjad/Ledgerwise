"""Tests for the immutable LedgerPolicy AST (ledgerwise.dsl.ast).

Testing strategy (partitions):
- construction: every node type with valid fields; enum values match the
  grammar's spelling.
- invariants (__post_init__): wrong field type -> TypeError; bad value ->
  ValueError. Partitions: identifier malformed / reserved / valid; sequence
  given as list / tuple; sequence empty / non-empty; verb allowed / not
  allowed for the action kind; message with quote or newline / clean;
  window amount 0 / positive, unit valid / invalid; number finite / NaN / bool;
  Neg operand Number (must be folded) / other.
- folding: negate(Number) -> Number with flipped sign; negate(other) -> Neg.
- immutability: assigning any field raises FrozenInstanceError; every
  sequence field is a tuple.
- equality: structurally equal nodes are equal and hash equal; source
  positions do not take part in equality.
- __str__: atoms, every operator, parentheses needed / not needed by
  precedence and left-associativity, number formatting (integral, decimal,
  negative), actions, a full rule.
"""

from __future__ import annotations

import dataclasses
import math

import pytest

from ledgerwise.dsl.ast import (
    Alert,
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
    Reorder,
    Rule,
    Severity,
    SimpleAction,
    SourcePos,
    Stream,
    TargetedAction,
    Verb,
    Window,
    negate,
)

# ---------------------------------------------------------------- helpers

A = MetricRef("a")
B = MetricRef("b")
C = MetricRef("c")


def cmp(left, right=Number(0), op: CompOp = CompOp.GT) -> Comparison:
    return Comparison(op, left, right)


def simple_rule(**overrides) -> Rule:
    fields = dict(
        name="large_txn",
        stream=Stream.PAYMENTS,
        condition=cmp(MetricRef("amount"), Number(50000)),
        actions=(Finding(Severity.HIGH, "Large payment"), TargetedAction(Verb.HOLD, "transaction")),
    )
    fields.update(overrides)
    return Rule(**fields)


# ---------------------------------------------------------------- construction


def test_enums_use_grammar_spelling() -> None:
    assert [s.value for s in Stream] == [
        "sales", "inventory", "payments", "approvals", "returns", "customers",
    ]
    assert [s.value for s in Severity] == ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    assert [f.value for f in FuncName] == [
        "avg", "sum", "count", "stddev", "pct_change", "count_same",
    ]
    assert {o.value for o in CompOp} == {"<", "<=", ">", ">=", "==", "!="}
    assert {o.value for o in ArithOp} == {"+", "-", "*", "/", "%"}
    assert {v.value for v in Verb} == {
        "ALERT", "FINDING", "FLAG", "ESCALATE", "RECOMMEND", "DRILLDOWN",
        "REPORT", "HOLD", "SUSPEND", "REORDER", "QUARANTINE", "EXPLAIN",
    }


def test_valid_rule_constructs() -> None:
    rule = simple_rule()
    assert rule.name == "large_txn"
    assert rule.stream is Stream.PAYMENTS
    assert len(rule.actions) == 2


def test_policy_may_be_empty_and_finds_rules_by_stream() -> None:
    assert Policy(()).rules == ()
    sales = simple_rule(name="r1", stream=Stream.SALES)
    pay = simple_rule(name="r2")
    policy = Policy((sales, pay))
    assert policy.rules_on(Stream.PAYMENTS) == (pay,)
    assert policy.rule_names == ("r1", "r2")


def test_actions_report_their_verb() -> None:
    assert Alert(Severity.LOW, "x").verb is Verb.ALERT
    assert Finding(Severity.LOW, "x").verb is Verb.FINDING
    assert Reorder(5).verb is Verb.REORDER
    assert TargetedAction(Verb.FLAG, "anomaly").verb is Verb.FLAG
    assert SimpleAction(Verb.EXPLAIN).verb is Verb.EXPLAIN


# ---------------------------------------------------------------- invariants


@pytest.mark.parametrize("name", ["Revenue", "9lives", "has-dash", "", "avg", "sales"])
def test_metric_name_must_be_a_non_reserved_identifier(name: str) -> None:
    with pytest.raises(ValueError):
        MetricRef(name)


def test_metric_name_with_reserved_prefix_is_fine() -> None:
    assert MetricRef("avg_cost").name == "avg_cost"


def test_sequences_must_be_tuples() -> None:
    with pytest.raises(TypeError):
        simple_rule(actions=[SimpleAction(Verb.EXPLAIN)])
    with pytest.raises(TypeError):
        Policy([simple_rule()])
    with pytest.raises(TypeError):
        FuncCall(FuncName.AVG, ["revenue"], Window(30, "d"))


def test_rule_needs_at_least_one_action() -> None:
    with pytest.raises(ValueError):
        simple_rule(actions=())


def test_func_call_needs_at_least_one_argument() -> None:
    with pytest.raises(ValueError):
        FuncCall(FuncName.AVG, (), Window(30, "d"))


def test_wrong_field_types_are_rejected() -> None:
    with pytest.raises(TypeError):
        simple_rule(stream="payments")
    with pytest.raises(TypeError):
        simple_rule(condition=MetricRef("amount"))  # an Expr is not a Condition
    with pytest.raises(TypeError):
        BinOp("+", A, B)
    with pytest.raises(TypeError):
        And(A, cmp(B))


@pytest.mark.parametrize("verb", [Verb.ALERT, Verb.QUARANTINE, Verb.REORDER])
def test_targeted_action_rejects_non_targeted_verbs(verb: Verb) -> None:
    with pytest.raises(ValueError):
        TargetedAction(verb, "x")


@pytest.mark.parametrize("verb", [Verb.FLAG, Verb.FINDING])
def test_simple_action_rejects_non_simple_verbs(verb: Verb) -> None:
    with pytest.raises(ValueError):
        SimpleAction(verb)


@pytest.mark.parametrize("message", ['say "hi"', "two\nlines", "cr\r"])
def test_message_must_fit_in_a_string_literal(message: str) -> None:
    with pytest.raises(ValueError):
        Alert(Severity.LOW, message)


@pytest.mark.parametrize("amount,unit", [(0, "d"), (7, "w"), (-1, "h")])
def test_window_rejects_bad_values(amount: int, unit: str) -> None:
    with pytest.raises(ValueError):
        Window(amount, unit)


@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_number_must_be_finite(value: float) -> None:
    with pytest.raises(ValueError):
        Number(value)


def test_number_rejects_bool() -> None:
    with pytest.raises(TypeError):
        Number(True)


def test_reorder_quantity_cannot_be_negative() -> None:
    with pytest.raises(ValueError):
        Reorder(-1)


def test_neg_of_number_must_be_folded() -> None:
    with pytest.raises(ValueError):
        Neg(Number(5))


# ---------------------------------------------------------------- folding


def test_negate_folds_numbers() -> None:
    assert negate(Number(15)) == Number(-15)
    assert negate(Number(-2.5)) == Number(2.5)


def test_negate_wraps_other_expressions() -> None:
    assert negate(A) == Neg(A)
    assert negate(negate(A)) == Neg(Neg(A))


# ---------------------------------------------------------------- immutability


@pytest.mark.parametrize(
    "node,field_name,value",
    [
        (Number(1), "value", 2),
        (A, "name", "b"),
        (BinOp(ArithOp.ADD, A, B), "op", ArithOp.SUB),
        (cmp(A), "op", CompOp.LT),
        (Alert(Severity.LOW, "x"), "severity", Severity.HIGH),
        (simple_rule(), "name", "other"),
        (Policy(()), "rules", ()),
    ],
)
def test_assigning_a_field_raises(node, field_name: str, value) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(node, field_name, value)


def test_sequence_fields_are_tuples() -> None:
    call = FuncCall(FuncName.COUNT_SAME, ("vendor_id", "amount"), Window(7, "d"))
    rule = simple_rule()
    assert isinstance(call.args, tuple)
    assert isinstance(rule.actions, tuple)
    assert isinstance(Policy((rule,)).rules, tuple)


# ---------------------------------------------------------------- equality


def test_structural_equality_and_hash() -> None:
    left = BinOp(ArithOp.ADD, MetricRef("a"), Number(1))
    right = BinOp(ArithOp.ADD, MetricRef("a"), Number(1))
    assert left == right
    assert hash(left) == hash(right)


def test_positions_do_not_affect_equality() -> None:
    assert MetricRef("a", SourcePos(3, 4)) == MetricRef("a", SourcePos(9, 9))
    assert simple_rule(pos=SourcePos(1, 0)) == simple_rule(pos=SourcePos(20, 0))


# ---------------------------------------------------------------- __str__


@pytest.mark.parametrize(
    "expr,text",
    [
        (Number(15), "15"),
        (Number(2.5), "2.5"),
        (Number(-15), "-15"),
        (Number(0.0001), "0.0001"),
        (A, "a"),
        (FuncCall(FuncName.AVG, ("revenue",), Window(30, "d")), "avg(revenue, 30d)"),
        (FuncCall(FuncName.AVG, ("revenue",), None), "avg(revenue)"),
        (FuncCall(FuncName.COUNT_SAME, ("vendor_id", "amount"), Window(7, "d")),
         "count_same(vendor_id, amount, 7d)"),
        (BinOp(ArithOp.ADD, A, BinOp(ArithOp.MUL, B, C)), "a + b * c"),
        (BinOp(ArithOp.MUL, BinOp(ArithOp.ADD, A, B), C), "(a + b) * c"),
        (BinOp(ArithOp.SUB, BinOp(ArithOp.SUB, A, B), C), "a - b - c"),
        (BinOp(ArithOp.SUB, A, BinOp(ArithOp.SUB, B, C)), "a - (b - c)"),
        (BinOp(ArithOp.MOD, A, Number(1000)), "a % 1000"),
        (Neg(A), "-a"),
        (Neg(BinOp(ArithOp.ADD, A, B)), "-(a + b)"),
    ],
)
def test_expr_str(expr, text: str) -> None:
    assert str(expr) == text


@pytest.mark.parametrize(
    "cond,text",
    [
        (cmp(A, Number(1), CompOp.LE), "a <= 1"),
        (And(cmp(A), Or(cmp(B), cmp(C))), "a > 0 AND (b > 0 OR c > 0)"),
        (Or(And(cmp(A), cmp(B)), cmp(C)), "a > 0 AND b > 0 OR c > 0"),
        (And(And(cmp(A), cmp(B)), cmp(C)), "a > 0 AND b > 0 AND c > 0"),
        (And(cmp(A), And(cmp(B), cmp(C))), "a > 0 AND (b > 0 AND c > 0)"),
        (Not(cmp(A, Number(0), CompOp.EQ)), "NOT (a == 0)"),
    ],
)
def test_condition_str(cond, text: str) -> None:
    assert str(cond) == text


@pytest.mark.parametrize(
    "action,text",
    [
        (Alert(Severity.HIGH, "Weekly revenue down >15%"), 'ALERT HIGH "Weekly revenue down >15%"'),
        (Finding(Severity.CRITICAL, "x"), 'FINDING CRITICAL "x"'),
        (TargetedAction(Verb.ESCALATE, "cfo"), "ESCALATE cfo"),
        (Reorder(200), "REORDER 200"),
        (SimpleAction(Verb.QUARANTINE), "QUARANTINE"),
    ],
)
def test_action_str(action, text: str) -> None:
    assert str(action) == text


def test_rule_str_is_valid_ledgerpolicy() -> None:
    assert str(simple_rule()) == (
        "RULE large_txn ON payments\n"
        "  WHEN amount > 50000\n"
        '  THEN FINDING HIGH "Large payment"; HOLD transaction\n'
        "END"
    )


def test_policy_str_separates_rules_with_blank_lines() -> None:
    rule = simple_rule()
    assert str(Policy((rule, rule))) == f"{rule}\n\n{rule}\n"
