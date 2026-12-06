"""Ledgerwise demo: python -m ledgerwise.demo

Prints four sections:
(a) every rule's AST as an ASCII tree, grouped by agent role;
(b) error recovery on policies/broken.policy;
(c) semantic validation on policies/invalid_semantics.policy;
(d) the automatic trigger: records arrive and every rule on their stream runs.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TextIO

from ledgerwise.dsl.ast import Policy, Stream
from ledgerwise.dsl.evaluator import Evaluator, FixedWindowFunctions, Record
from ledgerwise.dsl.parser import parse_file, parse_policy, parse_tree
from ledgerwise.dsl.tree import render_tree
from ledgerwise.dsl.validator import validate

POLICY_DIR = Path(__file__).resolve().parent.parent / "policies"

ROLES: tuple[tuple[str, str], ...] = (("ANALYST", "analyst.policy"), ("AUDIT", "audit.policy"))

#: Stub window-function values for the trigger demo, keyed by call text.
DEMO_WINDOWS: dict[str, float] = {
    "pct_change(revenue, 7d)": -22.5,
    "avg(revenue, 30d)": 10000,
    "stddev(revenue, 30d)": 800,
    "pct_change(unit_cost, 30d)": 12,
    "sum(revenue, 30d)": 250000,
    "count_same(vendor_id, amount, 7d)": 1,
}

#: Records that "arrive" in the trigger demo. The sales record deliberately
#: lacks monthly_target, so target_hit fails with an EvaluationError.
DEMO_RECORDS: tuple[tuple[Stream, Record], ...] = (
    (
        Stream.PAYMENTS,
        {"vendor_id": "V-1042", "amount": 75000, "is_weekend": 1, "overdue_invoices": 12, "overdue_amount": 40000},
    ),
    (
        Stream.SALES,
        {"revenue": 9200, "gross_margin": 18, "unit_cost": 41, "missing_fields": 0},
    ),
)

RULER = "=" * 72
THIN = "-" * 72


def _header(out: TextIO, title: str) -> None:
    print(RULER, file=out)
    print(title, file=out)
    print(RULER, file=out)


def load_role_policies() -> list[tuple[str, Policy]]:
    """Loads, parses and validates the two role policies.

    Requires: policies/analyst.policy and policies/audit.policy exist.
    Returns: ``[("ANALYST", policy), ("AUDIT", policy)]`` holding only rules
        free of syntax and semantic errors.
    Raises: OSError if a file cannot be read.
    """
    return [(role, validate(parse_file(POLICY_DIR / file).policy).policy) for role, file in ROLES]


def section_asts(out: TextIO) -> None:
    """Prints section (a): each rule's AST, grouped by role.

    Requires: ``out`` is writable. Effects: writes to ``out``. Raises: OSError
    if a policy file cannot be read.
    """
    _header(out, "(a) Rule ASTs")
    for role, file in ROLES:
        result = parse_file(POLICY_DIR / file)
        print(f"\n{role} role (policies/{file}, {len(result.policy.rules)} rules)", file=out)
        print(THIN, file=out)
        for rule in result.policy.rules:
            print(render_tree(rule), file=out)
            print(file=out)


def section_recovery(out: TextIO) -> None:
    """Prints section (b): syntax errors and recovered rules of broken.policy.

    Requires: ``out`` is writable. Effects: writes to ``out``. Raises: OSError
    if the file cannot be read.
    """
    _header(out, "(b) Error recovery demo: policies/broken.policy")
    text = (POLICY_DIR / "broken.policy").read_text(encoding="utf-8")
    result = parse_policy(text)
    tree, _ = parse_tree(text)  # only to name the rules that were skipped
    all_rules = [ctx.name.text if ctx.name else "?" for ctx in tree.policyRule()]
    recovered = list(result.valid_rule_names)
    skipped = [name for name in all_rules if name not in recovered]
    print(f"Syntax errors: {len(result.errors)}", file=out)
    for issue in result.errors:
        print(f"  {issue}", file=out)
    print(f"Recovered {len(recovered)} of {len(all_rules)} rules: {', '.join(recovered)}", file=out)
    print(f"Skipped: {', '.join(skipped)}", file=out)
    print("No exception was raised: errors are values, and the valid rules still load.\n", file=out)


def section_semantics(out: TextIO) -> None:
    """Prints section (c): semantic issues in invalid_semantics.policy.

    Requires: ``out`` is writable. Effects: writes to ``out``. Raises: OSError
    if the file cannot be read.
    """
    _header(out, "(c) Semantic validation demo: policies/invalid_semantics.policy")
    parsed = parse_file(POLICY_DIR / "invalid_semantics.policy")
    result = validate(parsed.policy)
    print(f"Parsed {len(parsed.policy.rules)} rules with {len(parsed.errors)} syntax errors.", file=out)
    print(f"Semantic issues: {len(result.issues)}", file=out)
    for issue in result.issues:
        print(f"  {issue}", file=out)
    loaded = ", ".join(result.valid_rule_names) or "none"
    print(f"Rules loaded after validation: {loaded}\n", file=out)


def section_trigger(out: TextIO) -> None:
    """Prints section (d): records arrive and every rule on their stream runs.

    Requires: ``out`` is writable. Effects: writes to ``out``. Raises: OSError
    if a policy file cannot be read.
    """
    _header(out, "(d) Automatic trigger demo")
    policies = load_role_policies()
    evaluator = Evaluator(FixedWindowFunctions(DEMO_WINDOWS))
    print("Window functions (stub values):", file=out)
    for call, value in DEMO_WINDOWS.items():
        print(f"  {call} = {value:g}", file=out)
    for stream, record in DEMO_RECORDS:
        print(f"\nRecord arrives on '{stream.value}': {dict(record)}", file=out)
        for role, policy in policies:
            for outcome in evaluator.evaluate(policy, stream, record):
                tag = f"  {'[' + role + ']':<9} {outcome.rule.name:<22}"
                if outcome.error is not None:
                    print(f"{tag} EvaluationError: {outcome.error}", file=out)
                elif outcome.fired:
                    print(f"{tag} FIRED -> {'; '.join(str(a) for a in outcome.actions)}", file=out)
                else:
                    print(f"{tag} not fired", file=out)
    print(
        "\nRules are level-triggered here; firing once and re-arming is the"
        " agent runtime's job in the semester project.",
        file=out,
    )


def main(out: TextIO = sys.stdout) -> None:
    """Runs all four demo sections.

    Requires: ``out`` is writable; the policies directory is present.
    Effects: writes the demo report to ``out``.
    Raises: OSError if a policy file cannot be read.
    """
    section_asts(out)
    section_recovery(out)
    section_semantics(out)
    section_trigger(out)


if __name__ == "__main__":
    main()
