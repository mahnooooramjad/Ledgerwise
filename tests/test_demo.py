"""Tests for the ASCII AST renderer (ledgerwise.dsl.tree) and the demo.

Testing strategy (partitions):
- render_tree: leaf node / node with one child / nested children (last vs
  non-last child connectors) / a whole rule / a whole policy; every node
  type gets a label; output is pure ASCII.
- demo: runs end to end without raising; prints the four sections in
  order; section (a) groups rules by role; (b) shows 2 errors and 3
  recovered rules; (c) shows 3 semantic issues; (d) has at least two
  FIRED rules, at least one "not fired", and one EvaluationError reported.
"""

from __future__ import annotations

import io

from ledgerwise import demo
from ledgerwise.dsl.ast import MetricRef, Number, Policy
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.dsl.tree import render_tree

from conftest import read_policy


def test_leaf_renders_as_one_line() -> None:
    assert render_tree(MetricRef("amount")) == "MetricRef amount"
    assert render_tree(Number(-15)) == "Number -15"


def test_rule_tree_uses_ascii_connectors() -> None:
    rule = parse_policy(
        'RULE large_txn ON payments WHEN amount > 50000 '
        'THEN FINDING HIGH "Large payment"; HOLD transaction END'
    ).policy.rules[0]
    assert render_tree(rule) == "\n".join(
        [
            "Rule large_txn ON payments",
            "+-- WHEN",
            "|   `-- Comparison >",
            "|       +-- MetricRef amount",
            "|       `-- Number 50000",
            "`-- THEN",
            '    +-- Finding HIGH "Large payment"',
            "    `-- TargetedAction HOLD transaction",
        ]
    )


def test_every_node_type_has_a_label() -> None:
    text = read_policy("analyst") + read_policy("audit")
    rendered = render_tree(parse_policy(text).policy)
    for label in (
        "Policy", "Rule", "Comparison", "And", "Or", "Not", "BinOp", "FuncCall",
        "Number", "MetricRef", "Alert", "Finding", "TargetedAction", "Reorder", "SimpleAction",
    ):
        assert label in rendered
    assert rendered.isascii()


def test_func_call_label_shows_window() -> None:
    rule = parse_policy(read_policy("demo")).policy.rules[0]
    assert "FuncCall avg(revenue) window 30d" in render_tree(rule)


def test_neg_has_a_label() -> None:
    rule = parse_policy("RULE r ON sales WHEN -revenue < 0 THEN EXPLAIN END").policy.rules[0]
    assert "Neg" in render_tree(rule)


def test_empty_policy_renders() -> None:
    assert render_tree(Policy(())) == "Policy"


def run_demo() -> str:
    out = io.StringIO()
    demo.main(out)
    return out.getvalue()


def test_demo_prints_four_sections_in_order() -> None:
    text = run_demo()
    headers = [
        "(a) Rule ASTs",
        "(b) Error recovery demo",
        "(c) Semantic validation demo",
        "(d) Automatic trigger demo",
    ]
    positions = [text.index(h) for h in headers]
    assert positions == sorted(positions)
    assert text.index("ANALYST role") < text.index("AUDIT role") < positions[1]


def test_demo_error_and_validation_sections() -> None:
    text = run_demo()
    recovery = text[text.index("(b) Error recovery demo"):text.index("(c) Semantic validation demo")]
    assert "Syntax errors: 2" in recovery
    assert "Recovered 3 of 5 rules: revenue_drop, bad_record, overdue_ar" in recovery
    semantic = text[text.index("(c) Semantic validation demo"):text.index("(d) Automatic trigger demo")]
    assert "Semantic issues: 3" in semantic


def test_demo_trigger_section() -> None:
    text = run_demo()
    trigger = text[text.index("(d) Automatic trigger demo"):]
    assert trigger.count("FIRED") >= 2
    assert "not fired" in trigger
    assert "EvaluationError" in trigger
