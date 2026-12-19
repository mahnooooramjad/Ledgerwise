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
        st.write(
            {
                "scenario": data.scenario or FULL_TIMELINE,
                "processed": data.processed,
                "succeeded": data.succeeded,
                "failed": data.failed,
                "events": len(data.events),
                "investigations": len(data.investigations),
            }
        )
        st.subheader("Action results")
        st.dataframe(_action_results_df(data), use_container_width=True)

    with telemetry:
        st.subheader("Telemetry records")
        st.dataframe(_telemetry_df(data), use_container_width=True)

    with events_actions:
        st.subheader("Fired events")
        st.dataframe(_events_df(data), use_container_width=True)
        st.subheader("Action results")
        st.dataframe(_action_results_df(data), use_container_width=True)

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
            use_container_width=True,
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
            use_container_width=True,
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
            use_container_width=True,
        )

    with investigations:
        st.subheader("Investigation reports")
        if not data.investigations:
            st.info("No investigations were produced for this batch.")
        for report in data.investigations:
            st.markdown(f"**{report.event_id}** - {report.rule_name} on {report.subject}")
            if report.narrative is not None:
                _render_narrative(report.narrative)
            else:
                st.write(report.summary)
            st.caption(
                f"Root causes: {', '.join(report.root_causes) if report.root_causes else '(none)'} | "
                f"Rounds: {report.rounds_used} | Wrapped up: {report.wrapped_up}"
            )
            for chart_path in report.charts:
                path = Path(chart_path)
                if path.exists():
                    st.image(str(path), caption=path.name, use_container_width=False)
                else:
                    st.warning(f"Chart file not found: {chart_path}")
        _render_rule_suggestion()

    with failures:
        st.subheader("Failures")
        if data.failed > 0 or data.failures:
            st.error(f"Batch completed with {data.failed} failed record(s). Diagnostics are shown below.")
            st.dataframe(_failures_df(data), use_container_width=True)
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
    st.title("Ledgerwise Dashboard")
    st.caption("Read-only Stage 4B dashboard. Runs a fresh runtime per simulation and stores only detached results.")

    options = _scenario_options()
    if "selected_scenario" not in st.session_state:
        st.session_state["selected_scenario"] = options[0]
    if "last_data" not in st.session_state:
        st.session_state["last_data"] = None

    with st.sidebar:
        st.header("Simulation")
        st.session_state["selected_scenario"] = st.selectbox(
            "Scenario",
            options=options,
            index=options.index(st.session_state["selected_scenario"]) if st.session_state["selected_scenario"] in options else 0,
        )
        investigator_mode = st.radio("Investigator", (OFFLINE_INVESTIGATOR, LLM_INVESTIGATOR))
        run_clicked = st.button("Run simulation", type="primary")
        st.caption("No simulation runs automatically on initial load.")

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
    if data is None:
        st.info("Select a scenario and click 'Run simulation' to view results.")
        return

    _render_kpis(data)
    _render_tabs(data)


if __name__ == "__main__":
    main()
