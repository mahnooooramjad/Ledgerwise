"""Semantic validation: checks that a parsed policy means something.

The grammar accepts ``avg(revenue)`` and ``count_same(vendor_id, 7d)``
because a context-free grammar cannot count arguments per function name or
know which metrics a stream carries. Those rules live here, after parsing:

1. ``avg``, ``sum``, ``count``, ``stddev`` and ``pct_change`` take exactly one
   metric and require a window.
2. ``count_same`` takes at least two fields and requires a window.
3. Every metric, used directly or as a function argument, belongs to the
   schema of the rule's stream (``STREAM_SCHEMAS``).
4. ``REORDER`` takes a positive whole number.
5. Rule names are unique within a policy; a later duplicate is rejected.

A rule with any issue is excluded; every other rule still loads.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from ledgerwise.dsl.ast import FuncCall, FuncName, MetricRef, Policy, Reorder, Rule, SourcePos, Stream, iter_nodes
from ledgerwise.dsl.errors import SemanticIssue

__all__ = ["STREAM_SCHEMAS", "SemanticIssue", "ValidationResult", "check_rule", "validate"]

#: Metric names each stream's records carry. Fixed for Assignment 2: exactly
#: the metrics the 14 rules of analyst.policy and audit.policy use.
STREAM_SCHEMAS: Mapping[Stream, frozenset[str]] = MappingProxyType(
    {
        Stream.SALES: frozenset({"revenue", "gross_margin", "unit_cost", "monthly_target", "missing_fields"}),
        Stream.INVENTORY: frozenset({"stock_level", "reorder_point", "days_since_last_sale", "stock_value"}),
        Stream.PAYMENTS: frozenset({"overdue_invoices", "overdue_amount", "amount", "vendor_id", "is_weekend"}),
        Stream.APPROVALS: frozenset({"amount", "approver_limit"}),
        Stream.RETURNS: frozenset({"refund_rate", "refund_amount"}),
        Stream.CUSTOMERS: frozenset({"active_customers"}),
    }
)

#: Functions over one metric.
SINGLE_METRIC_FUNCS: frozenset[FuncName] = frozenset(
    {FuncName.AVG, FuncName.SUM, FuncName.COUNT, FuncName.STDDEV, FuncName.PCT_CHANGE}
)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """The outcome of validating one policy.

    Requires: nothing beyond the field types.
    Effects: none; immutable value. Invariant: ``policy`` holds exactly the
        input rules that have no issue, in input order, and
        ``valid_rule_names == policy.rule_names``.
    Raises: nothing.
    """

    policy: Policy
    issues: tuple[SemanticIssue, ...]
    valid_rule_names: tuple[str, ...]


def _issue(rule: Rule, pos: SourcePos | None, message: str) -> SemanticIssue:
    where = pos or rule.pos
    line, column = (where.line, where.column) if where else (0, 0)
    return SemanticIssue(line, column, rule.name, message)


def _check_call(rule: Rule, call: FuncCall) -> list[SemanticIssue]:
    issues: list[SemanticIssue] = []
    name = call.name.value
    match call.name:
        case FuncName.COUNT_SAME if len(call.args) < 2:
            issues.append(_issue(rule, call.pos, f"{name} needs at least 2 fields to compare, got {len(call.args)}"))
        case f if f in SINGLE_METRIC_FUNCS and len(call.args) != 1:
            issues.append(_issue(rule, call.pos, f"{name} takes exactly 1 metric, got {len(call.args)}"))
        case _:
            pass
    if call.window is None:
        example = f"{name}({', '.join(call.args)}, 30d)"
        issues.append(_issue(rule, call.pos, f"{name} needs a window, e.g. {example}"))
    for arg in call.args:
        issues += _check_metric(rule, arg, call.pos)
    return issues


def _check_metric(rule: Rule, name: str, pos: SourcePos | None) -> list[SemanticIssue]:
    if name in STREAM_SCHEMAS[rule.stream]:
        return []
    return [_issue(rule, pos, f"metric '{name}' is not in the {rule.stream.value} schema")]


def check_rule(rule: Rule) -> tuple[SemanticIssue, ...]:
    """Checks one rule against semantic checks 1-4 (all but uniqueness).

    Requires: ``rule`` is an AST Rule.
    Returns: every issue found, in source (pre-order) order; empty iff the
        rule is semantically valid on its own.
    Raises: nothing.
    """
    issues: list[SemanticIssue] = []
    for node in iter_nodes(rule):
        match node:
            case FuncCall():
                issues += _check_call(rule, node)
            case MetricRef(name=name, pos=pos):
                issues += _check_metric(rule, name, pos)
            case Reorder(quantity=quantity) if quantity <= 0 or not float(quantity).is_integer():
                issues.append(_issue(rule, None, f"REORDER quantity must be a positive whole number, got {quantity}"))
            case _:
                pass
    return tuple(issues)


def validate(policy: Policy) -> ValidationResult:
    """Validates every rule of a policy and keeps the valid ones.

    Requires: ``policy`` is an AST Policy (normally ``parse_policy(...).policy``).
    Returns: a ValidationResult with all issues, ordered by rule then by
        position, and a Policy of the rules that have none. Of two rules with
        the same name the first is judged on its own merits and the later one
        is rejected as a duplicate.
    Raises: nothing.
    """
    issues: list[SemanticIssue] = []
    kept: list[Rule] = []
    first_seen: dict[str, Rule] = {}
    for rule in policy.rules:
        rule_issues = list(check_rule(rule))
        if rule.name in first_seen:
            first = first_seen[rule.name]
            where = f" (first defined on line {first.pos.line})" if first.pos else ""
            rule_issues.insert(0, _issue(rule, None, f"duplicate rule name '{rule.name}'{where}"))
        else:
            first_seen[rule.name] = rule
        issues += rule_issues
        if not rule_issues:
            kept.append(rule)
    valid = Policy(tuple(kept))
    return ValidationResult(valid, tuple(issues), valid.rule_names)
