"""Semantics of LedgerPolicy: a recursive evaluator over the AST.

Meaning of a rule
-----------------
A rule is evaluated against one record of its stream at a time. The rule
*fires* for a record exactly when its condition is true for that record;
firing means its actions are due, in the order written.

This evaluator is level-triggered: if two consecutive records both satisfy a
condition, the rule fires for both. Edge-triggering (fire once when the
condition becomes true, re-arm when it becomes false) needs memory of the
previous state per rule; it belongs to the agent runtime of the semester
project, not to the language's evaluator.

Meaning of expressions and conditions
-------------------------------------
- Every expression denotes a float. Numbers denote themselves; a metric
  denotes the record's value for that key (int, float or bool, as float).
- ``+ - * /`` are IEEE float arithmetic. ``%`` is Python's float modulo
  (the result takes the sign of the divisor). A divisor of 0 for ``/`` or
  ``%`` is an EvaluationError, never inf or NaN.
- Unary minus negates.
- A window function denotes the float that the WindowFunctions provider
  returns for the call; see WindowFunctions for each function's meaning.
  ``pct_change`` is a percentage: -15 means a 15% fall.
- A comparison compares two floats with the usual operators; ``==`` and
  ``!=`` are exact float equality.
- ``NOT``, ``AND`` and ``OR`` are boolean operators. ``AND`` and ``OR``
  short-circuit left to right, so a right side that is not needed is not
  evaluated and cannot fail.

Failures
--------
A metric missing from the record, a non-numeric metric, a window function
call the provider cannot answer, and division or modulo by zero raise
EvaluationError, which names the rule (and the metric, if one is involved).
``Evaluator.evaluate`` catches it per rule, so one bad rule never stops the
other rules on the same record.
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ledgerwise.dsl.ast import (
    Action,
    And,
    ArithOp,
    BinOp,
    CompOp,
    Comparison,
    Condition,
    Expr,
    FuncCall,
    MetricRef,
    Neg,
    Not,
    Number,
    Or,
    Policy,
    Rule,
    Stream,
)

#: A record as it arrives on a stream: metric name -> value.
type Record = Mapping[str, object]


class EvaluationError(Exception):
    """A rule could not be evaluated against a record.

    Requires: ``rule`` is the rule's name; ``message`` explains the failure;
        ``metric`` names the metric involved, if any.
    Effects: ``str()`` is ``rule <rule>: <message>``.
    Raises: nothing.
    """

    def __init__(self, rule: str, message: str, metric: str | None = None) -> None:
        super().__init__(f"rule {rule}: {message}")
        self.rule = rule
        self.metric = metric


@runtime_checkable
class WindowFunctions(Protocol):
    """Provider of window-function values over a stream's recent history.

    Meaning of each function over the window (e.g. 30d = last 30 days):
    ``avg``/``sum``/``count``/``stddev`` of the metric's values;
    ``pct_change`` = (latest - earliest) / earliest * 100, a percentage;
    ``count_same`` = how many records in the window have the same values as
    the current record in all listed fields (the current one included).

    Requires: implementations answer every call that passed validation, or
        raise LookupError.
    Effects: implementations may read history; they must not change the record.
    Raises: see ``value``.
    """

    def value(self, call: FuncCall, stream: Stream, record: Record) -> float:
        """Computes one window function for the current record.

        Requires: ``call`` passed semantic validation (it has a window and
            the right number of arguments); ``record`` arrived on ``stream``.
        Returns: the function's value as defined in the class docstring.
        Raises: LookupError if the value cannot be provided.
        """
        ...


class FixedWindowFunctions:
    """A WindowFunctions stub that returns fixed values, for tests and demos.

    Requires: ``values`` maps a call's LedgerPolicy text, exactly as
        ``str(call)`` prints it (e.g. ``"avg(revenue, 30d)"``), to its value.
    Effects: copies ``values``; later changes to the argument have no effect.
    Raises: nothing on construction.
    """

    def __init__(self, values: Mapping[str, float]) -> None:
        self._values: dict[str, float] = dict(values)

    def value(self, call: FuncCall, stream: Stream, record: Record) -> float:
        """Looks up the fixed value of a call.

        Requires: nothing.
        Returns: ``values[str(call)]`` as a float, whatever the stream and record.
        Raises: LookupError if no value was configured for ``str(call)``.
        """
        key = str(call)
        if key not in self._values:
            raise LookupError(f"no value configured for {key}")
        return float(self._values[key])


@dataclass(frozen=True, slots=True)
class RuleOutcome:
    """The result of evaluating one rule against one record.

    Requires: ``fired`` is False whenever ``error`` is not None.
    Effects: none; immutable value.
    Raises: nothing.
    """

    rule: Rule
    fired: bool
    error: str | None = None

    @property
    def actions(self) -> tuple[Action, ...]:
        """Returns the rule's actions if it fired, else an empty tuple.

        Requires: nothing.
        Raises: nothing.
        """
        return self.rule.actions if self.fired else ()


_ARITH: dict[ArithOp, Callable[[float, float], float]] = {
    ArithOp.ADD: operator.add,
    ArithOp.SUB: operator.sub,
    ArithOp.MUL: operator.mul,
    ArithOp.DIV: operator.truediv,
    ArithOp.MOD: operator.mod,
}

_COMPARE: dict[CompOp, Callable[[float, float], bool]] = {
    CompOp.LT: operator.lt,
    CompOp.LE: operator.le,
    CompOp.GT: operator.gt,
    CompOp.GE: operator.ge,
    CompOp.EQ: operator.eq,
    CompOp.NE: operator.ne,
}


class Evaluator:
    """Interprets rules against records, following the module's semantics.

    Requires: ``functions`` provides window-function values.
    Effects: none; evaluation reads the record and the provider only.
    Raises: nothing on construction.
    """

    def __init__(self, functions: WindowFunctions) -> None:
        self._functions = functions

    # ------------------------------------------------------------ expressions

    def eval_expr(self, expr: Expr, record: Record, rule: Rule) -> float:
        """Computes the value of an expression for one record.

        Requires: ``expr`` belongs to ``rule``; ``record`` arrived on ``rule.stream``.
        Returns: the expression's float value (see module docstring).
        Raises: EvaluationError for a missing or non-numeric metric, an
            unavailable window function, or division/modulo by zero.
        """
        match expr:
            case Number(value=value):
                return float(value)
            case MetricRef(name=name):
                return self._metric(name, record, rule)
            case Neg(operand=operand):
                return -self.eval_expr(operand, record, rule)
            case BinOp(op=op, left=left, right=right):
                lhs = self.eval_expr(left, record, rule)
                rhs = self.eval_expr(right, record, rule)
                if op in (ArithOp.DIV, ArithOp.MOD) and rhs == 0:
                    raise EvaluationError(rule.name, f"{'division' if op is ArithOp.DIV else 'modulo'} by zero in '{expr}'")
                return _ARITH[op](lhs, rhs)
            case FuncCall():
                try:
                    return self._functions.value(expr, rule.stream, record)
                except LookupError as err:
                    raise EvaluationError(rule.name, f"window function {expr} unavailable: {err}") from err
        raise TypeError(f"not an expression: {expr!r}")  # unreachable for valid ASTs

    def _metric(self, name: str, record: Record, rule: Rule) -> float:
        if name not in record:
            raise EvaluationError(rule.name, f"metric '{name}' missing from the {rule.stream.value} record", name)
        value = record[name]
        if not isinstance(value, (int, float)):  # bool is an int
            raise EvaluationError(rule.name, f"metric '{name}' is not numeric: {value!r}", name)
        return float(value)

    # ------------------------------------------------------------ conditions

    def eval_condition(self, cond: Condition, record: Record, rule: Rule) -> bool:
        """Decides a condition for one record, short-circuiting AND/OR.

        Requires: as for ``eval_expr``.
        Returns: the condition's truth value (see module docstring).
        Raises: EvaluationError as for ``eval_expr``, only for the parts of
            the condition that short-circuiting actually evaluates.
        """
        match cond:
            case Comparison(op=op, left=left, right=right):
                return _COMPARE[op](self.eval_expr(left, record, rule), self.eval_expr(right, record, rule))
            case Not(operand=operand):
                return not self.eval_condition(operand, record, rule)
            case And(left=left, right=right):
                return self.eval_condition(left, record, rule) and self.eval_condition(right, record, rule)
            case Or(left=left, right=right):
                return self.eval_condition(left, record, rule) or self.eval_condition(right, record, rule)
        raise TypeError(f"not a condition: {cond!r}")  # unreachable for valid ASTs

    # ------------------------------------------------------------ rules

    def fires(self, rule: Rule, record: Record) -> bool:
        """Decides whether a rule fires for one record.

        Requires: ``record`` arrived on ``rule.stream``; ``rule`` passed
            semantic validation.
        Returns: True iff the rule's condition is true for ``record``.
        Raises: EvaluationError as for ``eval_condition``.
        """
        return self.eval_condition(rule.condition, record, rule)

    def evaluate(self, policy: Policy, stream: Stream, record: Record) -> tuple[RuleOutcome, ...]:
        """Runs every rule of a policy that watches the record's stream.

        This is the automatic trigger: call it once per arriving record.

        Requires: ``record`` arrived on ``stream``.
        Returns: one RuleOutcome per rule in ``policy.rules_on(stream)``, in
            policy order. A rule that raised EvaluationError has
            ``fired=False`` and ``error`` set to the error's text.
        Raises: nothing for EvaluationError; other exceptions propagate.
        """
        outcomes: list[RuleOutcome] = []
        for rule in policy.rules_on(stream):
            try:
                outcomes.append(RuleOutcome(rule, self.fires(rule, record)))
            except EvaluationError as err:
                outcomes.append(RuleOutcome(rule, False, str(err)))
        return tuple(outcomes)
