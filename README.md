# Ledgerwise: LedgerPolicy Little Language (SE314 Assignment 2)

**NUST SEECS** · SE314 Software Construction · Instructor: **Dr. Sidra Sultana**

| Name | CMS ID |
|------|--------|
| Amina Nauman | 505389 |
| Mahnoor Amjad | 503202 |
| Rabia Ashfaq | 501656 |

## How to run

Needs Python 3.12. No Java needed: the generated ANTLR parser is included.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ledgerwise.demo
.\.venv\Scripts\python -m streamlit run app.py   # local dashboard
```

**Linux / macOS**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest
.venv/bin/python -m ledgerwise.demo
.venv/bin/python -m streamlit run app.py   # local dashboard
```

## LLM investigator (optional)

When a rule asks for `DRILLDOWN` or `EXPLAIN`, the investigator agent runs a bounded tool loop. By default an offline, deterministic planner picks the tools, so the tests and the demo need no network. `LLMInvestigatorModel` ([`ledgerwise/agents/llm_model.py`](ledgerwise/agents/llm_model.py)) plugs an OpenAI model into the same loop:

- The LLM chooses among the same five read-only tools, defined as strict JSON schemas. It only ever produces tool arguments, never code.
- Its final answer is a structured `Narrative` ([`ledgerwise/agents/narrative.py`](ledgerwise/agents/narrative.py)): a summary, each root cause with an explanation, recommended actions, a confidence level, and optionally a suggested LedgerPolicy rule.
- Every LLM-written rule goes through our own parser and validator (`check_rule_text`). `suggest_rule` turns plain English into a rule and feeds the validator's issues back for at most a few repairs. A suggestion is a draft for a person to review; nothing is added to a running policy.
- If the API is unreachable, refuses, or answers in the wrong shape, the offline planner finishes that investigation and the narrative records why. An outage never fails an audit action.
- The LLM never decides whether a rule fires.

The key is read from the environment only. Never put it in a file in this repository (`.env` is git-ignored).

```powershell
$env:OPENAI_API_KEY = "sk-..."            # this terminal only; or: setx OPENAI_API_KEY "sk-..."
$env:LEDGERWISE_LLM_MODEL = "gpt-4o-mini" # optional
.\.venv\Scripts\python -m ledgerwise.llm_demo --scenario margin_squeeze
.\.venv\Scripts\python -m ledgerwise.llm_demo --suggest "hold any weekend payment over 80000"
.\.venv\Scripts\python -m ledgerwise.llm_demo --offline   # no key needed
.\.venv\Scripts\python -m pytest -m live                  # the one test that calls OpenAI
```

## External source (optional)

The dashboard can poll an updating CSV or SQLite table instead of replaying the simulator. No manual click is required: a service-owned monitor submits each new record through the existing runtime, so window rules keep their history and alerts appear automatically. The Streamlit UI only reads frozen snapshots.

Required columns: `stream`, `record_id`, `timestamp` (timezone-aware ISO 8601), plus **exactly** the metrics declared for that stream in `ledgerwise/dsl/validator.py` (`STREAM_SCHEMAS`). Undeclared metric columns and missing schema fields are reported as source diagnostics.

**PowerShell**

```powershell
$csv = @'
stream,record_id,timestamp,amount,vendor_id,overdue_invoices,overdue_amount,is_weekend
payments,PAY-EXT-001,2026-01-05T09:00:00Z,72500,16,2,20000,0
'@
Set-Content -Path data\records.csv -Value $csv

.\.venv\Scripts\python -m streamlit run app.py
```

In the sidebar choose **External CSV** (or **External database** for SQLite) and set the path/table. Keep **Run simulation** to force an immediate poll. The `Active alerts` table is derived from notifications, escalations and failures already produced by the rules; nothing is added to a policy at runtime.

## Task flow (one path per task)

| Task | Flow | Result |
|---|---|---|
| Check everything | `.\.venv\Scripts\python -m pytest -q` | All offline tests pass; the live API test is deselected. |
| See the language work | `.\.venv\Scripts\python -m ledgerwise.demo` | ASTs, parser recovery, validation and rule triggering. |
| See the site locally | `.\.venv\Scripts\python -m streamlit run app.py` | Sidebar scenario → **Run simulation** → KPIs and 6 tabs. Default uses the offline planner. |
| Investigate with the LLM | Set `OPENAI_API_KEY`, pick **LLM** in the sidebar, run a scenario with `DRILLDOWN`/`EXPLAIN` | Investigations tab shows `narrative`: causes, actions, confidence and any checked rule. |
| Suggest a rule | Investigations tab → **Suggest a rule** → type a request | Draft shown with our parser/validator verdict; never added to a policy. |
| Check the live API once | `.\.venv\Scripts\python -m pytest -m live` | The single real OpenAI call, only when a key is set. |
| Watch an external source | Sidebar → **External CSV** or **External database** → set path/table | New records are polled automatically; alerts appear without clicking `Run simulation`. |

This is the simplified workflow: one command (or one sidebar action) per task, no separate build step, no Java, and no network unless you explicitly choose the LLM.

## What to look at first

1. [`ledgerwise/dsl/LedgerPolicy.g4`](ledgerwise/dsl/LedgerPolicy.g4): the grammar, with every design decision explained in its header.
2. [`policies/analyst.policy`](policies/analyst.policy) and [`policies/audit.policy`](policies/audit.policy): the 14 rules, two agent roles.
3. [`policies/broken.policy`](policies/broken.policy): syntax errors; 2 reported, 3 of 5 rules recovered.
4. [`policies/invalid_semantics.policy`](policies/invalid_semantics.policy): rules that parse but are semantically wrong; 3 issues reported.
5. [`ledgerwise/demo.py`](ledgerwise/demo.py): run it to see the ASTs, error recovery, validation and the automatic trigger.
6. [`tests/`](tests/): 847 offline tests (the live API test is deselected by default); each file lists its partitions at the top.

## The 14 rules

| # | Rule | Role | Stream | What it does |
|---|------|------|--------|--------------|
| 1 | `revenue_drop` | Analyst | sales | Alerts HIGH and drills into revenue when weekly revenue falls more than 15%. |
| 2 | `revenue_spike` | Analyst | sales | Flags an anomaly and asks for an explanation when revenue exceeds its 30-day mean plus 3 standard deviations. |
| 3 | `margin_squeeze` | Analyst | sales | Alerts when gross margin is under 20% while unit cost rose over 10% in 30 days. |
| 4 | `target_hit` | Analyst | sales | Reports a target summary when 30-day revenue reaches the monthly target. |
| 5 | `stockout_risk` | Analyst | inventory | Alerts and reorders 200 units when stock falls below the reorder point. |
| 6 | `dead_stock` | Analyst | inventory | Recommends a markdown for stock unsold for 90 days and worth over 5,000. |
| 7 | `overdue_ar` | Analyst | payments | Escalates to the CFO when over 10 invoices or over 100,000 are overdue. |
| 8 | `churn_signal` | Analyst | customers | Alerts and reports churn when active customers fall over 5% in 30 days. |
| 9 | `large_txn` | Audit | payments | Raises a finding, holds the payment and escalates when a payment exceeds 50,000. |
| 10 | `duplicate_payment` | Audit | payments | Holds a payment when the same vendor and amount appear more than once in 7 days. |
| 11 | `weekend_round_payment` | Audit | payments | Records a LOW finding for a round-thousand payment of at least 10,000 posted at the weekend. |
| 12 | `over_limit_approval` | Audit | approvals | Records a CRITICAL finding and escalates when an approval exceeds the approver's limit. |
| 13 | `refund_surge` | Audit | returns | Suspends automatic refunds when the refund rate doubles its 30-day mean or more than 50 refunds occur in a day. |
| 14 | `bad_record` | Audit | sales | Quarantines a sales record that has missing fields. |

Together, the two files use every stream, all six functions, all four severities, all twelve action verbs, `NOT`/`AND`/`OR`, parentheses, unary minus, `%` and mixed precedence. This is not a claim from reading the files: `test_policies_cover_the_whole_language` and `test_policies_use_parentheses_and_unary_minus` in `tests/test_parser.py` prove it.

## Overview

Ledgerwise is an agentic business analyst and auditor. Business records (sales, inventory, payments, approvals, returns, customers) arrive as a stream, and rules written in **LedgerPolicy** fire automatically on every arriving record. Two policy files give two agent roles on one engine: `analyst.policy` watches business performance (8 rules) and `audit.policy` watches controls and fraud (6 rules). The design follows *Continuous auditing with a multi-agent system* (Decision Support Systems 42(4), 2007).

```
RULE large_txn ON payments
  WHEN amount > 50000
  THEN FINDING HIGH "Large payment needs review"; HOLD transaction; ESCALATE finance_manager
END
```

In the semester project, Ledgerwise extends our earlier open-source project *ai-business-analyst* (a LangGraph agent that answers business questions on request). It follows the TradingAgents multi-agent design (arXiv 2412.20138), and LedgerPolicy is what makes it trigger automatically. This assignment builds the language on its own: grammar, AST, parser with error recovery, semantic validator and evaluator.

## Why an external DSL?

The brief contrasts an **external** DSL (its own syntax, lexer, parser and interpreter) with an **internal** one (built inside a host language from its functions and types). We chose external for four reasons:

1. **Rules are written and reviewed by auditors and analysts, not Python developers.** `WHEN amount > 50000 THEN HOLD transaction` reads like the control it implements. An internal DSL would still look like Python: `rule("large_txn").on(PAYMENTS).when(m("amount") > 50000)`.
2. **The language is closed, which matters for an auditor.** A LedgerPolicy rule can only read the record's metrics, call six window functions and choose from twelve fixed actions. An internal DSL runs inside Python, so a "rule" could import `os` or change state, and nobody can prove what a policy file does just by reading it.
3. **Errors are in the domain's terms.** The parser says `line 16:2 mismatched input 'WHN' expecting 'WHEN'`, and the validator says `metric 'overdue_amount' is not in the inventory schema`. With an internal DSL, the same mistake surfaces as a Python traceback.
4. **Rules are data.** A policy can be stored, versioned, diffed, shown to a reviewer and printed back from its AST (`parse(str(rule)) == rule` is tested), independently of the host language of the semester project's agent runtime.

**Why not a system prompt?** An LLM reading "hold any payment over 50,000" is not deterministic, so the same record can give different answers. An LLM cannot be tested exactly at a threshold (50,000 must *not* fire, 50,001 must), and it costs a model call per record. Audit controls must fire reproducibly. In Ledgerwise, the LLM agent comes in *after* a rule fires (`EXPLAIN`, `DRILLDOWN`); it never decides *whether* a control fires.

**Why not a JSON config?** JSON can hold the same tree, but then people write the AST by hand. `revenue > avg(revenue, 30d) + 3 * stddev(revenue, 30d)` becomes about 20 lines of nested `{"op": ..., "left": ..., "right": ...}`. Precedence would have to be spelled out by nesting, and errors would point at JSON paths instead of rules. JSON is a good *serialisation* of our AST later. It is a poor language for people to write.

## Setup details

The repository includes the generated parser, so Java is **not** needed to run the code or the tests. It is needed only to regenerate the parser after editing the grammar: install `requirements-dev.txt` (adds `antlr4-tools`, which downloads a JRE if none is installed) and run the gen script.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process Bypass
python -m pip install -r requirements.txt       # run + test (no Java needed)
python -m pip install -r requirements-dev.txt   # only to regenerate the parser
python -m pytest                      # all tests
python -m pytest --cov                # tests + coverage summary
python -m ledgerwise.demo             # the four-section demo
.\scripts\gen.ps1                     # only after editing LedgerPolicy.g4
```

**Linux / macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt       # run + test (no Java needed)
python -m pip install -r requirements-dev.txt   # only to regenerate the parser
python -m pytest
python -m pytest --cov
python -m ledgerwise.demo
./scripts/gen.sh                      # only after editing LedgerPolicy.g4
```

The parser is generated with:
`antlr4 -v 4.13.2 -Dlanguage=Python3 -visitor -no-listener -o ledgerwise/dsl/generated ledgerwise/dsl/LedgerPolicy.g4`

**VS Code:** open the folder and install the recommended extensions (Python, and *ANTLR4 grammar syntax support* by Mike Lischke). `.vscode/settings.json` selects `.venv` and enables pytest. `.vscode/launch.json` has **Ledgerwise demo** and **Debug ANTLR4 grammar (parse tree)**. On Linux/macOS, change the interpreter path in `settings.json` to `.venv/bin/python`.

The parse-tree debugger reads ANTLR interpreter data from `ledgerwise/dsl/.antlr/` (git-ignored). Install `requirements-dev.txt` and run `scripts/gen.ps1` or `scripts/gen.sh` once to create it; otherwise F5 fails with *"Debugger creation failed ... no interpreter data has been generated yet"*.

## Project layout

```
ledgerwise/
  dsl/
    LedgerPolicy.g4      grammar (syntax), with the design decisions in its header
    generated/           ANTLR 4.13.2 lexer, parser and visitor (committed)
    errors.py            SyntaxIssue, SemanticIssue, CollectingErrorListener
    parser.py            parse_policy -> ParseResult(policy, errors, valid_rule_names)
    builder.py           AstBuilder(LedgerPolicyVisitor): parse tree -> AST
    ast.py               immutable AST (representation)
    validator.py         semantic checks and STREAM_SCHEMAS
    evaluator.py         recursive evaluator (semantics) and WindowFunctions protocol
    tree.py              ASCII rendering of ASTs
  agents/
    investigator_agent.py  bounded tool loop, offline backend, PlannerModel
    llm_model.py           LLMInvestigatorModel (OpenAI), suggest_rule
    narrative.py           Narrative, RuleSuggestion, check_rule_text
  demo.py                python -m ledgerwise.demo
  llm_demo.py            python -m ledgerwise.llm_demo (LLM investigations, rule suggestions)
policies/                analyst, audit, demo, broken, invalid_semantics
tests/                   pytest suites; each file lists its partitions at the top
scripts/                 gen.ps1 / gen.sh (regenerate parser), report_inputs.py, make_submission.py
docs/                    report-inputs.md, screenshots/
```

## The language in three layers

**1. Syntax and grammar** (`LedgerPolicy.g4`). A policy is `policyRule+`. A rule is `RULE name ON stream WHEN condition THEN action (; action)* END`. Grammar decisions:

- `NUMBER` has no sign. Negatives use unary minus, so `revenue -5` stays a subtraction instead of becoming two operands.
- Keyword, stream and `FUNC` tokens come before `ID`. The lexer takes the longest match and breaks ties by declaration order, so `avg` is `FUNC` and `avg_cost` is `ID`.
- `UNKNOWN_WORD` turns a misspelled keyword such as `WHN` into one clear error, instead of a cascade.
- `ERROR_CHAR` matches any leftover character, so the lexer never fails. Every problem is reported once, by the parser, with a position.
- Precedence comes from the order of alternatives: `NOT` > `AND` > `OR`, and unary minus > `* / %` > `+ -`. Binary operators are left-associative.
- The rule is called `policyRule` because `rule` would generate `RuleContext`, which clashes with ANTLR's runtime class.
- `#labels` give one visitor method per construct (`visitAndCond`, `visitMulExpr`, ...), so each construct maps to one AST node type.
- `(condition)` vs `(expr)` is resolved by ANTLR 4's ALL(*) lookahead, because only conditions contain `COMP`.
- Known trade-off: stream and function names are reserved words.

**2. Representation** (`ast.py`). Every node is a `@dataclass(frozen=True, slots=True)`, every sequence is a `tuple`, and `__post_init__` checks invariants (identifiers, non-empty actions, allowed verbs). Enums cover `Stream`, `Severity`, `Verb`, `CompOp`, `ArithOp` and `FuncName`. `Neg(Number(x))` is folded into `Number(-x)`. `str()` prints valid LedgerPolicy with minimal parentheses, and `parse(str(rule)) == rule` holds for all 14 rules.

```
Condition = And | Or | Not | Comparison(op, left, right)
Expr      = Number | MetricRef | BinOp(op, left, right) | Neg | FuncCall(name, args, window)
Action    = Alert(severity, message) | Finding(severity, message)
          | TargetedAction(verb, target) | Reorder(quantity) | SimpleAction(verb)
```

**3. Semantics and evaluation.** `validator.py` enforces what a context-free grammar cannot:

- `avg`/`sum`/`count`/`stddev`/`pct_change` take exactly one metric and a window.
- `count_same` takes two or more fields and a window.
- Every metric must be in its stream's schema.
- `REORDER` takes a positive whole number.
- Rule names are unique.

`evaluator.py` is a recursive interpreter with these semantics:

- Comparisons are on floats.
- `pct_change` is a percentage (`-15` = a 15% fall).
- A missing metric or division/modulo by zero raises `EvaluationError` naming the rule.
- `AND`/`OR` short-circuit.
- A rule *fires* when its condition is true for the arriving record. Edge-triggering (fire once, re-arm when false) is the semester project's agent runtime's job.

Window functions come from a `WindowFunctions` protocol. `FixedWindowFunctions` is a stub for tests and the demo.

## Error handling: real outputs

Syntax errors are collected by a `CollectingErrorListener` attached to both lexer and parser. `parse_policy` never raises on bad input, and a rule loads only if its parse subtree has no error node and no recognition exception.

`policies/broken.policy` (from `python -m ledgerwise.demo`):

```
Syntax errors: 2
  line 15:0 extraneous input 'RULE' expecting {'END', ';'}
  line 16:2 mismatched input 'WHN' expecting 'WHEN'
Recovered 3 of 5 rules: revenue_drop, bad_record, overdue_ar
Skipped: stockout_risk, large_txn
No exception was raised: errors are values, and the valid rules still load.
```

The missing `END` of `stockout_risk` (lines 10-12) is detected at line 15, where the next `RULE` begins. That is the first token that cannot belong to `stockout_risk`.

`policies/invalid_semantics.policy`:

```
Parsed 3 rules with 0 syntax errors.
Semantic issues: 3
  line 6:17 rule avg_without_window: avg needs a window, e.g. avg(revenue, 30d)
  line 12:7 rule count_same_one_field: count_same needs at least 2 fields to compare, got 1
  line 18:7 rule wrong_stream_metric: metric 'overdue_amount' is not in the inventory schema
Rules loaded after validation: none
```

Columns are 0-based, as ANTLR reports them.

## Benefits and trade-offs

**Benefits**
- *Readability:* each control is four lines a business auditor can review, and the README table above is almost a transliteration.
- *Faster domain change:* a new control is a new rule in a text file. No Python changes, no redeploy of agent code.
- *Fewer boilerplate errors:* the grammar, the validator and frozen ASTs catch errors before a rule ever runs. A broken rule is skipped and reported, and the others still load.
- *Safety:* rules cannot execute arbitrary code.

**Trade-offs**
- *Upfront cost:* a grammar, a generated parser, an AST, a validator and an evaluator, plus about 300 tests. Hand-written `if` statements would have been quicker for 14 rules.
- *Tooling:* the generator needs Java (we commit its output). `.policy` files get no highlighting or autocomplete unless we build it.
- *Learning curve:* newcomers must learn reserved words, the `END` terminator and what a window is.
- *Language creep:* the biggest risk. Every new request ("can a rule set a variable?", "can it loop over vendors?", "can it call another rule?") pushes the language toward a worse general-purpose language. Our guard is the scope written into the grammar: rules may only *compare* metrics and window functions and *choose* actions. New needs become new vocabulary (a new window function, a new action verb), never new control flow. Anything procedural belongs to the Python agent runtime.

**When to build one, and when not.** Build it when the same kind of rule is written over and over by domain experts, and must be declarative, checkable and auditable. That is exactly the continuous-auditing setting, with a policy per role and more rules every quarter. Do not build one for a one-off check, or for a problem a library already solves. A single fixed threshold would just be an `if` statement.

Screenshots of the tests, parse tree and demo are in the PDF report.

## Tests

```
python -m pytest            # all suites
python -m pytest --cov      # with coverage (generated code excluded)
```

The suites were written before the code they test, in separate commits (see `git log`). Each file opens with a comment listing its partitions. `docs/report-inputs.md` has the per-file counts, the total and the coverage summary from a real run.
