"""Renders a LedgerPolicy AST as an ASCII tree, for the demo and debugging."""

from __future__ import annotations

from ledgerwise.dsl.ast import (
    Alert,
    And,
    BinOp,
    Comparison,
    Finding,
    FuncCall,
    MetricRef,
    Neg,
    Node,
    Not,
    Number,
    Or,
    Policy,
    Reorder,
    Rule,
    SimpleAction,
    TargetedAction,
    format_number,
)

#: A labelled grouping row ("WHEN", "THEN") that is not itself an AST node.
type _Item = Node | tuple[str, tuple[Node, ...]]


def _label_and_children(item: _Item) -> tuple[str, tuple[_Item, ...]]:
    match item:
        case (str() as label, tuple() as children):
            return label, children
        case Policy(rules=rules):
            return "Policy", rules
        case Rule(name=name, stream=stream, condition=condition, actions=actions):
            return f"Rule {name} ON {stream.value}", (("WHEN", (condition,)), ("THEN", actions))
        case Comparison(op=op, left=left, right=right):
            return f"Comparison {op.value}", (left, right)
        case And(left=left, right=right):
            return "And", (left, right)
        case Or(left=left, right=right):
            return "Or", (left, right)
        case Not(operand=operand):
            return "Not", (operand,)
        case BinOp(op=op, left=left, right=right):
            return f"BinOp {op.value}", (left, right)
        case Neg(operand=operand):
            return "Neg", (operand,)
        case Number(value=value):
            return f"Number {format_number(value)}", ()
        case MetricRef(name=name):
            return f"MetricRef {name}", ()
        case FuncCall(name=name, args=args, window=window):
            return f"FuncCall {name.value}({', '.join(args)}) window {window or 'none'}", ()
        case Alert(severity=severity, message=message):
            return f'Alert {severity.value} "{message}"', ()
        case Finding(severity=severity, message=message):
            return f'Finding {severity.value} "{message}"', ()
        case TargetedAction(verb=verb, target=target):
            return f"TargetedAction {verb.value} {target}", ()
        case Reorder(quantity=quantity):
            return f"Reorder {format_number(quantity)}", ()
        case SimpleAction(verb=verb):
            return f"SimpleAction {verb.value}", ()
    raise TypeError(f"not an AST node: {item!r}")


def _render(item: _Item, prefix: str, lines: list[str]) -> None:
    _, children = _label_and_children(item)
    for index, child in enumerate(children):
        last = index == len(children) - 1
        label, _ = _label_and_children(child)
        lines.append(f"{prefix}{'`-- ' if last else '+-- '}{label}")
        _render(child, prefix + ("    " if last else "|   "), lines)


def render_tree(node: Node) -> str:
    """Draws an AST node and its descendants as an ASCII tree.

    Requires: ``node`` is an AST node (Policy, Rule, Condition, Expr or Action).
    Returns: one line per node, without a trailing newline; the first line is
        ``node``'s label, children are drawn with ``+--`` (more siblings
        follow) or ``` `-- ``` (last sibling). A Rule shows its condition under
        a ``WHEN`` row and its actions under a ``THEN`` row. Pure ASCII, so
        it prints on any console encoding.
    Raises: TypeError if ``node`` is not an AST node.
    """
    label, _ = _label_and_children(node)
    lines = [label]
    _render(node, "", lines)
    return "\n".join(lines)
