# Generated from ledgerwise/dsl/LedgerPolicy.g4 by ANTLR 4.13.2
# encoding: utf-8
from antlr4 import *
from io import StringIO
import sys
if sys.version_info[1] > 5:
	from typing import TextIO
else:
	from typing.io import TextIO

def serializedATN():
    return [
        4,1,46,117,2,0,7,0,2,1,7,1,2,2,7,2,2,3,7,3,2,4,7,4,2,5,7,5,2,6,7,
        6,1,0,4,0,16,8,0,11,0,12,0,17,1,0,1,0,1,1,1,1,1,1,1,1,1,1,1,1,1,
        1,1,1,1,1,1,1,5,1,32,8,1,10,1,12,1,35,9,1,1,1,1,1,1,2,1,2,1,3,1,
        3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,1,3,3,3,52,8,3,1,3,1,3,1,3,1,3,
        1,3,1,3,5,3,60,8,3,10,3,12,3,63,9,3,1,4,1,4,1,4,1,4,1,4,1,4,1,4,
        1,4,1,4,1,4,3,4,75,8,4,1,4,1,4,1,4,1,4,1,4,1,4,5,4,83,8,4,10,4,12,
        4,86,9,4,1,5,1,5,1,5,1,5,1,5,5,5,93,8,5,10,5,12,5,96,9,5,1,5,1,5,
        3,5,100,8,5,1,5,1,5,1,6,1,6,1,6,1,6,1,6,1,6,1,6,1,6,1,6,1,6,1,6,
        3,6,115,8,6,1,6,0,2,6,8,7,0,2,4,6,8,10,12,0,5,1,0,22,27,1,0,32,34,
        1,0,30,31,3,0,11,15,18,18,20,20,1,0,16,17,127,0,15,1,0,0,0,2,21,
        1,0,0,0,4,38,1,0,0,0,6,51,1,0,0,0,8,74,1,0,0,0,10,87,1,0,0,0,12,
        114,1,0,0,0,14,16,3,2,1,0,15,14,1,0,0,0,16,17,1,0,0,0,17,15,1,0,
        0,0,17,18,1,0,0,0,18,19,1,0,0,0,19,20,5,0,0,1,20,1,1,0,0,0,21,22,
        5,1,0,0,22,23,5,42,0,0,23,24,5,2,0,0,24,25,3,4,2,0,25,26,5,3,0,0,
        26,27,3,6,3,0,27,28,5,4,0,0,28,33,3,12,6,0,29,30,5,38,0,0,30,32,
        3,12,6,0,31,29,1,0,0,0,32,35,1,0,0,0,33,31,1,0,0,0,33,34,1,0,0,0,
        34,36,1,0,0,0,35,33,1,0,0,0,36,37,5,5,0,0,37,3,1,0,0,0,38,39,7,0,
        0,0,39,5,1,0,0,0,40,41,6,3,-1,0,41,42,5,6,0,0,42,52,3,6,3,5,43,44,
        5,35,0,0,44,45,3,6,3,0,45,46,5,36,0,0,46,52,1,0,0,0,47,48,3,8,4,
        0,48,49,5,29,0,0,49,50,3,8,4,0,50,52,1,0,0,0,51,40,1,0,0,0,51,43,
        1,0,0,0,51,47,1,0,0,0,52,61,1,0,0,0,53,54,10,4,0,0,54,55,5,7,0,0,
        55,60,3,6,3,5,56,57,10,3,0,0,57,58,5,8,0,0,58,60,3,6,3,4,59,53,1,
        0,0,0,59,56,1,0,0,0,60,63,1,0,0,0,61,59,1,0,0,0,61,62,1,0,0,0,62,
        7,1,0,0,0,63,61,1,0,0,0,64,65,6,4,-1,0,65,66,5,31,0,0,66,75,3,8,
        4,7,67,75,3,10,5,0,68,75,5,40,0,0,69,75,5,42,0,0,70,71,5,35,0,0,
        71,72,3,8,4,0,72,73,5,36,0,0,73,75,1,0,0,0,74,64,1,0,0,0,74,67,1,
        0,0,0,74,68,1,0,0,0,74,69,1,0,0,0,74,70,1,0,0,0,75,84,1,0,0,0,76,
        77,10,6,0,0,77,78,7,1,0,0,78,83,3,8,4,7,79,80,10,5,0,0,80,81,7,2,
        0,0,81,83,3,8,4,6,82,76,1,0,0,0,82,79,1,0,0,0,83,86,1,0,0,0,84,82,
        1,0,0,0,84,85,1,0,0,0,85,9,1,0,0,0,86,84,1,0,0,0,87,88,5,28,0,0,
        88,89,5,35,0,0,89,94,5,42,0,0,90,91,5,37,0,0,91,93,5,42,0,0,92,90,
        1,0,0,0,93,96,1,0,0,0,94,92,1,0,0,0,94,95,1,0,0,0,95,99,1,0,0,0,
        96,94,1,0,0,0,97,98,5,37,0,0,98,100,5,39,0,0,99,97,1,0,0,0,99,100,
        1,0,0,0,100,101,1,0,0,0,101,102,5,36,0,0,102,11,1,0,0,0,103,104,
        5,9,0,0,104,105,5,21,0,0,105,115,5,41,0,0,106,107,5,10,0,0,107,108,
        5,21,0,0,108,115,5,41,0,0,109,110,7,3,0,0,110,115,5,42,0,0,111,112,
        5,19,0,0,112,115,5,40,0,0,113,115,7,4,0,0,114,103,1,0,0,0,114,106,
        1,0,0,0,114,109,1,0,0,0,114,111,1,0,0,0,114,113,1,0,0,0,115,13,1,
        0,0,0,11,17,33,51,59,61,74,82,84,94,99,114
    ]

class LedgerPolicyParser ( Parser ):

    grammarFileName = "LedgerPolicy.g4"

    atn = ATNDeserializer().deserialize(serializedATN())

    decisionsToDFA = [ DFA(ds, i) for i, ds in enumerate(atn.decisionToState) ]

    sharedContextCache = PredictionContextCache()

    literalNames = [ "<INVALID>", "'RULE'", "'ON'", "'WHEN'", "'THEN'", 
                     "'END'", "'NOT'", "'AND'", "'OR'", "'ALERT'", "'FINDING'", 
                     "'FLAG'", "'ESCALATE'", "'RECOMMEND'", "'DRILLDOWN'", 
                     "'REPORT'", "'QUARANTINE'", "'EXPLAIN'", "'HOLD'", 
                     "'REORDER'", "'SUSPEND'", "<INVALID>", "'sales'", "'inventory'", 
                     "'payments'", "'approvals'", "'returns'", "'customers'", 
                     "<INVALID>", "<INVALID>", "'+'", "'-'", "'*'", "'/'", 
                     "'%'", "'('", "')'", "','", "';'" ]

    symbolicNames = [ "<INVALID>", "RULE", "ON", "WHEN", "THEN", "END", 
                      "NOT", "AND", "OR", "ALERT", "FINDING", "FLAG", "ESCALATE", 
                      "RECOMMEND", "DRILLDOWN", "REPORT", "QUARANTINE", 
                      "EXPLAIN", "HOLD", "REORDER", "SUSPEND", "SEVERITY", 
                      "SALES", "INVENTORY", "PAYMENTS", "APPROVALS", "RETURNS", 
                      "CUSTOMERS", "FUNC", "COMP", "PLUS", "MINUS", "STAR", 
                      "SLASH", "PERCENT", "LPAREN", "RPAREN", "COMMA", "SEMI", 
                      "WINDOW", "NUMBER", "STRING", "ID", "COMMENT", "WS", 
                      "UNKNOWN_WORD", "ERROR_CHAR" ]

    RULE_policy = 0
    RULE_policyRule = 1
    RULE_stream = 2
    RULE_condition = 3
    RULE_expr = 4
    RULE_func = 5
    RULE_action = 6

    ruleNames =  [ "policy", "policyRule", "stream", "condition", "expr", 
                   "func", "action" ]

    EOF = Token.EOF
    RULE=1
    ON=2
    WHEN=3
    THEN=4
    END=5
    NOT=6
    AND=7
    OR=8
    ALERT=9
    FINDING=10
    FLAG=11
    ESCALATE=12
    RECOMMEND=13
    DRILLDOWN=14
    REPORT=15
    QUARANTINE=16
    EXPLAIN=17
    HOLD=18
    REORDER=19
    SUSPEND=20
    SEVERITY=21
    SALES=22
    INVENTORY=23
    PAYMENTS=24
    APPROVALS=25
    RETURNS=26
    CUSTOMERS=27
    FUNC=28
    COMP=29
    PLUS=30
    MINUS=31
    STAR=32
    SLASH=33
    PERCENT=34
    LPAREN=35
    RPAREN=36
    COMMA=37
    SEMI=38
    WINDOW=39
    NUMBER=40
    STRING=41
    ID=42
    COMMENT=43
    WS=44
    UNKNOWN_WORD=45
    ERROR_CHAR=46

    def __init__(self, input:TokenStream, output:TextIO = sys.stdout):
        super().__init__(input, output)
        self.checkVersion("4.13.2")
        self._interp = ParserATNSimulator(self, self.atn, self.decisionsToDFA, self.sharedContextCache)
        self._predicates = None




    class PolicyContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser

        def EOF(self):
            return self.getToken(LedgerPolicyParser.EOF, 0)

        def policyRule(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.PolicyRuleContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.PolicyRuleContext,i)


        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_policy

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitPolicy" ):
                return visitor.visitPolicy(self)
            else:
                return visitor.visitChildren(self)




    def policy(self):

        localctx = LedgerPolicyParser.PolicyContext(self, self._ctx, self.state)
        self.enterRule(localctx, 0, self.RULE_policy)
        self._la = 0 # Token type
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 15 
            self._errHandler.sync(self)
            _la = self._input.LA(1)
            while True:
                self.state = 14
                self.policyRule()
                self.state = 17 
                self._errHandler.sync(self)
                _la = self._input.LA(1)
                if not (_la==1):
                    break

            self.state = 19
            self.match(LedgerPolicyParser.EOF)
        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.exitRule()
        return localctx


    class PolicyRuleContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser
            self.name = None # Token

        def RULE(self):
            return self.getToken(LedgerPolicyParser.RULE, 0)

        def ON(self):
            return self.getToken(LedgerPolicyParser.ON, 0)

        def stream(self):
            return self.getTypedRuleContext(LedgerPolicyParser.StreamContext,0)


        def WHEN(self):
            return self.getToken(LedgerPolicyParser.WHEN, 0)

        def condition(self):
            return self.getTypedRuleContext(LedgerPolicyParser.ConditionContext,0)


        def THEN(self):
            return self.getToken(LedgerPolicyParser.THEN, 0)

        def action(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ActionContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ActionContext,i)


        def END(self):
            return self.getToken(LedgerPolicyParser.END, 0)

        def ID(self):
            return self.getToken(LedgerPolicyParser.ID, 0)

        def SEMI(self, i:int=None):
            if i is None:
                return self.getTokens(LedgerPolicyParser.SEMI)
            else:
                return self.getToken(LedgerPolicyParser.SEMI, i)

        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_policyRule

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitPolicyRule" ):
                return visitor.visitPolicyRule(self)
            else:
                return visitor.visitChildren(self)




    def policyRule(self):

        localctx = LedgerPolicyParser.PolicyRuleContext(self, self._ctx, self.state)
        self.enterRule(localctx, 2, self.RULE_policyRule)
        self._la = 0 # Token type
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 21
            self.match(LedgerPolicyParser.RULE)
            self.state = 22
            localctx.name = self.match(LedgerPolicyParser.ID)
            self.state = 23
            self.match(LedgerPolicyParser.ON)
            self.state = 24
            self.stream()
            self.state = 25
            self.match(LedgerPolicyParser.WHEN)
            self.state = 26
            self.condition(0)
            self.state = 27
            self.match(LedgerPolicyParser.THEN)
            self.state = 28
            self.action()
            self.state = 33
            self._errHandler.sync(self)
            _la = self._input.LA(1)
            while _la==38:
                self.state = 29
                self.match(LedgerPolicyParser.SEMI)
                self.state = 30
                self.action()
                self.state = 35
                self._errHandler.sync(self)
                _la = self._input.LA(1)

            self.state = 36
            self.match(LedgerPolicyParser.END)
        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.exitRule()
        return localctx


    class StreamContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser

        def SALES(self):
            return self.getToken(LedgerPolicyParser.SALES, 0)

        def INVENTORY(self):
            return self.getToken(LedgerPolicyParser.INVENTORY, 0)

        def PAYMENTS(self):
            return self.getToken(LedgerPolicyParser.PAYMENTS, 0)

        def APPROVALS(self):
            return self.getToken(LedgerPolicyParser.APPROVALS, 0)

        def RETURNS(self):
            return self.getToken(LedgerPolicyParser.RETURNS, 0)

        def CUSTOMERS(self):
            return self.getToken(LedgerPolicyParser.CUSTOMERS, 0)

        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_stream

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitStream" ):
                return visitor.visitStream(self)
            else:
                return visitor.visitChildren(self)




    def stream(self):

        localctx = LedgerPolicyParser.StreamContext(self, self._ctx, self.state)
        self.enterRule(localctx, 4, self.RULE_stream)
        self._la = 0 # Token type
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 38
            _la = self._input.LA(1)
            if not((((_la) & ~0x3f) == 0 and ((1 << _la) & 264241152) != 0)):
                self._errHandler.recoverInline(self)
            else:
                self._errHandler.reportMatch(self)
                self.consume()
        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.exitRule()
        return localctx


    class ConditionContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser


        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_condition

     
        def copyFrom(self, ctx:ParserRuleContext):
            super().copyFrom(ctx)


    class OrCondContext(ConditionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ConditionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def condition(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ConditionContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ConditionContext,i)

        def OR(self):
            return self.getToken(LedgerPolicyParser.OR, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitOrCond" ):
                return visitor.visitOrCond(self)
            else:
                return visitor.visitChildren(self)


    class AndCondContext(ConditionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ConditionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def condition(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ConditionContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ConditionContext,i)

        def AND(self):
            return self.getToken(LedgerPolicyParser.AND, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitAndCond" ):
                return visitor.visitAndCond(self)
            else:
                return visitor.visitChildren(self)


    class NotCondContext(ConditionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ConditionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def NOT(self):
            return self.getToken(LedgerPolicyParser.NOT, 0)
        def condition(self):
            return self.getTypedRuleContext(LedgerPolicyParser.ConditionContext,0)


        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitNotCond" ):
                return visitor.visitNotCond(self)
            else:
                return visitor.visitChildren(self)


    class CompareCondContext(ConditionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ConditionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def expr(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ExprContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ExprContext,i)

        def COMP(self):
            return self.getToken(LedgerPolicyParser.COMP, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitCompareCond" ):
                return visitor.visitCompareCond(self)
            else:
                return visitor.visitChildren(self)


    class ParenCondContext(ConditionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ConditionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def LPAREN(self):
            return self.getToken(LedgerPolicyParser.LPAREN, 0)
        def condition(self):
            return self.getTypedRuleContext(LedgerPolicyParser.ConditionContext,0)

        def RPAREN(self):
            return self.getToken(LedgerPolicyParser.RPAREN, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitParenCond" ):
                return visitor.visitParenCond(self)
            else:
                return visitor.visitChildren(self)



    def condition(self, _p:int=0):
        _parentctx = self._ctx
        _parentState = self.state
        localctx = LedgerPolicyParser.ConditionContext(self, self._ctx, _parentState)
        _prevctx = localctx
        _startState = 6
        self.enterRecursionRule(localctx, 6, self.RULE_condition, _p)
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 51
            self._errHandler.sync(self)
            la_ = self._interp.adaptivePredict(self._input,2,self._ctx)
            if la_ == 1:
                localctx = LedgerPolicyParser.NotCondContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx

                self.state = 41
                self.match(LedgerPolicyParser.NOT)
                self.state = 42
                self.condition(5)
                pass

            elif la_ == 2:
                localctx = LedgerPolicyParser.ParenCondContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 43
                self.match(LedgerPolicyParser.LPAREN)
                self.state = 44
                self.condition(0)
                self.state = 45
                self.match(LedgerPolicyParser.RPAREN)
                pass

            elif la_ == 3:
                localctx = LedgerPolicyParser.CompareCondContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 47
                self.expr(0)
                self.state = 48
                self.match(LedgerPolicyParser.COMP)
                self.state = 49
                self.expr(0)
                pass


            self._ctx.stop = self._input.LT(-1)
            self.state = 61
            self._errHandler.sync(self)
            _alt = self._interp.adaptivePredict(self._input,4,self._ctx)
            while _alt!=2 and _alt!=ATN.INVALID_ALT_NUMBER:
                if _alt==1:
                    if self._parseListeners is not None:
                        self.triggerExitRuleEvent()
                    _prevctx = localctx
                    self.state = 59
                    self._errHandler.sync(self)
                    la_ = self._interp.adaptivePredict(self._input,3,self._ctx)
                    if la_ == 1:
                        localctx = LedgerPolicyParser.AndCondContext(self, LedgerPolicyParser.ConditionContext(self, _parentctx, _parentState))
                        self.pushNewRecursionContext(localctx, _startState, self.RULE_condition)
                        self.state = 53
                        if not self.precpred(self._ctx, 4):
                            from antlr4.error.Errors import FailedPredicateException
                            raise FailedPredicateException(self, "self.precpred(self._ctx, 4)")
                        self.state = 54
                        self.match(LedgerPolicyParser.AND)
                        self.state = 55
                        self.condition(5)
                        pass

                    elif la_ == 2:
                        localctx = LedgerPolicyParser.OrCondContext(self, LedgerPolicyParser.ConditionContext(self, _parentctx, _parentState))
                        self.pushNewRecursionContext(localctx, _startState, self.RULE_condition)
                        self.state = 56
                        if not self.precpred(self._ctx, 3):
                            from antlr4.error.Errors import FailedPredicateException
                            raise FailedPredicateException(self, "self.precpred(self._ctx, 3)")
                        self.state = 57
                        self.match(LedgerPolicyParser.OR)
                        self.state = 58
                        self.condition(4)
                        pass

             
                self.state = 63
                self._errHandler.sync(self)
                _alt = self._interp.adaptivePredict(self._input,4,self._ctx)

        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.unrollRecursionContexts(_parentctx)
        return localctx


    class ExprContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser


        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_expr

     
        def copyFrom(self, ctx:ParserRuleContext):
            super().copyFrom(ctx)


    class MulExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.op = None # Token
            self.copyFrom(ctx)

        def expr(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ExprContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ExprContext,i)

        def STAR(self):
            return self.getToken(LedgerPolicyParser.STAR, 0)
        def SLASH(self):
            return self.getToken(LedgerPolicyParser.SLASH, 0)
        def PERCENT(self):
            return self.getToken(LedgerPolicyParser.PERCENT, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitMulExpr" ):
                return visitor.visitMulExpr(self)
            else:
                return visitor.visitChildren(self)


    class MetricExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def ID(self):
            return self.getToken(LedgerPolicyParser.ID, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitMetricExpr" ):
                return visitor.visitMetricExpr(self)
            else:
                return visitor.visitChildren(self)


    class NumberExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def NUMBER(self):
            return self.getToken(LedgerPolicyParser.NUMBER, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitNumberExpr" ):
                return visitor.visitNumberExpr(self)
            else:
                return visitor.visitChildren(self)


    class NegExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def MINUS(self):
            return self.getToken(LedgerPolicyParser.MINUS, 0)
        def expr(self):
            return self.getTypedRuleContext(LedgerPolicyParser.ExprContext,0)


        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitNegExpr" ):
                return visitor.visitNegExpr(self)
            else:
                return visitor.visitChildren(self)


    class AddExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.op = None # Token
            self.copyFrom(ctx)

        def expr(self, i:int=None):
            if i is None:
                return self.getTypedRuleContexts(LedgerPolicyParser.ExprContext)
            else:
                return self.getTypedRuleContext(LedgerPolicyParser.ExprContext,i)

        def PLUS(self):
            return self.getToken(LedgerPolicyParser.PLUS, 0)
        def MINUS(self):
            return self.getToken(LedgerPolicyParser.MINUS, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitAddExpr" ):
                return visitor.visitAddExpr(self)
            else:
                return visitor.visitChildren(self)


    class ParenExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def LPAREN(self):
            return self.getToken(LedgerPolicyParser.LPAREN, 0)
        def expr(self):
            return self.getTypedRuleContext(LedgerPolicyParser.ExprContext,0)

        def RPAREN(self):
            return self.getToken(LedgerPolicyParser.RPAREN, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitParenExpr" ):
                return visitor.visitParenExpr(self)
            else:
                return visitor.visitChildren(self)


    class FuncExprContext(ExprContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ExprContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def func(self):
            return self.getTypedRuleContext(LedgerPolicyParser.FuncContext,0)


        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitFuncExpr" ):
                return visitor.visitFuncExpr(self)
            else:
                return visitor.visitChildren(self)



    def expr(self, _p:int=0):
        _parentctx = self._ctx
        _parentState = self.state
        localctx = LedgerPolicyParser.ExprContext(self, self._ctx, _parentState)
        _prevctx = localctx
        _startState = 8
        self.enterRecursionRule(localctx, 8, self.RULE_expr, _p)
        self._la = 0 # Token type
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 74
            self._errHandler.sync(self)
            token = self._input.LA(1)
            if token in [31]:
                localctx = LedgerPolicyParser.NegExprContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx

                self.state = 65
                self.match(LedgerPolicyParser.MINUS)
                self.state = 66
                self.expr(7)
                pass
            elif token in [28]:
                localctx = LedgerPolicyParser.FuncExprContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 67
                self.func()
                pass
            elif token in [40]:
                localctx = LedgerPolicyParser.NumberExprContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 68
                self.match(LedgerPolicyParser.NUMBER)
                pass
            elif token in [42]:
                localctx = LedgerPolicyParser.MetricExprContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 69
                self.match(LedgerPolicyParser.ID)
                pass
            elif token in [35]:
                localctx = LedgerPolicyParser.ParenExprContext(self, localctx)
                self._ctx = localctx
                _prevctx = localctx
                self.state = 70
                self.match(LedgerPolicyParser.LPAREN)
                self.state = 71
                self.expr(0)
                self.state = 72
                self.match(LedgerPolicyParser.RPAREN)
                pass
            else:
                raise NoViableAltException(self)

            self._ctx.stop = self._input.LT(-1)
            self.state = 84
            self._errHandler.sync(self)
            _alt = self._interp.adaptivePredict(self._input,7,self._ctx)
            while _alt!=2 and _alt!=ATN.INVALID_ALT_NUMBER:
                if _alt==1:
                    if self._parseListeners is not None:
                        self.triggerExitRuleEvent()
                    _prevctx = localctx
                    self.state = 82
                    self._errHandler.sync(self)
                    la_ = self._interp.adaptivePredict(self._input,6,self._ctx)
                    if la_ == 1:
                        localctx = LedgerPolicyParser.MulExprContext(self, LedgerPolicyParser.ExprContext(self, _parentctx, _parentState))
                        self.pushNewRecursionContext(localctx, _startState, self.RULE_expr)
                        self.state = 76
                        if not self.precpred(self._ctx, 6):
                            from antlr4.error.Errors import FailedPredicateException
                            raise FailedPredicateException(self, "self.precpred(self._ctx, 6)")
                        self.state = 77
                        localctx.op = self._input.LT(1)
                        _la = self._input.LA(1)
                        if not((((_la) & ~0x3f) == 0 and ((1 << _la) & 30064771072) != 0)):
                            localctx.op = self._errHandler.recoverInline(self)
                        else:
                            self._errHandler.reportMatch(self)
                            self.consume()
                        self.state = 78
                        self.expr(7)
                        pass

                    elif la_ == 2:
                        localctx = LedgerPolicyParser.AddExprContext(self, LedgerPolicyParser.ExprContext(self, _parentctx, _parentState))
                        self.pushNewRecursionContext(localctx, _startState, self.RULE_expr)
                        self.state = 79
                        if not self.precpred(self._ctx, 5):
                            from antlr4.error.Errors import FailedPredicateException
                            raise FailedPredicateException(self, "self.precpred(self._ctx, 5)")
                        self.state = 80
                        localctx.op = self._input.LT(1)
                        _la = self._input.LA(1)
                        if not(_la==30 or _la==31):
                            localctx.op = self._errHandler.recoverInline(self)
                        else:
                            self._errHandler.reportMatch(self)
                            self.consume()
                        self.state = 81
                        self.expr(6)
                        pass

             
                self.state = 86
                self._errHandler.sync(self)
                _alt = self._interp.adaptivePredict(self._input,7,self._ctx)

        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.unrollRecursionContexts(_parentctx)
        return localctx


    class FuncContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser

        def FUNC(self):
            return self.getToken(LedgerPolicyParser.FUNC, 0)

        def LPAREN(self):
            return self.getToken(LedgerPolicyParser.LPAREN, 0)

        def ID(self, i:int=None):
            if i is None:
                return self.getTokens(LedgerPolicyParser.ID)
            else:
                return self.getToken(LedgerPolicyParser.ID, i)

        def RPAREN(self):
            return self.getToken(LedgerPolicyParser.RPAREN, 0)

        def COMMA(self, i:int=None):
            if i is None:
                return self.getTokens(LedgerPolicyParser.COMMA)
            else:
                return self.getToken(LedgerPolicyParser.COMMA, i)

        def WINDOW(self):
            return self.getToken(LedgerPolicyParser.WINDOW, 0)

        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_func

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitFunc" ):
                return visitor.visitFunc(self)
            else:
                return visitor.visitChildren(self)




    def func(self):

        localctx = LedgerPolicyParser.FuncContext(self, self._ctx, self.state)
        self.enterRule(localctx, 10, self.RULE_func)
        self._la = 0 # Token type
        try:
            self.enterOuterAlt(localctx, 1)
            self.state = 87
            self.match(LedgerPolicyParser.FUNC)
            self.state = 88
            self.match(LedgerPolicyParser.LPAREN)
            self.state = 89
            self.match(LedgerPolicyParser.ID)
            self.state = 94
            self._errHandler.sync(self)
            _alt = self._interp.adaptivePredict(self._input,8,self._ctx)
            while _alt!=2 and _alt!=ATN.INVALID_ALT_NUMBER:
                if _alt==1:
                    self.state = 90
                    self.match(LedgerPolicyParser.COMMA)
                    self.state = 91
                    self.match(LedgerPolicyParser.ID) 
                self.state = 96
                self._errHandler.sync(self)
                _alt = self._interp.adaptivePredict(self._input,8,self._ctx)

            self.state = 99
            self._errHandler.sync(self)
            _la = self._input.LA(1)
            if _la==37:
                self.state = 97
                self.match(LedgerPolicyParser.COMMA)
                self.state = 98
                self.match(LedgerPolicyParser.WINDOW)


            self.state = 101
            self.match(LedgerPolicyParser.RPAREN)
        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.exitRule()
        return localctx


    class ActionContext(ParserRuleContext):
        __slots__ = 'parser'

        def __init__(self, parser, parent:ParserRuleContext=None, invokingState:int=-1):
            super().__init__(parent, invokingState)
            self.parser = parser


        def getRuleIndex(self):
            return LedgerPolicyParser.RULE_action

     
        def copyFrom(self, ctx:ParserRuleContext):
            super().copyFrom(ctx)



    class FindingActionContext(ActionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ActionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def FINDING(self):
            return self.getToken(LedgerPolicyParser.FINDING, 0)
        def SEVERITY(self):
            return self.getToken(LedgerPolicyParser.SEVERITY, 0)
        def STRING(self):
            return self.getToken(LedgerPolicyParser.STRING, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitFindingAction" ):
                return visitor.visitFindingAction(self)
            else:
                return visitor.visitChildren(self)


    class AlertActionContext(ActionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ActionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def ALERT(self):
            return self.getToken(LedgerPolicyParser.ALERT, 0)
        def SEVERITY(self):
            return self.getToken(LedgerPolicyParser.SEVERITY, 0)
        def STRING(self):
            return self.getToken(LedgerPolicyParser.STRING, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitAlertAction" ):
                return visitor.visitAlertAction(self)
            else:
                return visitor.visitChildren(self)


    class ReorderActionContext(ActionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ActionContext
            super().__init__(parser)
            self.copyFrom(ctx)

        def REORDER(self):
            return self.getToken(LedgerPolicyParser.REORDER, 0)
        def NUMBER(self):
            return self.getToken(LedgerPolicyParser.NUMBER, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitReorderAction" ):
                return visitor.visitReorderAction(self)
            else:
                return visitor.visitChildren(self)


    class TargetActionContext(ActionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ActionContext
            super().__init__(parser)
            self.verb = None # Token
            self.copyFrom(ctx)

        def ID(self):
            return self.getToken(LedgerPolicyParser.ID, 0)
        def FLAG(self):
            return self.getToken(LedgerPolicyParser.FLAG, 0)
        def ESCALATE(self):
            return self.getToken(LedgerPolicyParser.ESCALATE, 0)
        def RECOMMEND(self):
            return self.getToken(LedgerPolicyParser.RECOMMEND, 0)
        def DRILLDOWN(self):
            return self.getToken(LedgerPolicyParser.DRILLDOWN, 0)
        def REPORT(self):
            return self.getToken(LedgerPolicyParser.REPORT, 0)
        def HOLD(self):
            return self.getToken(LedgerPolicyParser.HOLD, 0)
        def SUSPEND(self):
            return self.getToken(LedgerPolicyParser.SUSPEND, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitTargetAction" ):
                return visitor.visitTargetAction(self)
            else:
                return visitor.visitChildren(self)


    class SimpleActionContext(ActionContext):

        def __init__(self, parser, ctx:ParserRuleContext): # actually a LedgerPolicyParser.ActionContext
            super().__init__(parser)
            self.verb = None # Token
            self.copyFrom(ctx)

        def QUARANTINE(self):
            return self.getToken(LedgerPolicyParser.QUARANTINE, 0)
        def EXPLAIN(self):
            return self.getToken(LedgerPolicyParser.EXPLAIN, 0)

        def accept(self, visitor:ParseTreeVisitor):
            if hasattr( visitor, "visitSimpleAction" ):
                return visitor.visitSimpleAction(self)
            else:
                return visitor.visitChildren(self)



    def action(self):

        localctx = LedgerPolicyParser.ActionContext(self, self._ctx, self.state)
        self.enterRule(localctx, 12, self.RULE_action)
        self._la = 0 # Token type
        try:
            self.state = 114
            self._errHandler.sync(self)
            token = self._input.LA(1)
            if token in [9]:
                localctx = LedgerPolicyParser.AlertActionContext(self, localctx)
                self.enterOuterAlt(localctx, 1)
                self.state = 103
                self.match(LedgerPolicyParser.ALERT)
                self.state = 104
                self.match(LedgerPolicyParser.SEVERITY)
                self.state = 105
                self.match(LedgerPolicyParser.STRING)
                pass
            elif token in [10]:
                localctx = LedgerPolicyParser.FindingActionContext(self, localctx)
                self.enterOuterAlt(localctx, 2)
                self.state = 106
                self.match(LedgerPolicyParser.FINDING)
                self.state = 107
                self.match(LedgerPolicyParser.SEVERITY)
                self.state = 108
                self.match(LedgerPolicyParser.STRING)
                pass
            elif token in [11, 12, 13, 14, 15, 18, 20]:
                localctx = LedgerPolicyParser.TargetActionContext(self, localctx)
                self.enterOuterAlt(localctx, 3)
                self.state = 109
                localctx.verb = self._input.LT(1)
                _la = self._input.LA(1)
                if not((((_la) & ~0x3f) == 0 and ((1 << _la) & 1374208) != 0)):
                    localctx.verb = self._errHandler.recoverInline(self)
                else:
                    self._errHandler.reportMatch(self)
                    self.consume()
                self.state = 110
                self.match(LedgerPolicyParser.ID)
                pass
            elif token in [19]:
                localctx = LedgerPolicyParser.ReorderActionContext(self, localctx)
                self.enterOuterAlt(localctx, 4)
                self.state = 111
                self.match(LedgerPolicyParser.REORDER)
                self.state = 112
                self.match(LedgerPolicyParser.NUMBER)
                pass
            elif token in [16, 17]:
                localctx = LedgerPolicyParser.SimpleActionContext(self, localctx)
                self.enterOuterAlt(localctx, 5)
                self.state = 113
                localctx.verb = self._input.LT(1)
                _la = self._input.LA(1)
                if not(_la==16 or _la==17):
                    localctx.verb = self._errHandler.recoverInline(self)
                else:
                    self._errHandler.reportMatch(self)
                    self.consume()
                pass
            else:
                raise NoViableAltException(self)

        except RecognitionException as re:
            localctx.exception = re
            self._errHandler.reportError(self, re)
            self._errHandler.recover(self, re)
        finally:
            self.exitRule()
        return localctx



    def sempred(self, localctx:RuleContext, ruleIndex:int, predIndex:int):
        if self._predicates == None:
            self._predicates = dict()
        self._predicates[3] = self.condition_sempred
        self._predicates[4] = self.expr_sempred
        pred = self._predicates.get(ruleIndex, None)
        if pred is None:
            raise Exception("No predicate with index:" + str(ruleIndex))
        else:
            return pred(localctx, predIndex)

    def condition_sempred(self, localctx:ConditionContext, predIndex:int):
            if predIndex == 0:
                return self.precpred(self._ctx, 4)
         

            if predIndex == 1:
                return self.precpred(self._ctx, 3)
         

    def expr_sempred(self, localctx:ExprContext, predIndex:int):
            if predIndex == 2:
                return self.precpred(self._ctx, 6)
         

            if predIndex == 3:
                return self.precpred(self._ctx, 5)
         




