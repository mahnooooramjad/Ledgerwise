"""Service layer that runs Ledgerwise batches and returns detached dashboard data.

This module is intentionally decoupled from Streamlit. It creates a fresh runtime
per call, collects immutable results, and never returns live runtime objects.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from ledgerwise.agents.investigator_agent import InvestigatorAgent, InvestigatorModel, OfflineBackend
from ledgerwise.dashboard.model import DashboardData
from ledgerwise.runtime import LedgerwiseRuntime, RuntimeProcessingError
from ledgerwise.streaming.simulator import SCENARIOS, StreamSimulator

_DEFAULT_START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


def _selected_records(simulator: StreamSimulator, scenario: str | None):
    """Selects the record batch for a dashboard run.

    Requires:
        - ``simulator`` is a ``StreamSimulator``.
        - ``scenario`` is None or a scenario name known to the simulator.
    Effects:
        - None.
    Returns:
        - Tuple of telemetry records for the full timeline or one scenario.
    Raises:
        - ``KeyError`` if ``scenario`` is not a known scenario.
    """
    if scenario is None:
        return simulator.records()
    if scenario not in SCENARIOS:
        raise KeyError(scenario)
    return simulator.scenario(scenario)


def build_dashboard_data(runtime: LedgerwiseRuntime, *, scenario: str | None = None) -> DashboardData:
    """Copies one runtime's current public state into a frozen DTO.

    Requires:
        - ``runtime`` is a ``LedgerwiseRuntime`` that has been started.
        - ``scenario`` is None or a non-empty scenario name.
    Effects:
        - Reads snapshot, ledger and executor observers only; never returns
          a live runtime, ledger, worker, queue or thread.
    Returns:
        - A detached ``DashboardData`` snapshot of the current runtime state.
    Raises:
        - TypeError/ValueError if ``runtime`` or ``scenario`` is invalid.
    """
    if not isinstance(runtime, LedgerwiseRuntime):
        raise TypeError("runtime must be a LedgerwiseRuntime")
    if scenario is not None and (not isinstance(scenario, str) or not scenario):
        raise ValueError("scenario must be None or a non-empty str")

    snapshot = runtime.snapshot()
    events = tuple(runtime.ledger.events())
    action_results = tuple(
        result for event in events for result in runtime.ledger.results_for(event.event_id)
    )
    failures = tuple(runtime.failures)
    suspended = tuple(
        process
        for process in ("auto_refunds",)  # known business process controlled by executor
        if not runtime.executor.process_enabled(process)
    )

    return DashboardData(
        scenario=scenario,
        processed=int(snapshot["processed"]),
        succeeded=int(snapshot["succeeded"]),
        failed=int(snapshot["failed"]),
        events=events,
        telemetry_records=tuple(snapshot["records"]),
        action_results=action_results,
        notifications=tuple(runtime.executor.notifications()),
        escalations=tuple(runtime.executor.escalations()),
        held_payments=tuple(runtime.executor.held_payments()),
        purchase_orders=tuple(runtime.executor.purchase_orders()),
        suspended_processes=suspended,
        quarantined_records=tuple(runtime.executor.quarantined()),
        investigations=tuple(runtime.executor.investigations()),
        failures=failures,
    )


def run_dashboard_batch(
    scenario: str | None = None,
    *,
    backend: OfflineBackend | None = None,
    model: InvestigatorModel | None = None,
    start: datetime = _DEFAULT_START,
    out_dir: Path | str = Path("out/charts"),
) -> DashboardData:
    """Runs one simulation batch and returns a detached immutable dashboard DTO.

    Requires:
        - ``scenario`` is None or one of ``ledgerwise.streaming.simulator.SCENARIOS``.
        - ``backend`` is None or an ``OfflineBackend`` instance.
        - ``model`` is None or an object with ``next_turn(task, transcript, wrap_up)``.
        - ``start`` is a timezone-aware datetime.
        - ``out_dir`` is a path-like location for investigator chart output.
    Effects:
        - Creates fresh simulator/investigator/runtime objects.
        - Executes the selected batch; may create chart files via investigator.
        - Catches ``RuntimeProcessingError`` and preserves partial results.
    Returns:
        - ``DashboardData`` containing detached tuples of events, records,
          action results, controls, investigations and failures.
    Raises:
        - ``KeyError`` if ``scenario`` is invalid (before runtime execution).
        - ``TypeError``/``ValueError`` if inputs are invalid for collaborators.
    """
    if scenario is not None and (not isinstance(scenario, str) or not scenario):
        raise ValueError("scenario must be None or a non-empty str")
    if backend is not None and not isinstance(backend, OfflineBackend):
        raise TypeError("backend must be an OfflineBackend or None")

    simulator = StreamSimulator(start)
    records = _selected_records(simulator, scenario)  # validates scenario before runtime creation

    investigator_backend = backend if backend is not None else OfflineBackend(out_dir=out_dir)
    investigator = InvestigatorAgent(investigator_backend, model=model)
    runtime = LedgerwiseRuntime(simulator, investigator=investigator)

    try:
        runtime.run(records)
    except RuntimeProcessingError:
        # Partial results are still available through public observers.
        pass

    return build_dashboard_data(runtime, scenario=scenario)
