# Rabia Stage 4B Implementation Plan

## 1. Scope
Stage 4B (branch `feature/ui-and-bugfix-docs`) adds a read-only Streamlit dashboard on top of the merged Stage 4A runtime, performs a reproduction-first bug-fix sprint (3 real defects), and consolidates final documentation.

Constraints:
- No `Co-Authored-By` lines in commits.
- Do not rewrite Stage 4A (`ledgerwise/agents/runtime.py`, worker modules) unless a verified bug fix requires a minimal patch.
- Dashboard must be decoupled/read-only: run a fresh `LedgerwiseRuntime` per simulation and return a frozen detached `DashboardData` DTO. Never store runtime/worker/queue/ledger in `st.session_state`.
- Consolidation rule: do NOT create `PROJECT_WORK_LOG.md`, `BUG_FIX_LOG.md`, `ARCHITECTURE_UML.md`, `VIVA_STUDY_GUIDE.md`, or `RUBRIC_AND_VIVA_PREPARATION.md`.

## 2. Baseline (verified before Stage 4B)
- Branch base: `main` (origin/main) at merge of Stage 4A.
- Baseline tests: `720 passed` (`pytest -q`, Python 3.12.10, Windows venv).
- Existing runtime contract used by dashboard service: `LedgerwiseRuntime(simulator=..., investigator=...)`, `run(...)` / `snapshot()`, `ledger.events()`, `ledger.results_for()`, executor observers, `runtime.failures`.

## 3. Stage 4B Architecture (actual)

```mermaid
flowchart LR
    UI[app.py\nStreamlit read-only UI] -->|scenario + investigator choice| SVC[dashboard.service.run_dashboard_batch]
    SVC --> SIM[StreamSimulator]
    LLM[LLMInvestigatorModel\noptional, key from env] --> INV
    SVC --> INV[InvestigatorAgent + OfflineBackend]
    SVC --> RT[LedgerwiseRuntime\nfresh per run]
    RT --> WS[WindowStore]
    RT --> LG[LedgerState]
    RT --> EX[ActionExecutor]
    RT --> AW[Analyst/Audit workers]
    SVC -->|collect snapshot/events/results/failures| DTO[DashboardData\nfrozen detached DTO]
    DTO --> UI
```

## 4. Data Flow

```mermaid
sequenceDiagram
    participant U as User
    participant App as app.py
    participant S as run_dashboard_batch
    participant R as LedgerwiseRuntime
    participant E as Executor/Ledger
    U->>App: Select scenario + investigator + Run simulation
    App->>S: run_dashboard_batch(scenario, model=...)
    S->>S: create fresh StreamSimulator + Investigator + Runtime
    S->>R: run(selected records)
    R-->>S: processed count or RuntimeProcessingError
    S->>R: snapshot()/ledger/events()/results_for()/executor observers
    S->>S: copy into tuples + DashboardData (frozen)
    S-->>App: DashboardData (reports may carry Narrative)
    App-->>U: Render KPIs/tabs; narrative + checked rule verdict (no live runtime stored)
```

## 5. Implementation Steps

### Part 1 - Decoupled dashboard layer (test-first)
- Pin Streamlit in `requirements.txt`.
- Extend `tests/test_docstrings.py` MODULES with `ledgerwise.dashboard.model` and `ledgerwise.dashboard.service`.
- Add `tests/test_dashboard.py` (real runtime/simulator/investigator/backend; no runtime mocks) covering:
  - full timeline (89 records, 14 fired events, processed==succeeded==89, failed==0, all 5 control types, notifications, investigations)
  - single scenario (`revenue_drop`) and invalid scenario rejection before runtime execution
  - re-run safety (two calls, no `LedgerOwnershipError`, independent detached DTOs)
  - failure path with controlled failing `OfflineBackend` subclass (`RuntimeProcessingError` caught, partial results preserved, diagnostics recorded)
  - immutability/detachment (frozen DTO, tuples only, no live runtime/ledger/thread refs, `streamlit` not imported by service)
- Implement `ledgerwise/dashboard/model.py` and `ledgerwise/dashboard/service.py`.

### Part 2 - Read-only Streamlit UI
- Implement `app.py` (read-only). Store only selected scenario + last `DashboardData` in `st.session_state`.
- No auto-run on initial load. Sidebar selector (full timeline + 14 scenarios) + `Run simulation` button.
- KPIs: processed/succeeded/failed/events/investigations.
- Tabs: Overview, Telemetry, Events & Actions, Business Controls, Investigations (render PNG charts), Failures (error banner + diagnostics table when failed > 0).
- Add AppTest smoke tests in `tests/test_dashboard.py`.

### Part 3 - Reproduction-first bug-fix sprint (3 real defects)
- Audit candidate areas: `OfflineBackend`, `StreamSimulator`, parser/validator recovery, ADT window boundaries, dashboard/runtime integration.
- For each bug: failing regression test first, minimal fix, full suite pass, record here.

### Part 4 - Docs and verification
- Update this file with actual bug entries/demo flow/Viva Q&A/rubric status.
- Add brief cross-reference in `docs/AMINA_WORK_SUMMARY_AND_VIVA_PREP.md` (no Stage 4B attribution to Amina).
- Update `README.md`.
- Run full pytest and push PR.

## 6. Demo Flow (Stage 4B)
1. `pytest -q` (all tests pass).
2. `streamlit run app.py`.
3. Show initial load does not auto-run.
4. Run full timeline: show KPIs 89/89/0/14 and tabs.
5. Open Investigations tab and render chart PNGs.
6. Run single scenario `revenue_drop` and show smaller batch.
7. (Optional) demonstrate controlled failure path via test evidence.
8. With `OPENAI_API_KEY` set, choose **LLM** in the sidebar and run `margin_squeeze`; show `report.narrative` (causes, actions, confidence and any rule verdict).
9. In the Investigations tab, use **Suggest a rule** and show that the draft is judged by our parser/validator, not trusted by the runtime.

## 7. Bug-Fix Log (reproduction-first)

### Bug 1 - `describe` crashed on a text column
- **Symptom:** `OfflineBackend.analyze(AnalysisRequest("inventory_stock", "describe", column="warehouse"))` raised `ToolError: describe failed: could not convert string to float`.
- **Root cause:** `OfflineBackend._run` called `.astype(float)` on the whole summary, including `unique`/`top` values that are strings.
- **Reproduction (failing test first):** `test_describe_text_column_returns_summary_not_tool_error` (commit `d4b80d5`), run before the fix.
- **Minimal fix:** stop coercing the whole frame; build the summary with pandas and convert only numeric statistics back to floats (commit `7a3748b`).
- **Regression test:** `tests/test_investigator.py::TestAnalyze::test_describe_text_column_returns_summary_not_tool_error`.
- **Files:** `ledgerwise/agents/investigator_agent.py`, `tests/test_investigator.py`.

### Bug 2 - simulator records did not match declared stream schemas
- **Symptom:** `test_every_record_matches_exact_stream_schema` failed: sales records had extra `region`, stock records had extra `sku`, and approval records had extra `approver`.
- **Root cause:** scenario helpers merged convenience fields that are not in `STREAM_SCHEMAS`; downstream tools and the executor saw undeclared metrics.
- **Reproduction (failing test first):** `test_every_record_matches_exact_stream_schema` (commit `7b36ba9`), run before the fix.
- **Minimal fix:** build each record from the declared schema fields only and let `ActionExecutor` fall back to `record_id` where `sku` is absent (commit `3a71e30`).
- **Regression test:** `tests/test_investigator.py::TestStreamSimulator::test_every_record_matches_exact_stream_schema`.
- **Files:** `ledgerwise/streaming/simulator.py`, `tests/test_investigator.py`.

### Bug 3 - whole-table `describe` silently dropped text columns
- **Symptom:** `describe` over `sales_transactions` returned only numeric columns; `region` and `product` disappeared instead of showing `count`/`unique`/`top`.
- **Root cause:** the fix for Bug 1 selected only numeric columns for a whole-table request, so non-numeric metrics were omitted.
- **Reproduction (failing test first):** `test_describe_mixed_table_keeps_text_columns` (commit `9bd4cba`), run before the fix.
- **Minimal fix:** use `describe(include="all")` and null out numeric-only statistics for text columns (commit `0faf600`).
- **Regression test:** `tests/test_investigator.py::TestAnalyze::test_describe_mixed_table_keeps_text_columns`.
- **Files:** `ledgerwise/agents/investigator_agent.py`, `tests/test_investigator.py`.

## 8. Viva Q&A (Stage 4B)
- Q: Why not store `LedgerwiseRuntime` in `st.session_state`?
  - A: Runtime owns threads/queues/ledger ownership and mutable shared state. Storing it breaks detachment and can leak state across reruns. The service runs a fresh runtime per request and returns immutable `DashboardData`.
- Q: Why frozen DTO + tuples?
  - A: Prevents UI from mutating backend state; makes results safe to cache/display and easy to reason about.
- Q: How does dashboard handle runtime failures?
  - A: `run_dashboard_batch` catches `RuntimeProcessingError`, preserves partial snapshot/events/results/controls and includes runtime failures in DTO so UI can show diagnostics.
- Q: Why real-runtime tests (no mocks)?
  - A: Stage 4B risk is integration/detachment; real runtime+simulator+investigator validates actual wiring and regression behavior.
- Q: How do you avoid `LedgerOwnershipError` on rerun?
  - A: Each batch creates a new `LedgerState`/runtime and discards it after collecting DTO; no ledger is reused across live runtimes.

## 9. Rubric / Status (honest)
- Streamlit dashboard (read-only, detached): implemented; sidebar chooses offline planner or optional LLM, and session state keeps only the scenario and detached data (the investigator choice is a local widget value).
- Real-runtime dashboard tests + AppTest: implemented; `tests/test_dashboard.py` passes with no runtime mocks.
- 3 reproduction-first bug fixes with logs: complete; see Section 7 with failing-test and fix commits.
- Docs consolidation + README update: complete; single task-flow table and command list in `README.md`.
- Optional LLM integration: complete; `run_dashboard_batch(model=...)`, `report.narrative` rendering and checked rule-suggestion box.
- Full suite: `847 passed, 1 deselected` (the deselected test is the live OpenAI call).
- Stage 4A runtime/workers unchanged unless minimal verified bug fix required: enforced; no Stage 4A files were modified.

## 10. Automatic discrepancy alerting and external sources

Approved extension: the dashboard can consume an external, updating record source without a user clicking `Run simulation`.

- Detection is unchanged: `Evaluator.evaluate`, the two role workers, `LedgerState`, `ActionExecutor` and `resolve_escalation` remain the only business logic.
- New source layer (`ledgerwise/streaming/source.py`): `StreamSource` protocol, `CsvSource` (append-only row offset) and `SqliteSource` (`rowid` watermark). Rows are mapped exactly onto `STREAM_SCHEMAS`; undeclared metric columns and missing schema fields are reported as source diagnostics, not silently ignored.
- New monitor (`ledgerwise/dashboard/monitor.py`): a service-owned background thread polls the source and calls `LedgerwiseRuntime.submit(record)` on one long-lived runtime for that source. This keeps `WindowStore` history between records, which is required by `avg`, `pct_change`, `sum`, `stddev` and `count_same`. No runtime, worker, queue, ledger or thread is stored in `st.session_state`.
- `ledgerwise/dashboard/service.py` now exposes `build_dashboard_data(runtime, scenario=...)`; both the original fresh-runtime batch and the monitor use the same DTO assembly.
- The UI (`app.py`) keeps the existing `Ledgerwise Dashboard` header, tab order and `Run simulation` button. It adds a Data source selector (simulated batch / CSV / SQLite), auto-refreshes the results view with `st.fragment(run_every="2s")`, and renders an `Active alerts` table derived only from `DashboardData.notifications`, `action_results` and `failures`. The `LIVE` pill now reflects polling.
- A conflicting duplicate record ID still follows the existing path: `ConflictingRecordError` → `WorkerFailure(category=INGESTION)` → `DashboardData.failures` → alerts and the Failures tab.
- Tests: `tests/test_stream_source.py` covers CSV tailing, SQLite watermarks and schema errors; `tests/test_dashboard.py` covers monitor publication, alert derivation and duplicate-ID failure. The initial-load AppTest now asserts an automatic simulated batch.
