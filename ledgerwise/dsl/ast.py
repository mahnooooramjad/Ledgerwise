"""Immutable abstract syntax tree (AST) for LedgerPolicy.

The AST is the representation layer of the language: the parser turns text
into these values, the validator checks them, the evaluator interprets them.

Representation invariants hold for every node and are checked in
``__post_init__``:

- every node is a frozen, slotted dataclass, so it cannot be changed after
  construction; every sequence field is a ``tuple``;
- every name (rule, metric, target, function argument) is a LedgerPolicy
  identifier, ``[a-z_][a-z_0-9]*``, and is not a reserved word;
- ``Neg`` never wraps a ``Number``: ``negate`` folds ``-(5)`` into ``Number(-5)``;
- a node's ``str()`` is valid LedgerPolicy text that parses back to an equal
  node (the round-trip property).

The AST checks only what the grammar already guarantees. Meaning-level rules
(for example "avg needs a window") belong to ``validator.py``, so a file such
as ``invalid_semantics.policy`` can still be represented and then reported.

Wrong field types raise ``TypeError``; well-typed but invalid values raise
``ValueError``. Source positions (``pos``) are kept for error messages and
take no part in equality or hashing.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

# ---------------------------------------------------------------- enums


class Stream(Enum):
    """A business record stream a rule can watch (grammar rule ``stream``).

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    SALES = "sales"
    INVENTORY = "inventory"
    PAYMENTS = "payments"
    APPROVALS = "approvals"
    RETURNS = "returns"
    CUSTOMERS = "customers"


class Severity(Enum):
    """Severity of an ALERT or FINDING, lowest first (token ``SEVERITY``).

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Verb(Enum):
    """Every action keyword of the language.

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    ALERT = "ALERT"
    FINDING = "FINDING"
    FLAG = "FLAG"
    ESCALATE = "ESCALATE"
    RECOMMEND = "RECOMMEND"
    DRILLDOWN = "DRILLDOWN"
    REPORT = "REPORT"
    HOLD = "HOLD"
    SUSPEND = "SUSPEND"
    REORDER = "REORDER"
    QUARANTINE = "QUARANTINE"
    EXPLAIN = "EXPLAIN"


#: Verbs that take a target identifier, e.g. ``ESCALATE cfo``.
TARGETED_VERBS: frozenset[Verb] = frozenset(
    {Verb.FLAG, Verb.ESCALATE, Verb.RECOMMEND, Verb.DRILLDOWN, Verb.REPORT, Verb.HOLD, Verb.SUSPEND}
)
#: Verbs that stand alone, e.g. ``QUARANTINE``.
SIMPLE_VERBS: frozenset[Verb] = frozenset({Verb.QUARANTINE, Verb.EXPLAIN})


class CompOp(Enum):
    """Comparison operator (token ``COMP``).

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    EQ = "=="
    NE = "!="


class ArithOp(Enum):
    """Binary arithmetic operator.

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    ADD = "+"
    SUB = "-"
    MUL = "*"
    DIV = "/"
    MOD = "%"

    @property
    def precedence(self) -> int:
        """Returns 2 for ``* / %`` and 1 for ``+ -``; higher binds tighter.

        Requires: nothing.
        Raises: nothing.
        """
        return 2 if self in (ArithOp.MUL, ArithOp.DIV, ArithOp.MOD) else 1


class FuncName(Enum):
    """Window function name (token ``FUNC``).

    Requires: nothing; members are fixed by the grammar.
    Effects: none; members are immutable singletons, compared with ``is``.
    Raises: ValueError when looked up by a spelling the grammar lacks.
    """

    AVG = "avg"
    SUM = "sum"
    COUNT = "count"
    STDDEV = "stddev"
    PCT_CHANGE = "pct_change"
    COUNT_SAME = "count_same"


#: Lower-case words the lexer never returns as ID.
RESERVED_WORDS: frozenset[str] = frozenset(s.value for s in Stream) | frozenset(
    f.value for f in FuncName
)

_IDENTIFIER = re.compile(r"[a-z_][a-z_0-9]*")


# ---------------------------------------------------------------- checks


def _require_type(value: object, expected: type | tuple[type, ...], what: str) -> None:
    if not isinstance(value, expected):
        raise TypeError(f"{what} must be {expected}, got {type(value).__name__}")


def _require_identifier(name: object, what: str) -> None:
    _require_type(name, str, what)
    assert isinstance(name, str)
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"{what} {name!r} is not a LedgerPolicy identifier")
    if name in RESERVED_WORDS:
        raise ValueError(f"{what} {name!r} is a reserved word")


def _require_tuple_of(value: object, item_type: type | tuple[type, ...], what: str) -> None:
    if not isinstance(value, tuple):
        raise TypeError(f"{what} must be a tuple, got {type(value).__name__}")
    for item in value:
        _require_type(item, item_type, f"each of {what}")


def format_number(value: float) -> str:
    """Formats a number as a LedgerPolicy literal.

    Requires: ``value`` is finite.
    Returns: the shortest decimal text for ``value`` without exponent; integral
        values have no fractional part (``15.0`` -> ``"15"``); negative values
        start with ``-``, which re-parses as unary minus and folds back.
    Raises: nothing.
    """
    if float(value).is_integer():
        return str(int(value))
    text = repr(float(value))
    if "e" in text or "E" in text:
        text = format(Decimal(text), "f")
    return text


# ---------------------------------------------------------------- positions


@dataclass(frozen=True, slots=True)
class SourcePos:
    """A position in policy source text.

    Requires: ``line >= 1`` (1-based) and ``column >= 0`` (0-based, as ANTLR
        reports it).
    Effects: none; immutable value.
    Raises: ValueError if either bound is violated.
    """

    line: int
    column: int

    def __post_init__(self) -> None:
        if self.line < 1 or self.column < 0:
            raise ValueError(f"bad source position {self.line}:{self.column}")

    def __str__(self) -> str:
        return f"{self.line}:{self.column}"


@dataclass(frozen=True, slots=True)
class Window:
    """A time window of a window function, e.g. ``30d`` or ``1h``.

    Requires: ``amount`` is a positive int; ``unit`` is ``"h"`` or ``"d"``.
    Effects: none; immutable value.
    Raises: TypeError for a non-int amount; ValueError otherwise.
    """

    amount: int
    unit: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, int) or isinstance(self.amount, bool):
            raise TypeError("window amount must be an int")
        if self.amount <= 0:
            raise ValueError("window amount must be positive")
        if self.unit not in ("h", "d"):
            raise ValueError(f"window unit must be 'h' or 'd', got {self.unit!r}")

    @property
    def hours(self) -> int:
        """Returns the window length in hours.

        Requires: nothing.
        Raises: nothing.
        """
        return self.amount * (24 if self.unit == "d" else 1)

    def __str__(self) -> str:
        return f"{self.amount}{self.unit}"


# ---------------------------------------------------------------- expressions

_ATOM = 4
_UNARY = 3


@dataclass(frozen=True, slots=True)
class Number:
    """A numeric literal.

    Requires: ``value`` is a finite int or float (not bool).
    Effects: none; immutable value. ``str()`` gives the literal text.
    Raises: TypeError for a non-number; ValueError for NaN or infinity.
    """

    value: float

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise TypeError("Number value must be an int or float")
        if not math.isfinite(self.value):
            raise ValueError("Number value must be finite")

    @property
    def precedence(self) -> int:
        """Returns the printing precedence: unary level if negative, else atom.

        Requires: nothing.
        Raises: nothing.
        """
        return _UNARY if self.value < 0 else _ATOM

    def __str__(self) -> str:
        return format_number(self.value)


@dataclass(frozen=True, slots=True)
class MetricRef:
    """A reference to a metric (field) of the arriving record, e.g. ``amount``.

    Requires: ``name`` is a non-reserved identifier.
    Effects: none; immutable value.
    Raises: TypeError / ValueError if ``name`` is not a valid identifier.
    """

    name: str
    pos: SourcePos | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        _require_identifier(self.name, "metric name")

    precedence = _ATOM

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True, slots=True)
class FuncCall:
    """A window function call, e.g. ``avg(revenue, 30d)``.

    Requires: ``name`` is a FuncName; ``args`` is a non-empty tuple of
        identifiers; ``window`` is a Window or None. Arity and the need for a
        window are semantic checks done by the validator, not here.
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    name: FuncName
    args: tuple[str, ...]
    window: Window | None
    pos: SourcePos | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        _require_type(self.name, FuncName, "function name")
        _require_tuple_of(self.args, str, "function arguments")
        if not self.args:
            raise ValueError("a function call needs at least one argument")
        for arg in self.args:
            _require_identifier(arg, "function argument")
        if self.window is not None:
            _require_type(self.window, Window, "window")

    precedence = _ATOM

    def __str__(self) -> str:
        parts = list(self.args) + ([str(self.window)] if self.window else [])
        return f"{self.name.value}({', '.join(parts)})"


@dataclass(frozen=True, slots=True)
class BinOp:
    """A binary arithmetic expression ``left op right``.

    Requires: ``op`` is an ArithOp; ``left`` and ``right`` are Expr nodes.
    Effects: none; immutable value. ``str()`` adds only the parentheses that
        precedence and left-associativity need.
    Raises: TypeError when a requirement is violated.
    """

    op: ArithOp
    left: Expr
    right: Expr

    def __post_init__(self) -> None:
        _require_type(self.op, ArithOp, "operator")
        _require_type(self.left, EXPR_TYPES, "left operand")
        _require_type(self.right, EXPR_TYPES, "right operand")

    @property
    def precedence(self) -> int:
        """Returns the operator's precedence (2 for * / %, 1 for + -).

        Requires: nothing.
        Raises: nothing.
        """
        return self.op.precedence

    def __str__(self) -> str:
        left = _wrap(self.left, self.left.precedence < self.precedence)
        right = _wrap(self.right, self.right.precedence <= self.precedence)
        return f"{left} {self.op.value} {right}"


@dataclass(frozen=True, slots=True)
class Neg:
    """Unary minus applied to a non-literal expression, e.g. ``-avg(x, 7d)``.

    Requires: ``operand`` is an Expr other than Number (use ``negate``, which
        folds literals).
    Effects: none; immutable value.
    Raises: TypeError for a non-Expr; ValueError for a Number operand.
    """

    operand: Expr

    def __post_init__(self) -> None:
        _require_type(self.operand, EXPR_TYPES, "operand")
        if isinstance(self.operand, Number):
            raise ValueError("Neg(Number) must be folded into a negative Number")

    precedence = _UNARY

    def __str__(self) -> str:
        return "-" + _wrap(self.operand, self.operand.precedence < _UNARY)


def negate(expr: Expr) -> Expr:
    """Builds the negation of an expression, folding literals.

    Requires: ``expr`` is an Expr.
    Returns: ``Number(-x)`` if ``expr`` is ``Number(x)``, else ``Neg(expr)``.
    Raises: TypeError if ``expr`` is not an Expr.
    """
    match expr:
        case Number(value=value):
            return Number(-value)
        case _:
            return Neg(expr)


def _wrap(node: object, needed: bool) -> str:
    return f"({node})" if needed else str(node)


# ---------------------------------------------------------------- conditions


@dataclass(frozen=True, slots=True)
class Comparison:
    """A comparison ``left op right`` between two expressions.

    Requires: ``op`` is a CompOp; ``left`` and ``right`` are Expr nodes.
    Effects: none; immutable value.
    Raises: TypeError when a requirement is violated.
    """

    op: CompOp
    left: Expr
    right: Expr

    def __post_init__(self) -> None:
        _require_type(self.op, CompOp, "comparison operator")
        _require_type(self.left, EXPR_TYPES, "left side")
        _require_type(self.right, EXPR_TYPES, "right side")

    precedence = 4

    def __str__(self) -> str:
        return f"{self.left} {self.op.value} {self.right}"


@dataclass(frozen=True, slots=True)
class Not:
    """Logical negation of a condition.

    Requires: ``operand`` is a Condition.
    Effects: none; immutable value. ``str()`` always parenthesises the operand.
    Raises: TypeError when a requirement is violated.
    """

    operand: Condition

    def __post_init__(self) -> None:
        _require_type(self.operand, CONDITION_TYPES, "NOT operand")

    precedence = 3

    def __str__(self) -> str:
        return f"NOT ({self.operand})"


@dataclass(frozen=True, slots=True)
class And:
    """Logical conjunction; binds tighter than OR, left-associative.

    Requires: ``left`` and ``right`` are Condition nodes.
    Effects: none; immutable value.
    Raises: TypeError when a requirement is violated.
    """

    left: Condition
    right: Condition

    def __post_init__(self) -> None:
        _require_type(self.left, CONDITION_TYPES, "AND left side")
        _require_type(self.right, CONDITION_TYPES, "AND right side")

    precedence = 2

    def __str__(self) -> str:
        left = _wrap(self.left, self.left.precedence < self.precedence)
        right = _wrap(self.right, self.right.precedence <= self.precedence)
        return f"{left} AND {right}"


@dataclass(frozen=True, slots=True)
class Or:
    """Logical disjunction; the loosest binding operator, left-associative.

    Requires: ``left`` and ``right`` are Condition nodes.
    Effects: none; immutable value.
    Raises: TypeError when a requirement is violated.
    """

    left: Condition
    right: Condition

    def __post_init__(self) -> None:
        _require_type(self.left, CONDITION_TYPES, "OR left side")
        _require_type(self.right, CONDITION_TYPES, "OR right side")

    precedence = 1

    def __str__(self) -> str:
        right = _wrap(self.right, self.right.precedence <= self.precedence)
        return f"{self.left} OR {right}"


# ---------------------------------------------------------------- actions


def _require_message(message: object) -> None:
    _require_type(message, str, "message")
    assert isinstance(message, str)
    if any(ch in message for ch in '"\r\n'):
        raise ValueError("message cannot contain a double quote or a line break")


@dataclass(frozen=True, slots=True)
class Alert:
    """``ALERT severity "message"``: notify management (analyst role).

    Requires: ``severity`` is a Severity; ``message`` is a str without ``"``,
        CR or LF (the text between the quotes, quotes excluded).
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    severity: Severity
    message: str

    def __post_init__(self) -> None:
        _require_type(self.severity, Severity, "severity")
        _require_message(self.message)

    @property
    def verb(self) -> Verb:
        """Returns Verb.ALERT.

        Requires: nothing.
        Raises: nothing.
        """
        return Verb.ALERT

    def __str__(self) -> str:
        return f'ALERT {self.severity.value} "{self.message}"'


@dataclass(frozen=True, slots=True)
class Finding:
    """``FINDING severity "message"``: record an audit finding (audit role).

    Requires: as for Alert.
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    severity: Severity
    message: str

    def __post_init__(self) -> None:
        _require_type(self.severity, Severity, "severity")
        _require_message(self.message)

    @property
    def verb(self) -> Verb:
        """Returns Verb.FINDING.

        Requires: nothing.
        Raises: nothing.
        """
        return Verb.FINDING

    def __str__(self) -> str:
        return f'FINDING {self.severity.value} "{self.message}"'


@dataclass(frozen=True, slots=True)
class TargetedAction:
    """A verb with a target, e.g. ``ESCALATE cfo`` or ``HOLD transaction``.

    Requires: ``verb`` is in TARGETED_VERBS; ``target`` is an identifier.
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    verb: Verb
    target: str

    def __post_init__(self) -> None:
        _require_type(self.verb, Verb, "verb")
        if self.verb not in TARGETED_VERBS:
            raise ValueError(f"{self.verb.value} does not take a target")
        _require_identifier(self.target, "action target")

    def __str__(self) -> str:
        return f"{self.verb.value} {self.target}"


@dataclass(frozen=True, slots=True)
class Reorder:
    """``REORDER quantity``: ask procurement to reorder stock.

    Requires: ``quantity`` is a finite, non-negative number (the grammar's
        NUMBER has no sign). "Positive whole number" is a semantic check.
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    quantity: float

    def __post_init__(self) -> None:
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, float)):
            raise TypeError("quantity must be a number")
        if not math.isfinite(self.quantity) or self.quantity < 0:
            raise ValueError("quantity must be finite and non-negative")

    @property
    def verb(self) -> Verb:
        """Returns Verb.REORDER.

        Requires: nothing.
        Raises: nothing.
        """
        return Verb.REORDER

    def __str__(self) -> str:
        return f"REORDER {format_number(self.quantity)}"


@dataclass(frozen=True, slots=True)
class SimpleAction:
    """A verb without arguments: ``QUARANTINE`` or ``EXPLAIN``.

    Requires: ``verb`` is in SIMPLE_VERBS.
    Effects: none; immutable value.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    verb: Verb

    def __post_init__(self) -> None:
        _require_type(self.verb, Verb, "verb")
        if self.verb not in SIMPLE_VERBS:
            raise ValueError(f"{self.verb.value} is not a stand-alone action")

    def __str__(self) -> str:
        return self.verb.value


# ---------------------------------------------------------------- type unions

type Expr = Number | MetricRef | BinOp | Neg | FuncCall
type Condition = And | Or | Not | Comparison
type Action = Alert | Finding | TargetedAction | Reorder | SimpleAction

#: Runtime tuples for isinstance checks (``type`` aliases cannot be used there).
EXPR_TYPES: tuple[type, ...] = (Number, MetricRef, BinOp, Neg, FuncCall)
CONDITION_TYPES: tuple[type, ...] = (And, Or, Not, Comparison)
ACTION_TYPES: tuple[type, ...] = (Alert, Finding, TargetedAction, Reorder, SimpleAction)


# ---------------------------------------------------------------- rules


@dataclass(frozen=True, slots=True)
class Rule:
    """``RULE name ON stream WHEN condition THEN actions END``.

    Requires: ``name`` is a non-reserved identifier; ``stream`` is a Stream;
        ``condition`` is a Condition; ``actions`` is a non-empty tuple of Action.
    Effects: none; immutable value. ``str()`` prints the rule over four lines.
    Raises: TypeError / ValueError when a requirement is violated.
    """

    name: str
    stream: Stream
    condition: Condition
    actions: tuple[Action, ...]
    pos: SourcePos | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        _require_identifier(self.name, "rule name")
        _require_type(self.stream, Stream, "stream")
        _require_type(self.condition, CONDITION_TYPES, "condition")
        _require_tuple_of(self.actions, ACTION_TYPES, "actions")
        if not self.actions:
            raise ValueError("a rule needs at least one action")

    def __str__(self) -> str:
        actions = "; ".join(str(a) for a in self.actions)
        return (
            f"RULE {self.name} ON {self.stream.value}\n"
            f"  WHEN {self.condition}\n"
            f"  THEN {actions}\n"
            "END"
        )


@dataclass(frozen=True, slots=True)
class Policy:
    """An ordered collection of rules, e.g. the content of one .policy file.

    Requires: ``rules`` is a tuple of Rule (may be empty). Duplicate names are
        a semantic error reported by the validator, not an AST invariant.
    Effects: none; immutable value.
    Raises: TypeError when a requirement is violated.
    """

    rules: tuple[Rule, ...]

    def __post_init__(self) -> None:
        _require_tuple_of(self.rules, Rule, "rules")

    @property
    def rule_names(self) -> tuple[str, ...]:
        """Returns the rule names in source order.

        Requires: nothing.
        Raises: nothing.
        """
        return tuple(r.name for r in self.rules)

    def rules_on(self, stream: Stream) -> tuple[Rule, ...]:
        """Selects the rules that watch one stream.

        Requires: ``stream`` is a Stream.
        Returns: the rules whose stream is ``stream``, in source order.
        Raises: nothing.
        """
        return tuple(r for r in self.rules if r.stream is stream)

    def __str__(self) -> str:
        return "\n\n".join(str(r) for r in self.rules) + "\n"


type Node = Policy | Rule | Condition | Expr | Action


def iter_nodes(node: Node) -> Iterator[Node]:
    """Walks an AST in pre-order.

    Requires: ``node`` is an AST node.
    Returns: an iterator over ``node`` and all nodes below it, parents before
        children, left before right.
    Raises: nothing.
    """
    yield node
    match node:
        case Policy(rules=rules):
            for rule in rules:
                yield from iter_nodes(rule)
        case Rule(condition=condition, actions=actions):
            yield from iter_nodes(condition)
            for action in actions:
                yield from iter_nodes(action)
        case And(left=left, right=right) | Or(left=left, right=right):
            yield from iter_nodes(left)
            yield from iter_nodes(right)
        case Comparison(left=left, right=right) | BinOp(left=left, right=right):
            yield from iter_nodes(left)
            yield from iter_nodes(right)
        case Not(operand=operand) | Neg(operand=operand):
            yield from iter_nodes(operand)
        case _:
            pass
