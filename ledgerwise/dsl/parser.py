"""Parsing LedgerPolicy text: ANTLR parse tree, syntax errors and the AST.

``parse_policy`` never raises on bad input. It reports every syntax error as a
``SyntaxIssue`` and still returns the rules that parsed cleanly, using ANTLR's
default error strategy (single-token insertion/deletion, then resynchronising
at the next ``RULE``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from antlr4 import CommonTokenStream, InputStream
from antlr4.ParserRuleContext import ParserRuleContext
from antlr4.tree.Tree import ErrorNode, ParseTree

from ledgerwise.dsl.ast import Policy
from ledgerwise.dsl.builder import AstBuilder
from ledgerwise.dsl.errors import CollectingErrorListener, SyntaxIssue
from ledgerwise.dsl.generated.LedgerPolicyLexer import LedgerPolicyLexer
from ledgerwise.dsl.generated.LedgerPolicyParser import LedgerPolicyParser


@dataclass(frozen=True, slots=True)
class ParseResult:
    """The outcome of parsing one policy text.

    Requires: nothing beyond the field types.
    Effects: none; immutable value. Invariant: ``policy.rule_names ==
        valid_rule_names``; ``errors`` is empty exactly when the whole text
        was syntactically valid.
    Raises: nothing.
    """

    policy: Policy
    errors: tuple[SyntaxIssue, ...]
    valid_rule_names: tuple[str, ...]


def parse_tree(text: str) -> tuple[LedgerPolicyParser.PolicyContext, tuple[SyntaxIssue, ...]]:
    """Runs the ANTLR lexer and parser on policy text.

    Requires: ``text`` is a str (any content).
    Returns: the root ``PolicyContext`` of the (possibly partial) parse tree
        and every lexer and parser error, in the order reported. One
        CollectingErrorListener is attached to both lexer and parser, after
        their default console listeners are removed.
    Raises: nothing for any input text.
    """
    listener = CollectingErrorListener()
    lexer = LedgerPolicyLexer(InputStream(text))
    lexer.removeErrorListeners()
    lexer.addErrorListener(listener)
    parser = LedgerPolicyParser(CommonTokenStream(lexer))
    parser.removeErrorListeners()
    parser.addErrorListener(listener)
    tree = parser.policy()
    return tree, listener.issues


def is_error_free(tree: ParseTree) -> bool:
    """Decides whether a parse subtree was recognised without any error.

    Requires: ``tree`` is a node of an ANTLR parse tree.
    Returns: True iff no node in the subtree is an ErrorNode (a token that was
        skipped or conjured during recovery) and no context in it carries a
        recognition exception (a construct the parser abandoned).
    Raises: nothing.
    """
    if isinstance(tree, ErrorNode):
        return False
    if isinstance(tree, ParserRuleContext):
        if tree.exception is not None:
            return False
        return all(is_error_free(child) for child in tree.children or ())
    return True


def parse_policy(text: str) -> ParseResult:
    """Parses policy text into an AST, keeping every rule that parsed cleanly.

    Requires: ``text`` is a str (any content).
    Returns: a ParseResult whose ``errors`` lists every syntax error and whose
        ``policy`` holds, in source order, an AST Rule for each ``policyRule``
        subtree that ``is_error_free``. A rule is never partly loaded.
    Raises: nothing for any input text.
    """
    tree, errors = parse_tree(text)
    builder = AstBuilder()
    rules = tuple(builder.visit(ctx) for ctx in tree.policyRule() if is_error_free(ctx))
    policy = Policy(rules)
    return ParseResult(policy, errors, policy.rule_names)


def parse_file(path: str | Path) -> ParseResult:
    """Reads and parses a .policy file.

    Requires: ``path`` names a readable UTF-8 text file.
    Returns: ``parse_policy`` of the file's content.
    Raises: OSError if the file cannot be read; UnicodeDecodeError if it is
        not UTF-8.
    """
    return parse_policy(Path(path).read_text(encoding="utf-8"))
