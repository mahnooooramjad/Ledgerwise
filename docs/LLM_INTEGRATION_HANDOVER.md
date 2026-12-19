# LLM integration: handover

Branch `feature/llm-investigator` (Rabia). Two commits: failing tests (`f26d697`), then the implementation (`d497668`). 800 tests pass offline.

## 1. What it does, in one paragraph

When a rule fires with `DRILLDOWN <metric>` or `EXPLAIN`, `ActionExecutor` hands the event to `InvestigatorAgent`. That agent runs a bounded tool loop and asks a *model* what to do next. Until now the only model was `PlannerModel`, a fixed offline script. We added **`LLMInvestigatorModel`**, which lets an OpenAI model choose the tools and write the report. It covers three things: **(A)** the LLM investigates, **(B)** it returns a structured narrative, and **(C)** any LedgerPolicy rule it writes is checked by our own parser and validator. **The LLM never decides whether a rule fires.** LedgerPolicy still does that, as the README promises.

## 2. Where it plugs in

```
StreamSimulator -> LedgerwiseRuntime -> analyst/audit workers -> LedgerState.trigger -> ActionExecutor
                                                                                           | DRILLDOWN / EXPLAIN
                                                                                           v
                                         InvestigatorAgent (existing bounded loop, unchanged)
                                                    | model.next_turn(task, transcript, wrap_up)
                                   +----------------+-----------------+
                             PlannerModel (default)          LLMInvestigatorModel (new)
                             offline, deterministic           | ChatClient protocol
                                                              +-- OpenAIChatClient -> OpenAI API
                                                              +-- FakeChatClient (tests only)
```

Nothing in the runtime, workers, ledger or executor changed. You switch the LLM on by passing it in:
`InvestigatorAgent(backend, LLMInvestigatorModel.from_env())`, or `LedgerwiseRuntime(..., investigator=that_agent)`.

## 3. Files

| File | Contents |
|---|---|
| `ledgerwise/agents/narrative.py` (new) | Immutable values: `Narrative` (summary, causes, recommended_actions, confidence, suggested_rule, generated_by, fallback_reason), `CauseExplanation`, `Confidence`, `RuleSuggestion`. **`check_rule_text(text)`** runs LLM-written rules through `parse_policy` + `validate` and returns every syntax or semantic issue. |
| `ledgerwise/agents/llm_model.py` (new) | `LLMSettings` (reads the env; the key is hidden from `repr`), `ChatClient` protocol, `OpenAIChatClient` (the **only** code that imports `openai`), `TOOL_SCHEMAS` (the 5 tools as strict JSON schemas), `NARRATIVE_SCHEMA` / `RULE_SCHEMA` (structured outputs), **`LLMInvestigatorModel`**, **`suggest_rule()`**. |
| `ledgerwise/agents/investigator_agent.py` | Only change: optional `narrative` field on `ModelTurn` and `InvestigationReport` (default `None`, so old code and tests are untouched). |
| `ledgerwise/llm_demo.py` (new) | Command line: `python -m ledgerwise.llm_demo [--scenario S] [--suggest "text"] [--offline]`. |
| `tests/test_llm_investigator.py` (new) | 55 tests, partitions listed in the module docstring, fully offline. One `@pytest.mark.live` test, excluded by default. |
| `pyproject.toml`, `requirements.txt`, `.gitignore`, `README.md` | `live` marker; `openai==3.73.0`; `.env` / `*.key` ignored; README section "LLM investigator (optional)". |

## 4. How one investigation runs

1. `next_turn` rebuilds the whole conversation from the agent's transcript. It sends: system prompt (warehouse tables, metric-movement SQL, dependency graph, LedgerPolicy grammar and stream schemas), the task, then every earlier tool call paired with its result. The model keeps **no conversation state**, so it is safe to share between the two worker threads.
2. The LLM is offered the 5 existing read-only tools (`query_sql`, `analyze`, `search_documents`, `make_chart`, `trace_root_causes`). Strict schemas mean it can only produce *arguments*, never code. Null fields are dropped, and malformed arguments or unknown tools become error exchanges the LLM can see.
3. Tables are capped at `max_rows` (40) and marked `"truncated": true`, so nothing is dropped silently.
4. After `max_tool_rounds` (default 4) the wrap-up turn offers **no tools**, and the LLM must answer. The loop therefore stops after at most 5 calls, as before.
5. The final answer must match `NARRATIVE_SCHEMA`. If it contains `suggested_rule`, `check_rule_text` marks it VALID or REJECTED, with the issues listed.
6. **Fallback:** if the API errors, refuses, or returns unusable JSON, the event is marked degraded. `PlannerModel` then finishes that investigation, and the narrative says `generated_by: planner` plus the reason. An outage never fails an audit action or the batch.

`suggest_rule("plain English")` uses the same grammar prompt. Our validator's issues are sent back to the LLM for a repair, with at most `max_attempts` drafts (default 2, maximum 5). The result is a draft for a person to review; it is **never** added to a running policy.

## 5. Running it

```powershell
$env:OPENAI_API_KEY = "sk-..."              # terminal only. Never in a file in the repo.
$env:LEDGERWISE_LLM_MODEL = "gpt-4o-mini"   # optional; use a model your key can access
.\.venv\Scripts\python -m ledgerwise.llm_demo --scenario margin_squeeze
.\.venv\Scripts\python -m ledgerwise.llm_demo --suggest "hold any weekend payment over 80000"
.\.venv\Scripts\python -m ledgerwise.llm_demo --offline     # no key: offline planner
.\.venv\Scripts\python -m pytest                            # offline tests; live test deselected
.\.venv\Scripts\python -m pytest -m live                    # the one real API call
.\.venv\Scripts\python -m streamlit run app.py              # dashboard; sidebar picks planner or LLM
```

Exit codes: `0` ok, `2` no key (or `--suggest` with `--offline`), `3` API unreachable during `--suggest`. The scenarios that start investigations are `revenue_drop`, `revenue_spike` and `margin_squeeze`.

## 6. Expected output

The examples below have the real format but use a scripted LLM reply. Live wording will differ.

**LLM investigation** (`--scenario margin_squeeze`):
```
ANALYST-000001  margin_squeeze: DRILLDOWN gross_margin
  summary: Gross margin fell because unit cost rose: raw cotton is up 30% ... SOP-06 Gross Margin Review applies.
  written by: gpt-4o-mini (confidence high)
  cause raw_cotton_price: Raw cotton is 30% above its mean, which pushes unit cost up.
  cause stockout_days: Stockout days tripled, so fewer units were sold at full margin.
  recommend: Renegotiate or hedge the raw cotton contract
  suggested rule (VALID, 1 attempt(s)):
    | RULE cotton_cost_watch ON sales
    |   WHEN pct_change(unit_cost, 30d) > 8
    |   THEN ALERT MEDIUM "Unit cost rising"; DRILLDOWN unit_cost
    | END
  tool rounds: 2, charts: (none)
```
Check: `written by:` names the model, each cause has an explanation, and the suggested rule carries our parser's verdict (VALID or REJECTED).

**API down or bad key at run time (fallback).** The investigation still completes, using the offline planner:
```
ANALYST-000001  margin_squeeze: DRILLDOWN gross_margin
  summary: DRILLDOWN gross_margin for rule margin_squeeze: root causes stockout_days (+300.0%), raw_cotton_price (+30.0%). Procedure: Gross Margin Review. Chart: out\charts\gross_margin_root_causes.png.
  written by: planner (confidence medium)
  fallback: gpt-4o-mini unavailable, offline planner used: APIConnectionError: Connection error.
  cause stockout_days: traced through the metric dependency graph
  cause raw_cotton_price: traced through the metric dependency graph
  tool rounds: 3, charts: out\charts\gross_margin_root_causes.png
```

**Rule suggestion, repaired on the second attempt** (`--suggest "hold any weekend payment over 80000"`; the first draft used a metric `weekend` that payments records don't have):
```
suggested rule (VALID, 2 attempt(s)):
  | RULE weekend_big_pay ON payments
  |   WHEN amount > 80000 AND is_weekend == 1
  |   THEN HOLD transaction
  | END
```

**Rule suggestion still invalid after the last attempt:**
```
suggested rule (REJECTED by LedgerPolicy, 1 attempt(s)):
  | RULE weekend_big_pay ON payments
  |   WHEN amount > 80000 AND weekend == 1
  |   THEN HOLD transaction
  | END
  ! line 2:26 rule weekend_big_pay: metric 'weekend' is not in the payments schema
```

**No key set** (exit status 2):
```
set OPENAI_API_KEY to use the LLM investigator. Set it in your terminal (never in a file in this repo), or use --offline.
```

**Offline run** (`--offline`, full timeline, no key needed). This is real output:
```
========================================================================
Investigations (offline planner; full timeline)
========================================================================
ANALYST-000004  revenue_drop: DRILLDOWN revenue
  summary: DRILLDOWN revenue for rule revenue_drop: root cause stockout_days (+300.0%). Procedure: Gross Margin Review. Chart: out\charts\revenue_root_causes.png.
  tool rounds: 3, charts: out\charts\revenue_root_causes.png

ANALYST-000009  revenue_spike: EXPLAIN revenue
  summary: EXPLAIN revenue for rule revenue_spike: root cause stockout_days (+300.0%). Procedure: Gross Margin Review. Chart: out\charts\revenue_root_causes.png.
  tool rounds: 3, charts: out\charts\revenue_root_causes.png

ANALYST-000011  margin_squeeze: DRILLDOWN gross_margin
  summary: DRILLDOWN gross_margin for rule margin_squeeze: root causes stockout_days (+300.0%), raw_cotton_price (+30.0%). Procedure: Gross Margin Review. Chart: out\charts\gross_margin_root_causes.png.
  tool rounds: 3, charts: out\charts\gross_margin_root_causes.png
```
The offline planner writes no narrative object, so these reports have no `written by` line.

**`--offline` together with `--suggest`** (exit status 2): `--suggest needs the LLM; drop --offline.`

## 7. Rubric mapping (for the viva)

- **Contracts and immutability:** every public item has Requires/Effects/Raises (enforced by `test_docstrings.py`). All new values are `frozen=True, slots=True` and hold tuples only.
- **ADT:** `LLMInvestigatorModel` has a documented AF/RI and `_check_rep()`. RI: `0 <= fallbacks <= calls`, one degraded event per fallback. A test corrupts the rep and expects `AssertionError`.
- **Thread safety:** counters and the degraded map sit behind an RLock, and the API call runs outside the lock. A barrier test runs 8 concurrent investigations.
- **Grammar:** the LLM proposes rules, and our ANTLR parser and validator decide whether they are valid.
- **Termination:** unchanged bound: at most `max_tool_rounds + 1` model calls.
- **Testing:** written test-first, partitions documented, network blocked by a fixture, the OpenAI SDK replaced by a fake.

## 8. Open items

1. **Dashboard (Stage 4B):** resolved. `run_dashboard_batch(..., model=...)` accepts an `InvestigatorModel`; `app.py` has an **Offline planner / LLM** sidebar choice, renders `report.narrative` (causes, actions, confidence, rule verdict) in the Investigations tab, and offers a **Suggest a rule** box checked by our validator. Without `OPENAI_API_KEY` the UI warns and falls back to the offline planner.
2. **Model name:** `gpt-4o-mini` is the default. If the live test reports a model error, set `LEDGERWISE_LLM_MODEL`.
3. **Secrets:** the key lives only in the environment. Never commit it; `.env` is git-ignored.
