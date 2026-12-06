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
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns a Policy of all rules under ``ctx``, in source order.
        Raises: nothing when the requirement holds.
        """
        return Policy(tuple(self.visit(r) for r in ctx.policyRule()))

    def visitPolicyRule(self, ctx: P.PolicyRuleContext) -> Rule:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns the Rule for ``RULE name ON stream WHEN ... THEN ... END``.
        Raises: nothing when the requirement holds.
        """
        return Rule(
            name=ctx.name.text,
            stream=Stream(ctx.stream().getText()),
            condition=self.visit(ctx.condition()),
            actions=tuple(self.visit(a) for a in ctx.action()),
            pos=_pos(ctx.start),
        )

    # ------------------------------------------------------------ conditions

    def visitNotCond(self, ctx: P.NotCondContext) -> Condition:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Not(operand).
        Raises: nothing when the requirement holds.
        """
        return Not(self.visit(ctx.condition()))

    def visitAndCond(self, ctx: P.AndCondContext) -> Condition:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns And(left, right).
        Raises: nothing when the requirement holds.
        """
        return And(self.visit(ctx.condition(0)), self.visit(ctx.condition(1)))

    def visitOrCond(self, ctx: P.OrCondContext) -> Condition:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Or(left, right).
        Raises: nothing when the requirement holds.
        """
        return Or(self.visit(ctx.condition(0)), self.visit(ctx.condition(1)))

    def visitParenCond(self, ctx: P.ParenCondContext) -> Condition:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns the inner condition; the parentheses are now tree shape.
        Raises: nothing when the requirement holds.
        """
        return self.visit(ctx.condition())

    def visitCompareCond(self, ctx: P.CompareCondContext) -> Condition:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Comparison(op, left, right).
        Raises: nothing when the requirement holds.
        """
        return Comparison(CompOp(ctx.COMP().getText()), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    # ------------------------------------------------------------ expressions

    def visitNegExpr(self, ctx: P.NegExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns the negation of the operand, folding ``-<number>`` to a Number.
        Raises: nothing when the requirement holds.
        """
        return negate(self.visit(ctx.expr()))

    def visitMulExpr(self, ctx: P.MulExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns BinOp for ``*``, ``/`` or ``%``.
        Raises: nothing when the requirement holds.
        """
        return BinOp(ArithOp(ctx.op.text), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    def visitAddExpr(self, ctx: P.AddExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns BinOp for ``+`` or ``-``.
        Raises: nothing when the requirement holds.
        """
        return BinOp(ArithOp(ctx.op.text), self.visit(ctx.expr(0)), self.visit(ctx.expr(1)))

    def visitFuncExpr(self, ctx: P.FuncExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns the FuncCall of the nested ``func``.
        Raises: nothing when the requirement holds.
        """
        return self.visit(ctx.func())

    def visitNumberExpr(self, ctx: P.NumberExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Number; integral literals without a point stay ints.
        Raises: nothing when the requirement holds.
        """
        return Number(_number(ctx.NUMBER().getText()))

    def visitMetricExpr(self, ctx: P.MetricExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns MetricRef with its source position.
        Raises: nothing when the requirement holds.
        """
        return MetricRef(ctx.ID().getText(), _pos(ctx.start))

    def visitParenExpr(self, ctx: P.ParenExprContext) -> Expr:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns the inner expression; the parentheses are now tree shape.
        Raises: nothing when the requirement holds.
        """
        return self.visit(ctx.expr())

    def visitFunc(self, ctx: P.FuncContext) -> FuncCall:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns FuncCall(name, args, window or None) with its source position.
        Raises: nothing when the requirement holds.
        """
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
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Alert(severity, message without quotes).
        Raises: nothing when the requirement holds.
        """
        return Alert(Severity(ctx.SEVERITY().getText()), ctx.STRING().getText()[1:-1])

    def visitFindingAction(self, ctx: P.FindingActionContext) -> Action:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Finding(severity, message without quotes).
        Raises: nothing when the requirement holds.
        """
        return Finding(Severity(ctx.SEVERITY().getText()), ctx.STRING().getText()[1:-1])

    def visitTargetAction(self, ctx: P.TargetActionContext) -> Action:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns TargetedAction(verb, target).
        Raises: nothing when the requirement holds.
        """
        return TargetedAction(Verb(ctx.verb.text), ctx.ID().getText())

    def visitReorderAction(self, ctx: P.ReorderActionContext) -> Action:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns Reorder(quantity).
        Raises: nothing when the requirement holds.
        """
        return Reorder(_number(ctx.NUMBER().getText()))

    def visitSimpleAction(self, ctx: P.SimpleActionContext) -> Action:
        """Builds one AST node from this parse-tree node.

        Requires: ``ctx`` is free of syntax errors.
        Returns SimpleAction(verb).
        Raises: nothing when the requirement holds.
        """
        return SimpleAction(Verb(ctx.verb.text))
