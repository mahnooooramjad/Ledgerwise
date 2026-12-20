"""Read-only Streamlit dashboard for Ledgerwise Stage 4B.

The UI stores only the selected scenario and the last detached DashboardData in
``st.session_state``. It never stores a runtime, worker, queue, or ledger.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC
from html import escape
from pathlib import Path

import threading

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
from ledgerwise.dashboard.monitor import StreamMonitor
from ledgerwise.dashboard.service import run_dashboard_batch
from ledgerwise.streaming.simulator import SCENARIOS
from ledgerwise.streaming.source import CsvSource, SqliteSource

FULL_TIMELINE = "Full timeline (all 14 scenarios)"
OFFLINE_INVESTIGATOR = "Offline planner"
LLM_INVESTIGATOR = "LLM (needs OPENAI_API_KEY)"
STREAM_ORDER = ("sales", "inventory", "payments", "approvals", "returns", "customers")
SIMULATED_SOURCE = "Simulated batch"
CSV_SOURCE = "External CSV"
DATABASE_SOURCE = "External database"
REFRESH_INTERVAL = "2s"
MONITOR_INTERVAL = 2.0
_MONITORS_LOCK = threading.Lock()
_MONITORS: dict[tuple[str, ...], StreamMonitor] = {}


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


def _get_monitor(source_choice: str, csv_path: str, db_path: str, table: str, investigator_mode: str):
    """Returns the shared monitor for the selected external source.

    Requires:
        - ``source_choice`` is ``CSV_SOURCE`` or ``DATABASE_SOURCE``.
        - Path and table strings are non-empty.
        - ``investigator_mode`` is one of the sidebar's investigator options.
    Effects:
        - Stops monitors for other source configurations.
        - Creates and caches a monitor for this configuration once.
    Returns:
        - A ``StreamMonitor``; never a runtime or worker.
    Raises:
        - OSError/sqlite3.Error/ValueError for an unusable source path.
    """
    if source_choice == CSV_SOURCE:
        path = Path(csv_path).expanduser().resolve()
        key = (CSV_SOURCE, str(path), "", investigator_mode)
        factory = lambda: StreamMonitor(
            CsvSource(path), interval=MONITOR_INTERVAL, model=_investigator_model(investigator_mode)
        )
    elif source_choice == DATABASE_SOURCE:
        path = Path(db_path).expanduser().resolve()
        key = (DATABASE_SOURCE, str(path), table, investigator_mode)
        factory = lambda: StreamMonitor(
            SqliteSource(path, table),
            interval=MONITOR_INTERVAL,
            model=_investigator_model(investigator_mode),
        )
    else:
        raise ValueError(f"not an external source: {source_choice}")

    with _MONITORS_LOCK:
        for old_key, old_monitor in list(_MONITORS.items()):
            if old_key != key:
                old_monitor.stop()
                del _MONITORS[old_key]
        monitor = _MONITORS.get(key)
        if monitor is None:
            monitor = factory()
            _MONITORS[key] = monitor
        return monitor


def _last_run_label(data) -> str:
    """Builds the header timestamp from the current detached batch.

    Requires:
        - ``data`` is None or a ``DashboardData`` instance.
    Effects:
        - None.
    Returns:
        - A monospace-ready ``LAST RUN ...`` string, or ``NO BATCH RUN``.
    Raises:
        - Never raises intentionally.
    """
    if data is None:
        return "NO BATCH RUN"
    stamps = [
        value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        for value in [*[event.fired_at for event in data.events], *[record.timestamp for record in data.telemetry_records]]
    ]
    if not stamps:
        return "NO BATCH RUN"
    latest = max(stamps).astimezone(UTC)
    return f"LAST RUN {latest:%Y-%m-%d %H:%M UTC}"


def _render_sidebar_nav() -> None:
    """Renders the stationary navigation card list in the sidebar.

    Requires:
        - Streamlit is rendering the current sidebar.
    Effects:
        - Writes navigation markup to the sidebar.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    icons = {
        "Overview": '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"/>',
        "Telemetry": '<path d="M3 12h3l2-6 4 12 3-8 2 2h4"/>',
        "Events &amp; Actions": '<path d="M13 2 5 14h6l-1 8 8-12h-6z"/>',
        "Business Controls": '<path d="M12 3 5 6v5c0 4.5 3 8 7 10 4-2 7-5.5 7-10V6z"/><path d="m9 12 2 2 4-4"/>',
        "Investigations": '<circle cx="11" cy="11" r="6"/><path d="m16 16 5 5"/>',
        "Failures": '<path d="M12 4 3 20h18z"/><path d="M12 10v5M12 17h.01"/>',
    }
    items = []
    for index, (label, icon) in enumerate(icons.items()):
        active = " active" if index == 0 else ""
        items.append(
            f'<div class="nav-item{active}"><svg viewBox="0 0 24 24" aria-hidden="true">{icon}</svg><span>{label}</span></div>'
        )
    st.markdown(f'<div class="sidebar-nav">{"".join(items)}</div>', unsafe_allow_html=True)


def _render_chart(data) -> None:
    """Renders the telemetry-volume bar panel from real batch records.

    Requires:
        - ``data`` is a ``DashboardData`` instance.
    Effects:
        - Writes a bar-chart panel to the Streamlit page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    counts = Counter(str(record.stream.value) for record in data.telemetry_records)
    values = [counts.get(stream, 0) for stream in STREAM_ORDER]
    maximum = max(values, default=0) or 1
    columns = []
    for index, (stream, value) in enumerate(zip(STREAM_ORDER, values)):
        height = max(6, round(value / maximum * 100))
        label = escape(stream.upper())
        columns.append(
            '<div class="bar-column">'
            f'<div class="bar-track" title="{label}: {value}">'
            f'<div class="lw-bar bar-{index}" style="height:{height}%"></div></div>'
            f'<div class="bar-label">{label[:4]}</div></div>'
        )
    timeframe = escape(data.scenario or FULL_TIMELINE)
    st.markdown(
        '<div class="chart-panel">'
        '<div class="chart-head"><div class="chart-title">Telemetry volume</div>'
        f'<div class="chart-time">{timeframe}</div></div>'
        f'<div class="bar-chart">{"".join(columns)}</div></div>',
        unsafe_allow_html=True,
    )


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
@import url('https://fonts.googleapis.com/css2?family=DotGothic16&family=IBM+Plex+Mono:wght@400;500;600&family=Inter:wght@400;500;600&display=swap');
html, body, [class*="css"] { font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }
.stApp { background: #F7F8FA; height: auto !important; min-height: 100vh; overflow: visible !important; }
/* Streamlit's header is absolutely positioned (~60px); clear it so the heading is never covered. */
.block-container { padding-top: 4.75rem; padding-bottom: 3rem; max-width: 1600px; }

/* Scroll the document itself so embedded/narrow browsers never trap the wheel. */
[data-testid="stAppViewContainer"] { height: auto !important; min-height: 100vh; overflow: visible !important; }
[data-testid="stMain"] { height: auto !important; overflow: visible !important; }

/* Sidebar: Streamlit owns the width so collapsed/expanded layouts stay aligned. */
section[data-testid="stSidebar"] {
  position: sticky; top: 0; height: 100vh; overflow-y: auto;
  background: #F1F3F7; border-right: 1px solid #E5E8ED;
}
section[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding: 1.4rem 1rem; }
section[data-testid="stSidebar"] * { color: #172033; }
section[data-testid="stSidebar"] .stCaption,
section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] * { color: #9299A4 !important; font-size: 11px; }
section[data-testid="stSidebar"] label,
section[data-testid="stSidebar"] .stRadio label p { color: #7B8492 !important; font-size: 13px; }
section[data-testid="stSidebar"] [data-baseweb="select"] > div {
  background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 4px; min-height: 38px;
}
section[data-testid="stSidebar"] [data-baseweb="select"] span { color: #172033 !important; font-size: 13px; }
section[data-testid="stSidebar"] .stButton > button {
  background: #101E38; color: #FFFFFF; border: none; border-radius: 4px;
  font-weight: 500; font-size: 13px; letter-spacing: 0.02em; padding: 0.7rem 1rem; width: 100%;
  box-shadow: none;
}
section[data-testid="stSidebar"] .stButton > button:hover { background: #172A48; color: #FFFFFF; }
section[data-testid="stSidebar"] hr { border-color: #E5E8ED; }

.sidebar-brand { display: flex; align-items: center; gap: 10px; padding: 0 0 1rem 0; margin-bottom: 0.8rem; border-bottom: 1px solid #E5E8ED; min-width: 0; }
.brand-mark { display: flex; align-items: flex-end; gap: 3px; height: 18px; }
.brand-mark span { width: 4px; background: #101E38; border-radius: 1px; display: block; }
.brand-mark span:nth-child(1) { height: 7px; }
.brand-mark span:nth-child(2) { height: 12px; }
.brand-mark span:nth-child(3) { height: 18px; }
.sidebar-brand .name { font-size: 15px; font-weight: 600; color: #101E38; letter-spacing: 0.16em; text-transform: uppercase; white-space: nowrap; }
.sidebar-brand .tag { font-size: 10px; color: #9299A4; margin-top: 2px; text-transform: uppercase; letter-spacing: 0.12em; white-space: nowrap; }
.sidebar-section { font-size: 10px; font-weight: 600; color: #9299A4 !important; text-transform: uppercase; letter-spacing: 0.12em; margin: 1rem 0 0.45rem 0; }

.sidebar-nav { display: flex; flex-direction: column; gap: 4px; margin-bottom: 1.1rem; }
.nav-item { display: flex; align-items: center; gap: 10px; height: 38px; padding: 0 11px; border: 1px solid transparent; border-radius: 4px; font-size: 13px; font-weight: 500; color: #7B8492; }
.nav-item.active { background: #FFFFFF; border-color: #E5E8ED; color: #172033; }
.nav-item svg { width: 16px; height: 16px; flex: 0 0 16px; fill: none; stroke: #7B8492; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
.nav-item.active svg { stroke: #172033; }

/* Header */
.page-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 0.75rem 1rem; margin-bottom: 1.1rem; }
.page-header > div:first-child { min-width: 0; flex: 1 1 320px; }
.page-title { font-size: 26px; font-weight: 500; color: #172033; margin: 0; line-height: 1.25; letter-spacing: -0.01em; overflow-wrap: anywhere; }
.page-subtitle { color: #9299A4; font-size: 11px; margin-top: 0.45rem; font-family: 'IBM Plex Mono', monospace; letter-spacing: 0.06em; text-transform: uppercase; line-height: 1.6; overflow-wrap: anywhere; }
.live-pill { display: inline-flex; align-items: center; gap: 0.45rem; padding: 6px 10px; border-radius: 3px; font-family: 'IBM Plex Mono', monospace; font-size: 11px; font-weight: 600; letter-spacing: 0.14em; border: 1px solid #D7E8DF; background: #EAF4EF; color: #438B73; white-space: nowrap; flex-shrink: 0; }
.live-dot { width: 6px; height: 6px; border-radius: 50%; background: #438B73; display: inline-block; }

/* KPI cards */
[data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 4px; padding: 16px 18px; box-shadow: none; }
[data-testid="stMetric"] label { color: #9299A4 !important; font-size: 14px !important; font-weight: 500 !important; text-transform: uppercase; letter-spacing: 0.09em; }
[data-testid="stMetric"] [data-testid="stMetricValue"] {
  font-family: 'DotGothic16', 'Courier New', monospace !important; color: #172A48;
  font-size: 38px; font-weight: 400; line-height: 1.1; letter-spacing: 0.02em;
}
[data-testid="stMetric"] [data-testid="stMetricDelta"] {
  font-family: 'IBM Plex Mono', monospace !important; color: #438B73 !important;
  font-size: 11px; letter-spacing: 0.05em; text-transform: uppercase; white-space: nowrap;
}

/* Chart panel */
.chart-panel { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 4px; padding: 18px 20px 14px; margin: 0 0 18px 0; }
.chart-head { display: flex; justify-content: space-between; align-items: center; gap: 1rem; margin-bottom: 16px; }
.chart-title { font-size: 12px; font-weight: 600; color: #9299A4; text-transform: uppercase; letter-spacing: 0.12em; }
.chart-time { font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: #9299A4; letter-spacing: 0.05em; text-align: right; }
.bar-chart { height: 168px; display: flex; align-items: flex-end; gap: 22px; padding: 0 6px; }
.bar-column { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%; gap: 8px; }
.bar-track { width: 100%; max-width: 46px; height: 100%; display: flex; align-items: flex-end; }
.lw-bar { width: 100%; border-radius: 3px 3px 0 0; background: linear-gradient(180deg, var(--bar-top), var(--bar-bottom)); }
.bar-0 { --bar-top: #E8EAEE; --bar-bottom: #D9DDE2; }
.bar-1 { --bar-top: #CFD4DB; --bar-bottom: #B1B8C2; }
.bar-2 { --bar-top: #B7BFC9; --bar-bottom: #9AA4B1; }
.bar-3 { --bar-top: #9AA4B1; --bar-bottom: #8993A2; }
.bar-4 { --bar-top: #566A87; --bar-bottom: #405875; }
.bar-5 { --bar-top: #2B3F5E; --bar-bottom: #172A48; }
.bar-label { font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: #9299A4; text-transform: uppercase; letter-spacing: 0.08em; }

/* Tabs */
.stTabs [data-baseweb="tab-list"] { gap: 0.25rem; background: transparent; border-bottom: 1px solid #E5E8ED; padding-bottom: 0; }
.stTabs [data-baseweb="tab"] { height: 2.7rem; padding: 0 0.9rem; color: #7B8492; font-weight: 500; font-size: 13px; border-radius: 4px 4px 0 0; }
.stTabs [aria-selected="true"] { color: #101E38 !important; font-weight: 600; background: #FFFFFF; border-bottom: 2px solid #101E38; }
.stTabs [data-baseweb="tab-highlight"] { display: none; }
.stTabs [data-baseweb="tab-border"] { background-color: #E5E8ED; }

/* Content cards */
.panel { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 4px; padding: 1rem 1.1rem; margin-bottom: 1rem; }

/* Summary grid */
.summary-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.75rem; margin: 0.25rem 0 0.5rem 0; }
.summary-item { background: #F7F8FA; border: 1px solid #EBEEF2; border-radius: 4px; padding: 0.75rem 0.85rem; }
.summary-item .label { font-size: 10px; font-weight: 600; color: #9299A4; text-transform: uppercase; letter-spacing: 0.1em; }
.summary-item .value { font-size: 13px; font-weight: 500; color: #172033; margin-top: 0.25rem; word-break: break-word; font-family: 'IBM Plex Mono', monospace; }

/* Dataframes / alerts / headings */
[data-testid="stDataFrame"] { border: 1px solid #E5E8ED; border-radius: 4px; overflow: hidden; background: #FFFFFF; }
div[data-testid="stAlert"] { border-radius: 4px; }
h2, h3 { color: #172033 !important; font-weight: 500 !important; }
.small-note { color: #9299A4; font-size: 11px; font-family: 'IBM Plex Mono', monospace; }

/* Investigation card */
.inv-card { background: #FFFFFF; border: 1px solid #E5E8ED; border-radius: 4px; padding: 0.9rem 1rem; margin-bottom: 0.8rem; }
.inv-title { font-size: 14px; font-weight: 600; color: #172033; margin-bottom: 0.35rem; }
.inv-meta { color: #9299A4; font-size: 11px; font-family: 'IBM Plex Mono', monospace; margin-top: 0.5rem; }

/* Empty state */
.empty-state { background: #FFFFFF; border: 1px dashed #D7DDE6; border-radius: 4px; padding: 2rem 1.5rem; text-align: center; margin: 1rem 0; }
.empty-state .t { font-size: 14px; font-weight: 500; color: #172033; }
.empty-state .s { font-size: 12px; color: #9299A4; margin-top: 0.35rem; }

@media (max-width: 900px) {
  .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page-header { flex-direction: column; }
  .bar-chart { gap: 10px; }
}
@media (max-width: 640px) {
  .summary-grid { grid-template-columns: 1fr; }
  .bar-chart { gap: 6px; }
  .bar-label { font-size: 8px; }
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
    success_rate = (data.succeeded / data.processed * 100) if data.processed else 0.0
    cols = st.columns(5)
    cols[0].metric("Processed", data.processed, f"{data.processed} RECORDS", delta_color="off")
    cols[1].metric("Succeeded", data.succeeded, f"{success_rate:.1f}% CLEAN", delta_color="off")
    cols[2].metric("Failed", data.failed, f"{data.failed} EXCEPTIONS", delta_color="off")
    cols[3].metric("Events", len(data.events), f"{len(data.events)} TRIGGERS", delta_color="off")
    cols[4].metric("Investigations", len(data.investigations), f"{len(data.investigations)} REPORTS", delta_color="off")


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


def _render_alerts(monitor) -> None:
    """Renders newly published alerts and source diagnostics.

    Requires:
        - ``monitor`` is a ``StreamMonitor`` or ``None``.
    Effects:
        - Writes an alert table to the current Streamlit page.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally.
    """
    if monitor is None:
        return
    alerts = monitor.alerts(limit=12)
    errors = monitor.errors()
    if not alerts and not errors:
        return

    st.subheader("Active alerts")
    rows = [
        {
            "at": alert.at.astimezone(UTC).isoformat(),
            "severity": alert.severity,
            "kind": alert.kind,
            "title": alert.title,
            "detail": alert.detail,
        }
        for alert in alerts
    ]
    for message in errors:
        rows.append(
            {
                "at": "",
                "severity": "error",
                "kind": "source",
                "title": "SOURCE DIAGNOSTIC",
                "detail": message,
            }
        )
    st.dataframe(pd.DataFrame(rows), width="stretch")


@st.fragment(run_every=REFRESH_INTERVAL)
def _render_results(source_choice: str, scenario, model, monitor) -> None:
    """Refreshes detached data and renders the read-only results view.

    Requires:
        - ``source_choice`` is one of the sidebar data-source options.
        - ``scenario`` is None or a valid scenario name.
        - ``model`` is None or an ``InvestigatorModel``.
        - ``monitor`` is a ``StreamMonitor`` for external modes, else ``None``.
    Effects:
        - Reads ``st.session_state['last_data']`` in simulated mode; replaces
          it only after a fresh external poll.
        - Writes KPIs, charts, alerts and the six detail tabs.
    Returns:
        - ``None``.
    Raises:
        - Never raises intentionally; source errors are published as alerts.
    """
    if monitor is not None:
        monitor.start()
        data = monitor.latest()
        if data is None:
            monitor.poll_once()
            data = monitor.latest()
    else:
        data = st.session_state["last_data"]

    if data is None:
        if monitor is None:
            st.info("Select a scenario and click 'Run simulation' to view results.")
        else:
            st.info(f"Waiting for the first external record from {source_choice}...")
        return

    st.session_state["last_data"] = data
    _render_alerts(monitor)
    _render_kpis(data)
    _render_chart(data)
    _render_tabs(data)


def main() -> None:
    """Renders the read-only Ledgerwise dashboard.

    Requires:
        - Streamlit is installed and the dashboard service is importable.
    Effects:
        - Reads/writes only ``selected_scenario`` and ``last_data`` in session state.
        - May run a simulation batch or start a service-owned source monitor.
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
  <div class="brand-mark"><span></span><span></span><span></span></div>
  <div><div class="name">Ledgerwise</div><div class="tag">Financial Workflow Console</div></div>
</div>
""",
            unsafe_allow_html=True,
        )
        _render_sidebar_nav()
        st.header("Simulation")
        st.markdown('<div class="sidebar-section">Data source</div>', unsafe_allow_html=True)
        source_choice = st.radio(
            "Data source",
            (SIMULATED_SOURCE, CSV_SOURCE, DATABASE_SOURCE),
            label_visibility="collapsed",
        )
        csv_path = ""
        db_path = ""
        table = "records"
        if source_choice == CSV_SOURCE:
            csv_path = st.text_input("CSV file", value="data/records.csv")
        elif source_choice == DATABASE_SOURCE:
            db_path = st.text_input("SQLite database", value="data/records.db")
            table = st.text_input("Table", value="records")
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
        st.caption("Auto refresh is on. 'Run simulation' forces a fresh batch or an immediate source poll.")

    try:
        model = _investigator_model(investigator_mode)
    except MissingApiKeyError as exc:
        st.sidebar.warning(f"{exc}; running with the offline planner.")
        model = None

    monitor = None
    if source_choice != SIMULATED_SOURCE:
        try:
            monitor = _get_monitor(source_choice, csv_path, db_path, table, investigator_mode)
        except Exception as exc:
            st.sidebar.error(f"External source unavailable: {exc}")
            source_choice = SIMULATED_SOURCE

    if run_clicked:
        if monitor is not None:
            try:
                monitor.poll_once()
            except Exception as exc:
                st.sidebar.error(f"Source poll failed: {exc}")
        else:
            scenario = _selected_scenario(st.session_state["selected_scenario"])
            with st.spinner("Running simulation..."):
                st.session_state["last_data"] = run_dashboard_batch(scenario, model=model)

    # Main header
    data = st.session_state["last_data"]
    last_run = _last_run_label(data)
    source_status = source_choice if monitor is None else f"{source_choice} - polling"
    st.markdown(
        f"""
<div class="page-header">
  <div>
    <div class="page-title">Ledgerwise Dashboard</div>
    <div class="page-subtitle">Read-only Stage 4B dashboard. Runs a fresh runtime per simulation and stores only detached results. <span class="chart-time">{source_status} | {last_run}</span></div>
  </div>
  <div class="live-pill"><span class="live-dot"></span>LIVE</div>
</div>
""",
        unsafe_allow_html=True,
    )

    scenario = _selected_scenario(st.session_state["selected_scenario"])
    _render_results(source_choice, scenario, model, monitor)


if __name__ == "__main__":
    main()
