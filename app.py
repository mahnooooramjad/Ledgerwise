"""Read-only Streamlit dashboard for Ledgerwise Stage 4B.

The UI stores only the selected scenario and the last detached DashboardData in
``st.session_state``. It never stores a runtime, worker, queue, or ledger.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from ledgerwise.agents.llm_model import (
    LLMError,
    LLMInvestigatorModel,
    LLMSettings,
    MissingApiKeyError,
    OpenAIChatClient,
    suggest_rule,
)
from ledgerwise.agents.narrative import Narrative
from ledgerwise.dashboard.service import run_dashboard_batch
from ledgerwise.streaming.simulator import SCENARIOS

FULL_TIMELINE = "Full timeline (all 14 scenarios)"
OFFLINE_INVESTIGATOR = "Offline planner"
LLM_INVESTIGATOR = "LLM (needs OPENAI_API_KEY)"


def _scenario_options() -> list[str]:
    """Returns sidebar options for batch selection.

    Requires:
        - ``SCENARIOS`` is available from the simulator module.
    Effects:
        - None.
    Returns:
        - A list containing the full-timeline option followed by scenario names.
    Raises:
        - Never raises intentionally.
    """
    return [FULL_TIMELINE, *SCENARIOS]


def _selected_scenario(option: str) -> str | None:
    """Maps a UI option to the service scenario argument.

    Requires:
        - ``option`` is a string selected from ``_scenario_options()``.
    Effects:
        - None.
    Returns:
        - ``None`` for full timeline, otherwise the scenario name.
    Raises:
        - Never raises intentionally.
    """
    return None if option == FULL_TIMELINE else option


def _investigator_model(mode: str):
    """Creates the investigator model selected in the sidebar.

    Requires:
        - ``mode`` is ``OFFLINE_INVESTIGATOR`` or ``LLM_INVESTIGATOR``.
    Effects:
        - Reads ``OPENAI_API_KEY`` from the environment only in LLM mode.
    Returns:
        - ``None`` for the default planner, or an ``LLMInvestigatorModel``.
    Raises:
        - ``MissingApiKeyError`` if LLM mode is selected without a key.
    """
    if mode == LLM_INVESTIGATOR:
        return LLMInvestigatorModel.from_env()
    return None


def _inject_css() -> None:
    """Injects visual styling for the dashboard.

    Requires:
        - Streamlit is rendering the current page.
    Effects:
        - Writes a style block to the page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    st.markdown(
        """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"] { font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }
.stApp { background: #F7F8FA; }
.block-container { padding-top: 1.5rem; padding-bottom: 2rem; max-width: 1600px; }

/* Sidebar */
section[data-testid="stSidebar"] { background: linear-gradient(180deg, #101E38 0%, #172A48 100%); border-right: 1px solid #0d1830; }
section[data-testid="stSidebar"] * { color: #E8EDF5; }
section[data-testid="stSidebar"] .stCaption, section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] * { color: #A9B6CA !important; }
section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] .stRadio label p { color: #D7DFEA !important; }
section[data-testid="stSidebar"] [data-baseweb="select"] > div { background: #1E3356; border-color: #2C446B; color: #F3F6FA; }
section[data-testid="stSidebar"] [data-baseweb="select"] span { color: #F3F6FA !important; }
section[data-testid="stSidebar"] .stButton > button { background: #C43D50; color: #FFFFFF; border: none; border-radius: 10px; font-weight: 600; padding: 0.7rem 1rem; width: 100%; box-shadow: 0 6px 16px rgba(196,61,80,0.28); }
section[data-testid="stSidebar"] .stButton > button:hover { background: #B03446; color: #FFFFFF; }
section[data-testid="stSidebar"] hr { border-color: #2C446B; }
.sidebar-brand { padding: 0.25rem 0 1rem 0; margin-bottom: 0.5rem; border-bottom: 1px solid #2C446B; }
.sidebar-brand .name { font-size: 1.1rem; font-weight: 700; color: #FFFFFF; letter-spacing: 0.02em; }
.sidebar-brand .tag { font-size: 0.72rem; color: #A9B6CA; margin-top: 0.25rem; text-transform: uppercase; letter-spacing: 0.08em; }
.sidebar-section { font-size: 0.72rem; font-weight: 600; color: #8EA0BA !important; text-transform: uppercase; letter-spacing: 0.1em; margin: 1rem 0 0.35rem 0; }

/* Header */
.page-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 1.25rem; }
.page-title { font-size: 2rem; font-weight: 700; color: #172033; margin: 0; line-height: 1.2; }
.page-subtitle { color: #7B8492; font-size: 0.95rem; margin-top: 0.35rem; }
.status-pill { display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.5rem 0.9rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; border: 1px solid #E5E8ED; background: #FFFFFF; color: #172033; white-space: nowrap; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.dot.green { background: #438B73; box-shadow: 0 0 0 4px rgba(67,139,115,0.12); }
.dot.amber { background: #D89B2B; box-shadow: 0 0 0 4px rgba(216,155,43,0.12); }
.dot.red { background: #C43D50; box-shadow: 0 0 0 4px rgba(196,61,80,0.12); }

/* KPI cards */
[data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 14px; padding: 1rem 1.1rem; box-shadow: 0 2px 8px rgba(16,30,56,0.04); }
[data-testid="stMetric"] label { color: #7B8492 !important; font-size: 0.78rem !important; font-weight: 600 !important; text-transform: uppercase; letter-spacing: 0.04em; }
[data-testid="stMetric"] [data-testid="stMetricValue"] { color: #172033; font-size: 2rem; font-weight: 700; line-height: 1.2; }
[data-testid="stMetric"] [data-testid="stMetricDelta"] { font-size: 0.78rem; }

/* Tabs */
.stTabs [data-baseweb="tab-list"] { gap: 0.25rem; background: transparent; border-bottom: 1px solid #E5E8ED; padding-bottom: 0; }
.stTabs [data-baseweb="tab"] { height: 2.8rem; padding: 0 1rem; color: #7B8492; font-weight: 500; border-radius: 8px 8px 0 0; }
.stTabs [aria-selected="true"] { color: #101E38 !important; font-weight: 600; background: #FFFFFF; border-bottom: 2px solid #101E38; }
.stTabs [data-baseweb="tab-highlight"] { display: none; }
.stTabs [data-baseweb="tab-border"] { background-color: #E5E8ED; }

/* Content cards */
.panel { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 14px; padding: 1.1rem 1.2rem; box-shadow: 0 2px 8px rgba(16,30,56,0.04); margin-bottom: 1rem; }
.panel-title { font-size: 0.95rem; font-weight: 600; color: #172033; margin-bottom: 0.15rem; }
.panel-sub { font-size: 0.8rem; color: #7B8492; margin-bottom: 0.9rem; }

/* Flow strip */
.flow-strip { display: flex; gap: 0.5rem; align-items: stretch; flex-wrap: wrap; margin: 0.25rem 0 1rem 0; }
.flow-step { flex: 1; min-width: 140px; background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 12px; padding: 0.85rem 0.9rem; }
.flow-step .k { font-size: 0.67rem; font-weight: 700; color: #7B8492; text-transform: uppercase; letter-spacing: 0.08em; }
.flow-step .v { font-size: 0.92rem; font-weight: 600; color: #172033; margin-top: 0.25rem; }
.flow-step .d { font-size: 0.74rem; color: #7B8492; margin-top: 0.2rem; line-height: 1.4; }
.flow-step.active { border-color: #B9C7DD; background: #F8FAFD; }

/* Summary grid */
.summary-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.75rem; margin: 0.25rem 0 0.5rem 0; }
.summary-item { background: #F7F8FA; border: 1px solid #EBEEF2; border-radius: 10px; padding: 0.8rem 0.9rem; }
.summary-item .label { font-size: 0.7rem; font-weight: 600; color: #7B8492; text-transform: uppercase; letter-spacing: 0.05em; }
.summary-item .value { font-size: 1rem; font-weight: 600; color: #172033; margin-top: 0.25rem; word-break: break-word; }

/* Dataframes */
[data-testid="stDataFrame"] { border: 1px solid #E5E8ED; border-radius: 12px; overflow: hidden; background: #FFFFFF; }

/* Alerts */
div[data-testid="stAlert"] { border-radius: 12px; }

/* Headings */
h2, h3 { color: #172033 !important; font-weight: 650 !important; }
.small-note { color: #7B8492; font-size: 0.82rem; }

/* Investigation card */
.inv-card { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 12px; padding: 1rem 1.1rem; margin-bottom: 0.85rem; }
.inv-title { font-size: 0.96rem; font-weight: 600; color: #172033; margin-bottom: 0.35rem; }
.inv-meta { color: #7B8492; font-size: 0.78rem; margin-top: 0.5rem; }

/* Empty state */
.empty-state { background: #FFFFFF; border: 1px dashed #D7DDE6; border-radius: 14px; padding: 2rem 1.5rem; text-align: center; margin: 1rem 0; }
.empty-state .t { font-size: 1rem; font-weight: 600; color: #172033; }
.empty-state .s { font-size: 0.86rem; color: #7B8492; margin-top: 0.35rem; }

@media (max-width: 900px) {
  .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page-header { flex-direction: column; }
}
@media (max-width: 640px) {
  .summary-grid { grid-template-columns: 1fr; }
  .flow-step { min-width: 100%; }
}
</style>
""",
        unsafe_allow_html=True,
    )


def _render_narrative(narrative: Narrative) -> None:
    """Renders the structured write-up of one LLM investigation.

    Requires:
        - ``narrative`` is an immutable ``Narrative`` value.
    Effects:
        - Writes narrative widgets to the Streamlit page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    st.markdown(f"**Written by {narrative.generated_by}** · confidence: {narrative.confidence.value}")
    st.write(narrative.summary)
    if narrative.fallback_reason:
        st.warning(f"Fallback used: {narrative.fallback_reason}")
    if narrative.causes:
        st.markdown("**Root causes**")
        for cause in narrative.causes:
            st.write(f"- {cause.metric}: {cause.explanation}")
    if narrative.recommended_actions:
        st.markdown("**Recommended actions**")
        for action in narrative.recommended_actions:
            st.write(f"- {action}")
    suggestion = narrative.suggested_rule
    if suggestion is not None:
        verdict = "VALID" if suggestion.valid else "REJECTED"
        st.markdown(f"**Suggested rule ({verdict}, {suggestion.attempts} attempt(s))**")
        st.code(suggestion.text, language="text")
        for issue in suggestion.issues:
            st.write(f"- {issue}")


def _render_rule_suggestion() -> None:
    """Renders the optional plain-English rule suggestion box.

    Requires:
        - Streamlit widgets are available in the current page context.
    Effects:
        - Calls the LLM only when the user submits a non-blank request.
        - Writes the parser/validator verdict to the page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally; configuration and API errors are shown.
    """
    with st.expander("Suggest a rule (optional, needs OPENAI_API_KEY)"):
        request = st.text_input("Plain-English rule request")
        if not st.button("Suggest rule"):
            return
        if not request.strip():
            st.warning("Enter a rule request first.")
            return
        try:
            settings = LLMSettings.from_env()
            suggestion = suggest_rule(request.strip(), OpenAIChatClient(settings))
        except MissingApiKeyError as exc:
            st.warning(str(exc))
            return
        except (LLMError, ValueError) as exc:
            st.error(f"Rule suggestion failed: {exc}")
            return
        verdict = "VALID" if suggestion.valid else "REJECTED"
        st.markdown(f"**{verdict}** ({suggestion.attempts} attempt(s))")
        st.code(suggestion.text, language="text")
        for issue in suggestion.issues:
            st.write(f"- {issue}")


def _render_kpis(data) -> None:
    """Renders top-level KPI metrics.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - Writes KPI widgets to the Streamlit page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    cols = st.columns(5)
    cols[0].metric("Processed", data.processed)
    cols[1].metric("Succeeded", data.succeeded)
    cols[2].metric("Failed", data.failed)
    cols[3].metric("Events", len(data.events))
    cols[4].metric("Investigations", len(data.investigations))


def _events_df(data) -> pd.DataFrame:
    """Builds a tabular view of fired events.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - None.
    Returns:
        - DataFrame with one row per event.
    Raises:
        - Never raises intentionally.
    """
    rows = []
    for event in data.events:
        rows.append(
            {
                "event_id": event.event_id,
                "role": event.role.value,
                "rule": event.rule_name,
                "stream": event.stream.value,
                "record_id": event.record_id,
                "fired_at": event.fired_at.isoformat(),
                "actions": ", ".join(str(action) for action in event.actions),
            }
        )
    return pd.DataFrame(rows)


def _action_results_df(data) -> pd.DataFrame:
    """Builds a tabular view of action results.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - None.
    Returns:
        - DataFrame with one row per recorded action result.
    Raises:
        - Never raises intentionally.
    """
    rows = []
    for result in data.action_results:
        rows.append(
            {
                "event_id": result.event_id,
                "action": str(result.action),
                "status": result.status.value,
                "detail": result.detail,
                "completed_at": result.completed_at.isoformat(),
            }
        )
    return pd.DataFrame(rows)


def _telemetry_df(data) -> pd.DataFrame:
    """Builds a tabular view of telemetry records.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - None.
    Returns:
        - DataFrame with one row per telemetry record.
    Raises:
        - Never raises intentionally.
    """
    rows = []
    for record in data.telemetry_records:
        row = {
            "record_id": record.record_id,
            "stream": record.stream.value,
            "timestamp": record.timestamp.isoformat(),
        }
        for key, value in record.fields.items():
            row[f"field.{key}"] = value
        rows.append(row)
    return pd.DataFrame(rows)


def _failures_df(data) -> pd.DataFrame:
    """Builds a tabular view of failure diagnostics.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - None.
    Returns:
        - DataFrame with one row per failure.
    Raises:
        - Never raises intentionally.
    """
    rows = []
    for failure in data.failures:
        rows.append(
            {
                "category": failure.category.value,
                "worker": failure.worker.value,
                "record_id": failure.record_id,
                "event_id": failure.event_id,
                "action": str(failure.action) if failure.action is not None else "",
                "error_type": failure.error_type,
                "message": failure.message,
            }
        )
    return pd.DataFrame(rows)


def _render_flow_strip() -> None:
    """Renders a visual flow guide for the dashboard tabs.

    Requires:
        - Streamlit is rendering the current page.
    Effects:
        - Writes a flow strip to the page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    st.markdown(
        """
<div class="flow-strip">
  <div class="flow-step active"><div class="k">Step 1</div><div class="v">Simulation</div><div class="d">Choose a scenario and run a fresh batch.</div></div>
  <div class="flow-step"><div class="k">Step 2</div><div class="v">Telemetry</div><div class="d">Review the records that entered the runtime.</div></div>
  <div class="flow-step"><div class="k">Step 3</div><div class="v">Events & Actions</div><div class="d">See which rules fired and what actions ran.</div></div>
  <div class="flow-step"><div class="k">Step 4</div><div class="v">Controls & Investigations</div><div class="d">Inspect business impact and agent findings.</div></div>
  <div class="flow-step"><div class="k">Step 5</div><div class="v">Failures</div><div class="d">Confirm diagnostics when a run is not clean.</div></div>
</div>
""",
        unsafe_allow_html=True,
    )


def _render_tabs(data) -> None:
    """Renders the dashboard detail tabs.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - Writes tabbed content to the Streamlit page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    overview, telemetry, events_actions, controls, investigations, failures = st.tabs(
        ["Overview", "Telemetry", "Events & Actions", "Business Controls", "Investigations", "Failures"]
    )

    with overview:
        st.subheader("Batch summary")
        st.markdown(
            f"""
<div class="summary-grid">
  <div class="summary-item"><div class="label">Scenario</div><div class="value">{data.scenario or FULL_TIMELINE}</div></div>
  <div class="summary-item"><div class="label">Processed</div><div class="value">{data.processed}</div></div>
  <div class="summary-item"><div class="label">Succeeded</div><div class="value">{data.succeeded}</div></div>
  <div class="summary-item"><div class="label">Failed</div><div class="value">{data.failed}</div></div>
  <div class="summary-item"><div class="label">Events</div><div class="value">{len(data.events)}</div></div>
  <div class="summary-item"><div class="label">Investigations</div><div class="value">{len(data.investigations)}</div></div>
</div>
""",
            unsafe_allow_html=True,
        )
        st.subheader("Action results")
        st.dataframe(_action_results_df(data), width="stretch")

    with telemetry:
        st.subheader("Telemetry records")
        st.caption("Input records processed by the runtime for the selected batch.")
        st.dataframe(_telemetry_df(data), width="stretch")

    with events_actions:
        st.subheader("Fired events")
        st.caption("Policy/rule events emitted during the run.")
        st.dataframe(_events_df(data), width="stretch")
        st.subheader("Action results")
        st.caption("Execution outcome for each action triggered by fired events.")
        st.dataframe(_action_results_df(data), width="stretch")

    with controls:
        st.subheader("Held payments")
        st.write(list(data.held_payments))
        st.subheader("Purchase orders")
        st.dataframe(
            pd.DataFrame(
                [
                    {"po_id": po.po_id, "sku": po.sku, "quantity": po.quantity, "event_id": po.event_id}
                    for po in data.purchase_orders
                ]
            ),
            width="stretch",
        )
        st.subheader("Suspended processes")
        st.write(list(data.suspended_processes))
        st.subheader("Quarantined records")
        st.write(list(data.quarantined_records))
        st.subheader("Escalations")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "start": e.start,
                        "amount": e.amount,
                        "approver": e.approver,
                        "path": " -> ".join(e.path),
                    }
                    for e in data.escalations
                ]
            ),
            width="stretch",
        )
        st.subheader("Notifications")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "event_id": n.event_id,
                        "verb": n.verb.value,
                        "severity": n.severity.value if n.severity else "",
                        "channel": n.channel,
                        "message": n.message,
                    }
                    for n in data.notifications
                ]
            ),
            width="stretch",
        )

    with investigations:
        st.subheader("Investigation reports")
        st.caption("Agent findings, root causes, and optional LLM narrative for investigation actions.")
        if not data.investigations:
            st.info("No investigations were produced for this batch.")
        for report in data.investigations:
            st.markdown(
                f'<div class="inv-card"><div class="inv-title">{report.event_id} - {report.rule_name} on {report.subject}</div>',
                unsafe_allow_html=True,
            )
            if report.narrative is not None:
                _render_narrative(report.narrative)
            else:
                st.write(report.summary)
            st.markdown(
                f'<div class="inv-meta">Root causes: {", ".join(report.root_causes) if report.root_causes else "(none)"} | '
                f"Rounds: {report.rounds_used} | Wrapped up: {report.wrapped_up}</div></div>",
                unsafe_allow_html=True,
            )
            for chart_path in report.charts:
                path = Path(chart_path)
                if path.exists():
                    st.image(str(path), caption=path.name, width="content")
                else:
                    st.warning(f"Chart file not found: {chart_path}")
        _render_rule_suggestion()

    with failures:
        st.subheader("Failures")
        if data.failed > 0 or data.failures:
            st.error(f"Batch completed with {data.failed} failed record(s). Diagnostics are shown below.")
            st.dataframe(_failures_df(data), width="stretch")
        else:
            st.success("No failures recorded.")


def main() -> None:
    """Renders the read-only Ledgerwise dashboard.

    Requires:
        - Streamlit is installed and the dashboard service is importable.
    Effects:
        - Reads/writes only ``selected_scenario`` and ``last_data`` in session state.
        - May run a simulation batch when the user clicks the run button.
    Returns:
        - ``None``.
    Raises:
        - Propagates unexpected exceptions from Streamlit/runtime execution.
    """
    st.set_page_config(page_title="Ledgerwise Dashboard", layout="wide")
    _inject_css()

    options = _scenario_options()
    if "selected_scenario" not in st.session_state:
        st.session_state["selected_scenario"] = options[0]
    if "last_data" not in st.session_state:
        st.session_state["last_data"] = None

    with st.sidebar:
        st.markdown(
            """
<div class="sidebar-brand">
  <div class="name">Ledgerwise</div>
  <div class="tag">Financial Workflow Console</div>
</div>
""",
            unsafe_allow_html=True,
        )
        st.header("Simulation")
        st.markdown('<div class="sidebar-section">Scenario</div>', unsafe_allow_html=True)
        st.session_state["selected_scenario"] = st.selectbox(
            "Scenario",
            options=options,
            index=options.index(st.session_state["selected_scenario"]) if st.session_state["selected_scenario"] in options else 0,
            label_visibility="collapsed",
        )
        st.markdown('<div class="sidebar-section">Investigator</div>', unsafe_allow_html=True)
        investigator_mode = st.radio("Investigator", (OFFLINE_INVESTIGATOR, LLM_INVESTIGATOR), label_visibility="collapsed")
        run_clicked = st.button("Run simulation", type="primary")
        st.caption("No simulation runs automatically on initial load.")

    # Main header
    data = st.session_state["last_data"]
    status_dot = "amber"
    status_text = "Ready to run"
    if data is not None:
        status_dot = "red" if data.failed > 0 else "green"
        status_text = "Attention needed" if data.failed > 0 else "Batch healthy"
    st.markdown(
        f"""
<div class="page-header">
  <div>
    <div class="page-title">Ledgerwise Dashboard</div>
    <div class="page-subtitle">Read-only Stage 4B dashboard. Runs a fresh runtime per simulation and stores only detached results.</div>
  </div>
  <div class="status-pill"><span class="dot {status_dot}"></span>{status_text}</div>
</div>
""",
        unsafe_allow_html=True,
    )

    _render_flow_strip()

    if run_clicked:
        scenario = _selected_scenario(st.session_state["selected_scenario"])
        try:
            model = _investigator_model(investigator_mode)
        except MissingApiKeyError as exc:
            st.sidebar.warning(f"{exc}; running with the offline planner.")
            model = None
        with st.spinner("Running simulation..."):
            st.session_state["last_data"] = run_dashboard_batch(scenario, model=model)
        data = st.session_state["last_data"]
        # refresh header status on next natural render; data is set

    data = st.session_state["last_data"]
    if data is None:
        st.markdown(
            """
<div class="empty-state">
  <div class="t">No simulation run yet</div>
  <div class="s">Select a scenario and click 'Run simulation' to view results.</div>
</div>
""",
            unsafe_allow_html=True,
        )
        # Keep the exact text available for clarity/accessibility; visual card is primary.
        st.info("Select a scenario and click 'Run simulation' to view results.")
        return

    _render_kpis(data)
    _render_tabs(data)


if __name__ == "__main__":
    main()
