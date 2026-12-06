"""Builds the immutable AST from an ANTLR parse tree.

Each labelled alternative of the grammar has one visit method here, and each
returns one AST node: ``visitAndCond`` returns ``And``, ``visitMulExpr``
returns ``BinOp`` and so on. Parenthesised forms return their inner node,
because the tree's shape already records the grouping.
"""

from __future__ import annotations

from ledgerwise.dsl.ast import (
    Action,
    Alert,
    And,
    ArithOp,
    BinOp,
    CompOp,
    Comparison,
    Condition,
    Expr,
    Finding,
    FuncCall,
    FuncName,
    MetricRef,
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
from ledgerwise.dsl.generated.LedgerPolicyParser import LedgerPolicyParser as P
from ledgerwise.dsl.generated.LedgerPolicyVisitor import LedgerPolicyVisitor


def _pos(token) -> SourcePos:
    return SourcePos(token.line, token.column)


def _number(text: str) -> float:
    value = float(text)
    return int(value) if value.is_integer() and "." not in text else value


class AstBuilder(LedgerPolicyVisitor):
    """Visitor that turns an error-free ANTLR parse tree into AST nodes.

    Requires: every subtree passed to ``visit`` is free of syntax errors (no
        error nodes, no recognition exceptions); ``parser.parse_policy``
        guarantees this by visiting only valid rules.
    Effects: none; builds new immutable nodes and keeps no state.
    Raises: ValueError / TypeError only if the requirement is broken and the
        tree holds a partial construct an AST invariant rejects.
    """

    # ------------------------------------------------------------ structure

    def visitPolicy(self, ctx: P.PolicyContext) -> Policy:
        """Returns a Policy of all rules under ``ctx``, in source order."""
        return Policy(tuple(self.visit(r) for r in ctx.policyRule()))

    def visitPolicyRule(self, ctx: P.PolicyRuleContext) -> Rule:
        """Returns the Rule for ``RULE name ON stream WHEN ... THEN ... END``."""
        return Rule(
            name=ctx.name.text,
            stream=Stream(ctx.stream().getText()),
            condition=self.visit(ctx.condition()),
            actions=tuple(self.visit(a) for a in ctx.action()),
            pos=_pos(ctx.start),
        )

    # ------------------------------------------------------------ conditions

    def visitNotCond(self, ctx: P.NotCondContext) -> Condition:
        """Returns Not(operand)."""
        return Not(self.visit(ctx.condition()))

    def visitAndCond(self, ctx: P.AndCondContext) -> Condition:
        """Returns And(left, right)."""
        return And(self.visit(ctx.condition(0)), self.visit(ctx.condition(1)))

    def visitOrCond(self, ctx: P.OrCondContext) -> Condition:
        """Returns Or(left, right)."""
        return Or(self.visit(ctx.condition(0)), self.visit(ctx.condition(1)))

    def visitParenCond(self, ctx: P.ParenCondContext) -> Condition:
        """Returns the inner condition; the parentheses are now tree shape."""
        return self.visit(ctx.condition())

    def visitCompareCond(self, ctx: P.CompareCondContext) -> Condition:
        """Returns Comparison(op, left, right)."""
        return Comparison(CompOp(ctx.COMP().getText()), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    # ------------------------------------------------------------ expressions

    def visitNegExpr(self, ctx: P.NegExprContext) -> Expr:
        """Returns the negation of the operand, folding ``-<number>`` to a Number."""
        return negate(self.visit(ctx.expr()))

    def visitMulExpr(self, ctx: P.MulExprContext) -> Expr:
        """Returns BinOp for ``*``, ``/`` or ``%``."""
        return BinOp(ArithOp(ctx.op.text), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    def visitAddExpr(self, ctx: P.AddExprContext) -> Expr:
        """Returns BinOp for ``+`` or ``-``."""
        return BinOp(ArithOp(ctx.op.text), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    def visitFuncExpr(self, ctx: P.FuncExprContext) -> Expr:
        """Returns the FuncCall of the nested ``func``."""
        return self.visit(ctx.func())

    def visitNumberExpr(self, ctx: P.NumberExprContext) -> Expr:
        """Returns Number; integral literals without a point stay ints."""
        return Number(_number(ctx.NUMBER().getText()))

    def visitMetricExpr(self, ctx: P.MetricExprContext) -> Expr:
        """Returns MetricRef with its source position."""
        return MetricRef(ctx.ID().getText(), _pos(ctx.start))

    def visitParenExpr(self, ctx: P.ParenExprContext) -> Expr:
        """Returns the inner expression; the parentheses are now tree shape."""
        return self.visit(ctx.expr())

    def visitFunc(self, ctx: P.FuncContext) -> FuncCall:
        """Returns FuncCall(name, args, window or None) with its source position."""
        window_token = ctx.WINDOW()
        window = None
        if window_token is not None:
            text = window_token.getText()
            window = Window(int(text[:-1]), text[-1])
        return FuncCall(
            FuncName(ctx.FUNC().getText()),
            tuple(t.getText() for t in ctx.ID()),
            window,
            _pos(ctx.start),
        )

    # ------------------------------------------------------------ actions

    def visitAlertAction(self, ctx: P.AlertActionContext) -> Action:
        """Returns Alert(severity, message without quotes)."""
        return Alert(Severity(ctx.SEVERITY().getText()), ctx.STRING().getText()[1:-1])

    def visitFindingAction(self, ctx: P.FindingActionContext) -> Action:
        """Returns Finding(severity, message without quotes)."""
        return Finding(Severity(ctx.SEVERITY().getText()), ctx.STRING().getText()[1:-1])

    def visitTargetAction(self, ctx: P.TargetActionContext) -> Action:
        """Returns TargetedAction(verb, target)."""
        return TargetedAction(Verb(ctx.verb.text), ctx.ID().getText())

    def visitReorderAction(self, ctx: P.ReorderActionContext) -> Action:
        """Returns Reorder(quantity)."""
        return Reorder(_number(ctx.NUMBER().getText()))

    def visitSimpleAction(self, ctx: P.SimpleActionContext) -> Action:
        """Returns SimpleAction(verb)."""
        return SimpleAction(Verb(ctx.verb.text))
