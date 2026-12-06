"""Error values for LedgerPolicy, and the listener that collects syntax errors.

Errors in policy text are *values*, not exceptions: the parser and the
validator return them in a tuple so one run reports every problem, and the
valid rules still load. Exceptions are kept for evaluation-time failures
(``EvaluationError``), which concern one rule and one record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from antlr4.error.ErrorListener import ErrorListener


@dataclass(frozen=True, slots=True)
class SyntaxIssue:
    """One syntax error reported by the lexer or the parser.

    Requires: ``line >= 1`` (1-based) and ``column >= 0`` (0-based, as ANTLR
        reports it); ``message`` is ANTLR's description of the error.
    Effects: none; immutable value. ``str()`` gives ``line L:C message``.
    Raises: nothing.
    """

    line: int
    column: int
    message: str

    def __str__(self) -> str:
        return f"line {self.line}:{self.column} {self.message}"


class CollectingErrorListener(ErrorListener):
    """An ANTLR error listener that records errors instead of printing them.

    Attach one instance to both the lexer and the parser after calling
    ``removeErrorListeners()`` on each, so ANTLR's default console listener
    does not also print.

    Requires: nothing.
    Effects: each ``syntaxError`` call appends one SyntaxIssue, in call order.
    Raises: never; recovery is left to ANTLR's default error strategy.
    """

    def __init__(self) -> None:
        super().__init__()
        self._issues: list[SyntaxIssue] = []

    def syntaxError(  # noqa: N802 - name fixed by ANTLR's ErrorListener
        self,
        recognizer: Any,
        offendingSymbol: Any,  # noqa: N803
        line: int,
        column: int,
        msg: str,
        e: Any,
    ) -> None:
        """Records one syntax error.

        Requires: ``line`` and ``column`` locate the error, as ANTLR passes them.
        Effects: appends ``SyntaxIssue(line, column, msg)`` to ``issues``.
        Raises: nothing.
        """
        self._issues.append(SyntaxIssue(line, column, msg))

    @property
    def issues(self) -> tuple[SyntaxIssue, ...]:
        """Returns the errors recorded so far, in the order they were reported.

        Requires: nothing.
        Raises: nothing.
        """
        return tuple(self._issues)


@dataclass(frozen=True, slots=True)
class SemanticIssue:
    """One semantic error: a rule that parses but has no valid meaning.

    Requires: ``line``/``column`` locate the offending construct as in
        SyntaxIssue (``0:0`` when the node was built without a position);
        ``rule`` is the rule's name; ``message`` explains the problem.
    Effects: none; immutable value. ``str()`` gives ``line L:C rule R: message``.
    Raises: nothing.
    """

    line: int
    column: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"line {self.line}:{self.column} rule {self.rule}: {self.message}"
