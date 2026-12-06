/*
 * LedgerPolicy: the little language of Ledgerwise.
 *
 * A policy is a list of rules. Each rule names the record stream it watches,
 * a condition over the record's metrics and window functions, and the actions
 * the agent takes when the condition holds:
 *
 *   RULE large_txn ON payments
 *     WHEN amount > 50000
 *     THEN FINDING HIGH "Large payment needs review"; HOLD transaction
 *   END
 *
 * Design decisions
 * ----------------
 * 1. NUMBER has no sign. Negative values use the unary minus in expr, so
 *    "revenue -5" lexes as ID MINUS NUMBER and stays a subtraction instead of
 *    becoming the two operands "revenue" and "-5".
 * 2. Keyword, stream and FUNC tokens are declared before ID. ANTLR's lexer
 *    takes the longest match and breaks ties by declaration order, so "avg"
 *    is FUNC (tie, FUNC declared first) while "avg_cost" is ID (longer match).
 * 3. UNKNOWN_WORD catches any other word, such as a misspelled keyword like
 *    WHN. It becomes one token, so the user gets one clear "mismatched input
 *    'WHN' expecting 'WHEN'" error instead of a cascade of character errors.
 * 4. ERROR_CHAR matches any single leftover character, so the lexer never
 *    fails: every problem is reported once, by the parser, with a position.
 * 5. Precedence comes from the order of alternatives in the left-recursive
 *    rules: NOT binds tighter than AND, which binds tighter than OR; unary
 *    minus binds tighter than * / %, which bind tighter than + -. Binary
 *    operators are left-associative.
 * 6. The rule is named policyRule, not rule: ANTLR would generate a class
 *    called RuleContext, which clashes with the runtime's own RuleContext.
 * 7. Every alternative has a #label, so the generated visitor has one method
 *    per construct (visitAndCond, visitMulExpr, visitAlertAction, ...), and
 *    the AST builder maps each construct to one AST node type.
 * 8. "(" can start either a parenthesised condition or a parenthesised
 *    expression. ANTLR 4's ALL(*) adaptive lookahead resolves this, because
 *    only conditions contain COMP: "(a > b)" is ParenCond, "(a + b) > c" is
 *    a comparison whose left side is ParenExpr.
 * 9. Known trade-off: stream names (sales, payments, ...) and function names
 *    (avg, count, ...) are reserved words, so they cannot be used as metric
 *    or target names.
 */
grammar LedgerPolicy;
policy     : policyRule+ EOF ;
policyRule : RULE name=ID ON stream WHEN condition THEN action (SEMI action)* END ;
stream     : SALES | INVENTORY | PAYMENTS | APPROVALS | RETURNS | CUSTOMERS ;
condition  : NOT condition                  # NotCond
           | condition AND condition        # AndCond
           | condition OR condition         # OrCond
           | LPAREN condition RPAREN        # ParenCond
           | expr COMP expr                 # CompareCond
           ;
expr       : MINUS expr                              # NegExpr
           | expr op=(STAR | SLASH | PERCENT) expr   # MulExpr
           | expr op=(PLUS | MINUS) expr             # AddExpr
           | func                                    # FuncExpr
           | NUMBER                                  # NumberExpr
           | ID                                      # MetricExpr
           | LPAREN expr RPAREN                      # ParenExpr
           ;
func       : FUNC LPAREN ID (COMMA ID)* (COMMA WINDOW)? RPAREN ;
action     : ALERT SEVERITY STRING                                           # AlertAction
           | FINDING SEVERITY STRING                                         # FindingAction
           | verb=(FLAG | ESCALATE | RECOMMEND | DRILLDOWN | REPORT | HOLD | SUSPEND) ID # TargetAction
           | REORDER NUMBER                                                  # ReorderAction
           | verb=(QUARANTINE | EXPLAIN)                                     # SimpleAction
           ;
RULE : 'RULE' ; ON : 'ON' ; WHEN : 'WHEN' ; THEN : 'THEN' ; END : 'END' ;
NOT : 'NOT' ; AND : 'AND' ; OR : 'OR' ;
ALERT : 'ALERT' ; FINDING : 'FINDING' ; FLAG : 'FLAG' ; ESCALATE : 'ESCALATE' ;
RECOMMEND : 'RECOMMEND' ; DRILLDOWN : 'DRILLDOWN' ; REPORT : 'REPORT' ;
QUARANTINE : 'QUARANTINE' ; EXPLAIN : 'EXPLAIN' ; HOLD : 'HOLD' ; REORDER : 'REORDER' ; SUSPEND : 'SUSPEND' ;
SEVERITY : 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL' ;
SALES : 'sales' ; INVENTORY : 'inventory' ; PAYMENTS : 'payments' ;
APPROVALS : 'approvals' ; RETURNS : 'returns' ; CUSTOMERS : 'customers' ;
FUNC : 'avg' | 'sum' | 'count' | 'stddev' | 'pct_change' | 'count_same' ;
COMP : '<=' | '>=' | '==' | '!=' | '<' | '>' ;
PLUS : '+' ; MINUS : '-' ; STAR : '*' ; SLASH : '/' ; PERCENT : '%' ;
LPAREN : '(' ; RPAREN : ')' ; COMMA : ',' ; SEMI : ';' ;
WINDOW : [0-9]+ ('h' | 'd') ;
NUMBER : [0-9]+ ('.' [0-9]+)? ;
STRING : '"' (~["\r\n])* '"' ;
ID : [a-z_] [a-z_0-9]* ;
COMMENT : '#' ~[\r\n]* -> skip ;
WS : [ \t\r\n]+ -> skip ;
UNKNOWN_WORD : [A-Za-z_] [A-Za-z_0-9]* ;
ERROR_CHAR : . ;
