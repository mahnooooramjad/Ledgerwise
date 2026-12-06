# Generated from ledgerwise/dsl/LedgerPolicy.g4 by ANTLR 4.13.2
from antlr4 import *
if "." in __name__:
    from .LedgerPolicyParser import LedgerPolicyParser
else:
    from LedgerPolicyParser import LedgerPolicyParser

# This class defines a complete generic visitor for a parse tree produced by LedgerPolicyParser.

class LedgerPolicyVisitor(ParseTreeVisitor):

    # Visit a parse tree produced by LedgerPolicyParser#policy.
    def visitPolicy(self, ctx:LedgerPolicyParser.PolicyContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#policyRule.
    def visitPolicyRule(self, ctx:LedgerPolicyParser.PolicyRuleContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#stream.
    def visitStream(self, ctx:LedgerPolicyParser.StreamContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#OrCond.
    def visitOrCond(self, ctx:LedgerPolicyParser.OrCondContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#AndCond.
    def visitAndCond(self, ctx:LedgerPolicyParser.AndCondContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#NotCond.
    def visitNotCond(self, ctx:LedgerPolicyParser.NotCondContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#CompareCond.
    def visitCompareCond(self, ctx:LedgerPolicyParser.CompareCondContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#ParenCond.
    def visitParenCond(self, ctx:LedgerPolicyParser.ParenCondContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#MulExpr.
    def visitMulExpr(self, ctx:LedgerPolicyParser.MulExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#MetricExpr.
    def visitMetricExpr(self, ctx:LedgerPolicyParser.MetricExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#NumberExpr.
    def visitNumberExpr(self, ctx:LedgerPolicyParser.NumberExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#NegExpr.
    def visitNegExpr(self, ctx:LedgerPolicyParser.NegExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#AddExpr.
    def visitAddExpr(self, ctx:LedgerPolicyParser.AddExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#ParenExpr.
    def visitParenExpr(self, ctx:LedgerPolicyParser.ParenExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#FuncExpr.
    def visitFuncExpr(self, ctx:LedgerPolicyParser.FuncExprContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#func.
    def visitFunc(self, ctx:LedgerPolicyParser.FuncContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#AlertAction.
    def visitAlertAction(self, ctx:LedgerPolicyParser.AlertActionContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#FindingAction.
    def visitFindingAction(self, ctx:LedgerPolicyParser.FindingActionContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#TargetAction.
    def visitTargetAction(self, ctx:LedgerPolicyParser.TargetActionContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#ReorderAction.
    def visitReorderAction(self, ctx:LedgerPolicyParser.ReorderActionContext):
        return self.visitChildren(ctx)


    # Visit a parse tree produced by LedgerPolicyParser#SimpleAction.
    def visitSimpleAction(self, ctx:LedgerPolicyParser.SimpleActionContext):
        return self.visitChildren(ctx)



del LedgerPolicyParser