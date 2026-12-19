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
    UI[app.py\nStreamlit read-only UI] -->|scenario selection| SVC[dashboard.service.run_dashboard_batch]
    SVC --> SIM[StreamSimulator]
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
    U->>App: Select scenario + Run simulation
    App->>S: run_dashboard_batch(scenario)
    S->>S: create fresh StreamSimulator + Investigator + Runtime
    S->>R: run(selected records)
    R-->>S: processed count or RuntimeProcessingError
    S->>R: snapshot()/ledger/events()/results_for()/executor observers
    S->>S: copy into tuples + DashboardData (frozen)
    S-->>App: DashboardData
    App-->>U: Render KPIs/tabs (no live runtime stored)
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

## 7. Bug-Fix Log (reproduction-first)

### Bug 1 - <title>
- **Symptom:** 
- **Root cause:** 
- **Reproduction (failing test first):** 
- **Minimal fix:** 
- **Regression test:** 
- **Files:** 

### Bug 2 - <title>
- **Symptom:** 
- **Root cause:** 
- **Reproduction (failing test first):** 
- **Minimal fix:** 
- **Regression test:** 
- **Files:** 

### Bug 3 - <title>
- **Symptom:** 
- **Root cause:** 
- **Reproduction (failing test first):** 
- **Minimal fix:** 
- **Regression test:** 
- **Files:** 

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
- Streamlit dashboard (read-only, detached): planned/implemented in this branch.
- Real-runtime dashboard tests + AppTest: planned/implemented in this branch.
- 3 reproduction-first bug fixes with logs: planned; to be completed with evidence.
- Docs consolidation + README update: planned.
- Stage 4A runtime/workers unchanged unless minimal verified bug fix required: enforced.
