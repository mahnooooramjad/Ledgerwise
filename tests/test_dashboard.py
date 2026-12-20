"""Real-runtime partition tests for the Stage 4B dashboard model and service.

Testing strategy (equivalence partitions)
-----------------------------------------
Batch scope:
- full timeline: 89 records, 14 fired events, processed==succeeded==89, failed==0,
  all 5 control types, notifications, and investigations present.
- single scenario: "revenue_drop" runs only that scenario and produces a small,
  valid, detached batch.
- invalid scenario: rejected before runtime execution (no RuntimeProcessingError,
  no ledger ownership side effect).

Re-run / isolation:
- calling run_dashboard_batch twice returns independent detached DashboardData
  objects and does not raise LedgerOwnershipError.

Failure path (controlled, no mocks of runtime):
- a failing OfflineBackend subclass causes RuntimeProcessingError inside the
  service; service catches it and returns partial DashboardData with failed > 0
  and worker/action diagnostics preserved.

Immutability / detachment:
- DashboardData is frozen; collections are tuples; no live runtime/ledger/thread
  references are retained; ledgerwise.dashboard.service does not import streamlit.

External monitor:
- a CSV source is polled incrementally through the real runtime, publishes a
  detached DTO and derives alerts from existing notifications/failures;
- a conflicting duplicate ID is still reported as an INGESTION failure.

Simulated refresh:
- a simulated batch is created only by clicking 'Run simulation'; fragment
  refreshes reuse the saved detached DTO instead of running the runtime again.

RuntimeError partition:
- a runtime-level failure is contained by the service instead of escaping, and
  partial results stay detached; the monitor records start failures and still
  publishes a DTO.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ledgerwise.agents.base_worker import FailureCategory, WorkerFailure
from ledgerwise.agents.investigator_agent import OfflineBackend, PlannerModel
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import AuditEvent, Role
from ledgerwise.dashboard.monitor import StreamMonitor
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.runtime import LedgerOwnershipError, LedgerwiseRuntime
from ledgerwise.streaming.simulator import SCENARIOS, StreamSimulator
from ledgerwise.streaming.source import CsvSource

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


def _service():
    return importlib.import_module("ledgerwise.dashboard.service")


def _model():
    return importlib.import_module("ledgerwise.dashboard.model")


class FailingQueryBackend(OfflineBackend):
    """Controlled backend that forces investigator execution failure.

    Requires: out_dir is a valid path.
    Effects: inherits seeded read-only data but makes query_sql raise RuntimeError.
    Returns: a backend that causes action execution failures (not caught as tool error).
    Raises: RuntimeError on query_sql.
    """

    def query_sql(self, sql: str):
        raise RuntimeError("forced backend failure for dashboard failure-path test")


def _assert_no_live_runtime_refs(data) -> None:
    stack = [data]
    seen: set[int] = set()
    while stack:
        obj = stack.pop()
        oid = id(obj)
        if oid in seen:
            continue
        seen.add(oid)
        assert not isinstance(obj, (LedgerwiseRuntime, LedgerState, WindowStore, threading.Thread))
        if dataclasses.is_dataclass(obj):
            stack.extend(getattr(obj, f.name) for f in dataclasses.fields(obj))
        elif isinstance(obj, tuple):
            stack.extend(obj)
        elif isinstance(obj, dict):
            stack.extend(obj.keys())
            stack.extend(obj.values())


def test_full_timeline_returns_detached_dashboard_data() -> None:
    service = _service()
    DashboardData = _model().DashboardData

    data = service.run_dashboard_batch()

    assert isinstance(data, DashboardData)
    assert dataclasses.is_dataclass(data) and data.__dataclass_params__.frozen
    assert data.scenario is None
    assert data.processed == 89
    assert data.succeeded == 89
    assert data.failed == 0
    assert len(data.events) == 14
    assert len(data.investigations) >= 1
    assert isinstance(data.events, tuple)
    assert isinstance(data.telemetry_records, tuple)
    assert len(data.telemetry_records) == 89
    assert all(isinstance(event, AuditEvent) for event in data.events)

    # All 5 control types exercised by simulator timeline.
    assert len(data.held_payments) > 0
    assert len(data.purchase_orders) > 0
    assert len(data.suspended_processes) > 0
    assert len(data.quarantined_records) > 0
    assert len(data.escalations) > 0
    assert len(data.notifications) > 0
    assert len(data.failures) == 0

    _assert_no_live_runtime_refs(data)


def test_single_scenario_revenue_drop_is_small_and_detached() -> None:
    service = _service()
    data = service.run_dashboard_batch("revenue_drop")

    assert data.scenario == "revenue_drop"
    assert data.processed == len(StreamSimulator(START).scenario("revenue_drop"))
    assert data.processed > 0
    assert data.processed < 89
    assert data.succeeded == data.processed
    assert data.failed == 0
    assert isinstance(data.events, tuple)
    assert isinstance(data.telemetry_records, tuple)
    assert len(data.telemetry_records) == data.processed
    _assert_no_live_runtime_refs(data)


def test_invalid_scenario_rejected_before_runtime_execution() -> None:
    service = _service()
    before = len(StreamSimulator(START).records())
    with pytest.raises(KeyError):
        service.run_dashboard_batch("not_a_real_scenario")
    # rejection happens before runtime run; simulator definition remains intact
    assert len(StreamSimulator(START).records()) == before


def test_rerun_safe_returns_independent_detached_results() -> None:
    service = _service()
    first = service.run_dashboard_batch("revenue_drop")
    second = service.run_dashboard_batch("revenue_drop")  # must not raise LedgerOwnershipError

    assert first is not second
    assert first.processed == second.processed == len(StreamSimulator(START).scenario("revenue_drop"))
    assert first.succeeded == second.succeeded
    assert first.failed == second.failed == 0
    assert [(e.rule_name, e.record_id, e.role.value) for e in first.events] == [
        (e.rule_name, e.record_id, e.role.value) for e in second.events
    ]
    assert [r.record_id for r in first.telemetry_records] == [r.record_id for r in second.telemetry_records]
    _assert_no_live_runtime_refs(first)
    _assert_no_live_runtime_refs(second)


def test_service_accepts_an_explicit_investigator_model() -> None:
    service = _service()

    data = service.run_dashboard_batch("revenue_drop", model=PlannerModel())

    assert data.scenario == "revenue_drop"
    assert data.failed == 0
    assert len(data.investigations) >= 1
    _assert_no_live_runtime_refs(data)


def test_failure_path_preserves_partial_results_and_diagnostics(tmp_path: Path) -> None:
    service = _service()
    backend = FailingQueryBackend(out_dir=tmp_path / "charts")

    data = service.run_dashboard_batch(backend=backend)

    assert data.failed > 0
    assert data.processed == 89
    assert data.succeeded < data.processed
    assert isinstance(data.failures, tuple)
    assert len(data.failures) > 0
    # partial results preserved
    assert len(data.telemetry_records) == 89
    assert isinstance(data.events, tuple)
    # diagnostic details include worker/record/action context
    assert any(f.record_id for f in data.failures)
    assert any(f.error_type for f in data.failures)
    _assert_no_live_runtime_refs(data)


def test_service_contains_runtime_error_and_preserves_partial_results(monkeypatch) -> None:
    service = _service()
    original_run = service.LedgerwiseRuntime.run

    def interrupted_run(self, records):
        original_run(self, records)
        raise RuntimeError("forced runtime-level failure")

    monkeypatch.setattr(service.LedgerwiseRuntime, "run", interrupted_run)

    data = service.run_dashboard_batch("revenue_drop")

    assert data.scenario == "revenue_drop"
    assert data.processed > 0
    assert len(data.telemetry_records) == data.processed
    _assert_no_live_runtime_refs(data)


def test_dashboard_data_is_immutable_and_collections_are_tuples() -> None:
    service = _service()
    data = service.run_dashboard_batch("revenue_drop")

    with pytest.raises((dataclasses.FrozenInstanceError, AttributeError)):
        data.processed = 999  # type: ignore[misc]
    tuple_fields = [
        data.events,
        data.telemetry_records,
        data.notifications,
        data.escalations,
        data.held_payments,
        data.purchase_orders,
        data.suspended_processes,
        data.quarantined_records,
        data.investigations,
        data.failures,
        data.action_results,
    ]
    for value in tuple_fields:
        assert isinstance(value, tuple)


def test_service_does_not_import_streamlit() -> None:
    service = _service()
    source = inspect.getsource(service)
    assert "import streamlit" not in source
    assert "from streamlit" not in source


def test_apptest_initial_load_does_not_run_simulated_batch() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120).run()
    assert not at.exception
    assert at.session_state["last_data"] is None
    assert len(at.metric) == 0


def test_apptest_fragment_refresh_reuses_saved_simulation() -> None:
    from streamlit.testing.v1 import AppTest

    import app

    original = app.run_dashboard_batch
    app._test_original_run = original
    source = """
import app
import streamlit as st

if "calls" not in st.session_state:
    st.session_state["calls"] = []


def counting_run(scenario=None, **kwargs):
    st.session_state["calls"].append(scenario)
    return app._test_original_run(scenario, **kwargs)


app.run_dashboard_batch = counting_run
app.main()
"""
    try:
        at = AppTest.from_string(source, default_timeout=120).run()
        assert not at.exception
        assert list(at.session_state["calls"]) == []

        at.sidebar.selectbox[0].set_value("revenue_drop")
        at.sidebar.button[0].click().run()
        assert not at.exception
        assert list(at.session_state["calls"]) == ["revenue_drop"]
        first = at.session_state["last_data"]

        at.run()
        assert not at.exception
        assert list(at.session_state["calls"]) == ["revenue_drop"]
        assert at.session_state["last_data"] is first
    finally:
        app.run_dashboard_batch = original
        del app._test_original_run


def test_apptest_single_scenario_run_renders_kpis_and_tabs() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120).run()
    # select revenue_drop (index 1 because full timeline is index 0)
    at.sidebar.selectbox[0].set_value("revenue_drop")
    at.sidebar.button[0].click().run()

    assert not at.exception
    data = at.session_state["last_data"]
    assert data is not None
    assert data.scenario == "revenue_drop"
    assert data.failed == 0
    # KPI metrics rendered
    assert len(at.metric) == 5
    labels = [m.label for m in at.metric]
    assert "Processed" in labels
    assert "Failed" in labels
    # Tabs rendered
    assert len(at.tabs) == 6


def test_apptest_external_csv_publishes_alerts_without_button(tmp_path) -> None:
    from streamlit.testing.v1 import AppTest

    path = tmp_path / "records.csv"
    _external_csv(
        path,
        ["payments,PAY-EXT-UI,2026-01-05T09:00:00Z,72500,16,2,20000,0\n"],
    )

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120).run()
    at.sidebar.radio[0].set_value("External CSV")
    at.run()
    at.sidebar.text_input[0].set_value(str(path))
    at.run()

    assert not at.exception
    data = at.session_state["last_data"]
    assert data is not None
    assert data.processed == 1
    assert any("Large payment" in n.message for n in data.notifications)

    # Stop the service-owned monitor created by this AppTest session.
    app_module = __import__("app")
    with app_module._MONITORS_LOCK:
        monitors = list(app_module._MONITORS.values())
        app_module._MONITORS.clear()
    for monitor in monitors:
        monitor.stop()


def test_apptest_rerun_does_not_raise_ledger_ownership_error() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120).run()
    at.sidebar.selectbox[0].set_value("revenue_drop")
    at.sidebar.button[0].click().run()
    first = at.session_state["last_data"]
    assert not at.exception

    at.sidebar.button[0].click().run()
    second = at.session_state["last_data"]
    assert not at.exception
    assert first is not second
    assert second.scenario == "revenue_drop"
    assert second.failed == 0


_EXTERNAL_HEADER = (
    "stream,record_id,timestamp,amount,vendor_id,overdue_invoices,overdue_amount,is_weekend\n"
)


def _external_csv(path, rows) -> None:
    path.write_text(_EXTERNAL_HEADER + "".join(rows), encoding="utf-8")


def test_monitor_submits_external_records_and_publishes_alerts(tmp_path) -> None:
    path = tmp_path / "records.csv"
    _external_csv(
        path,
        ["payments,PAY-EXT-001,2026-01-05T09:00:00Z,72500,16,2,20000,0\n"],
    )
    monitor = StreamMonitor(CsvSource(path), interval=0.01, batch_size=10)
    try:
        assert monitor.poll_once() == 1
        data = monitor.latest()
        assert data is not None
        assert data.processed == 1
        assert data.failed == 0
        assert len(data.events) == 1
        assert any(n.verb.value == "FINDING" for n in data.notifications)
        assert any(
            alert.kind == "notification" and "Large payment" in alert.detail
            for alert in monitor.alerts()
        )
        assert monitor.errors() == ()
        _assert_no_live_runtime_refs(data)
    finally:
        monitor.stop()


def test_monitor_records_runtime_start_failure_and_publishes_snapshot(tmp_path, monkeypatch) -> None:
    path = tmp_path / "records.csv"
    _external_csv(path, ["payments,PAY-EXT-START,2026-01-05T09:00:00Z,100,16,2,20000,0\n"])
    monitor_module = importlib.import_module("ledgerwise.dashboard.monitor")
    monitor = StreamMonitor(CsvSource(path), interval=0.01, batch_size=10)

    def failing_start(self) -> None:
        raise RuntimeError("forced runtime start failure")

    monkeypatch.setattr(monitor_module.LedgerwiseRuntime, "start", failing_start)
    try:
        assert monitor.poll_once() == 0
        data = monitor.latest()
        assert data is not None
        assert data.processed == 0
        assert any("runtime start failed" in error for error in monitor.errors())
        _assert_no_live_runtime_refs(data)
    finally:
        monitor.stop()


def test_monitor_reports_conflicting_external_record_without_new_logic(tmp_path) -> None:
    path = tmp_path / "records.csv"
    _external_csv(
        path,
        [
            "payments,PAY-EXT-001,2026-01-05T09:00:00Z,100,16,2,20000,0\n",
            "payments,PAY-EXT-001,2026-01-05T10:00:00Z,90000,16,2,20000,0\n",
        ],
    )
    monitor = StreamMonitor(CsvSource(path), interval=0.01, batch_size=1)
    try:
        assert monitor.poll_once() == 1
        assert monitor.poll_once() == 1
        data = monitor.latest()
        assert data is not None
        assert data.processed == 2
        assert data.failed == 1
        assert any(f.error_type == "ConflictingRecordError" for f in data.failures)
        assert any(alert.kind == "failure" for alert in monitor.alerts())
    finally:
        monitor.stop()
