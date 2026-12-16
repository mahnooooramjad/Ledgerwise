"""Immutable dashboard DTOs returned by the Stage 4B service layer.

The dashboard reads these values only; it never holds a live runtime, ledger,
worker, queue, or thread.
"""

from __future__ import annotations

from dataclasses import dataclass

from ledgerwise.agents.action_executor import Notification, PurchaseOrder
from ledgerwise.agents.investigator_agent import InvestigationReport
from ledgerwise.domain.records import AuditEvent, ControlActionResult, TelemetryRecord
from ledgerwise.routing.escalation_router import EscalationPath
from ledgerwise.agents.base_worker import WorkerFailure


@dataclass(frozen=True, slots=True)
class DashboardData:
    """Detached, immutable snapshot of one dashboard simulation batch.

    Requires:
        - ``scenario`` is None (full timeline) or a non-empty scenario name.
        - ``processed``, ``succeeded`` and ``failed`` are non-negative ints and
          ``processed == succeeded + failed``.
        - All collection fields are tuples of immutable domain/report values.
    Effects:
        - Stores only detached values; no live runtime collaborators are kept.
    Returns:
        - A frozen DashboardData instance safe for read-only UI rendering.
    Raises:
        - ``TypeError`` if a collection field is not a tuple of the expected type.
        - ``ValueError`` if counters/scenario invariants are violated.
    """

    scenario: str | None
    processed: int
    succeeded: int
    failed: int
    events: tuple[AuditEvent, ...]
    telemetry_records: tuple[TelemetryRecord, ...]
    action_results: tuple[ControlActionResult, ...]
    notifications: tuple[Notification, ...]
    escalations: tuple[EscalationPath, ...]
    held_payments: tuple[str, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    suspended_processes: tuple[str, ...]
    quarantined_records: tuple[str, ...]
    investigations: tuple[InvestigationReport, ...]
    failures: tuple[WorkerFailure, ...]

    def __post_init__(self) -> None:
        if self.scenario is not None and (not isinstance(self.scenario, str) or not self.scenario):
            raise ValueError("scenario must be None or a non-empty str")
        for name in ("processed", "succeeded", "failed"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int")
        if self.processed != self.succeeded + self.failed:
            raise ValueError("processed must equal succeeded + failed")

        tuple_expectations: tuple[tuple[str, type | tuple[type, ...]], ...] = (
            ("events", AuditEvent),
            ("telemetry_records", TelemetryRecord),
            ("action_results", ControlActionResult),
            ("notifications", Notification),
            ("escalations", EscalationPath),
            ("held_payments", str),
            ("purchase_orders", PurchaseOrder),
            ("suspended_processes", str),
            ("quarantined_records", str),
            ("investigations", InvestigationReport),
            ("failures", WorkerFailure),
        )
        for name, expected in tuple_expectations:
            value = getattr(self, name)
            if not isinstance(value, tuple):
                raise TypeError(f"{name} must be a tuple")
            if not all(isinstance(item, expected) for item in value):
                raise TypeError(f"{name} contains an unexpected value type")
