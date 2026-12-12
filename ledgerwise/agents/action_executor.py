"""The action executor: carries out the actions of fired rules.

For each audit event in a LedgerState, the executor takes the actions still
pending, changes the business control state they name, and records one
ControlActionResult per action back in the ledger:

* HOLD transaction   freezes the event's payment id.
* REORDER n          raises a purchase order for n units of the event's SKU.
* SUSPEND process    switches an automatic process (e.g. auto_refunds) off.
* QUARANTINE         isolates the event's record from analysis.
* ESCALATE role      routes the case up the AuthorityGraph with
                     resolve_escalation to the nearest available approver.
* DRILLDOWN, EXPLAIN hand the event to the InvestigatorAgent.
* ALERT, FINDING, FLAG, RECOMMEND, REPORT post a notification on a channel.

An action already in effect (a payment already held, a process already
suspended, a record already quarantined) is SKIPPED, not repeated; an
action that cannot be carried out is FAILED with the reason.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType

from ledgerwise.agents.investigator_agent import InvestigationReport, InvestigatorAgent
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import ActionStatus, AuditEvent, ControlActionResult
from ledgerwise.dsl.ast import Action, Alert, Finding, Reorder, Severity, SimpleAction, Stream, TargetedAction, Verb
from ledgerwise.routing.escalation_router import (
    AuthorityGraph,
    AuthorityNode,
    EscalationError,
    EscalationPath,
    resolve_escalation,
)

#: Ledgerwise's approval hierarchy: the finance chain up to the board, and
#: internal audit reporting to the audit committee.
DEFAULT_AUTHORITY = AuthorityGraph(
    (
        AuthorityNode("clerk", 1_000, True, ("finance_manager",)),
        AuthorityNode("finance_manager", 10_000, True, ("vp_finance",)),
        AuthorityNode("vp_finance", 100_000, True, ("cfo",)),
        AuthorityNode("cfo", 1_000_000, True, ("board",)),
        AuthorityNode("board", float("inf"), True, ()),
        AuthorityNode("internal_audit", 50_000, True, ("audit_committee",)),
        AuthorityNode("audit_committee", float("inf"), True, ()),
    )
)

#: Where each notifying verb posts.
CHANNELS: MappingProxyType[Verb, str] = MappingProxyType({
    Verb.ALERT: "management",
    Verb.FINDING: "audit_log",
    Verb.FLAG: "anomaly_flags",
    Verb.RECOMMEND: "recommendations",
    Verb.REPORT: "reports",
})

#: Context fields that hold the money at stake, for ESCALATE.
AMOUNT_FIELDS: tuple[str, ...] = ("amount", "overdue_amount")


@dataclass(frozen=True, slots=True)
class PurchaseOrder:
    """A restock order raised by REORDER.

    Requires: po_id, sku and event_id are non-empty strs; quantity >= 1.
    Effects: creates an immutable order.
    Returns: a new PurchaseOrder.
    Raises: ValueError if quantity < 1 or an id is empty.
    """

    po_id: str
    sku: str
    quantity: int
    event_id: str

    def __post_init__(self) -> None:
        if not (self.po_id and self.sku and self.event_id):
            raise ValueError("ids must be non-empty")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError("quantity must be a whole number >= 1")


@dataclass(frozen=True, slots=True)
class Notification:
    """A message posted by ALERT, FINDING, FLAG, RECOMMEND or REPORT.

    Requires: verb is one of those five; severity is set for ALERT and
        FINDING and None otherwise; channel and message are strs.
    Effects: creates an immutable notification.
    Returns: a new Notification.
    Raises: nothing (values are produced by the executor).
    """

    event_id: str
    verb: Verb
    severity: Severity | None
    channel: str
    message: str


def _amount_at_stake(event: AuditEvent) -> float:
    values = [float(event.context[f]) for f in AMOUNT_FIELDS if isinstance(event.context.get(f), (int, float))]
    return max(values, default=0.0)


class ActionExecutor:
    """Carries out pending actions and keeps the resulting control state.

    Abstraction Function (AF):
        AF(_held, _orders, _flags, _quarantined, _escalations,
        _notifications, _investigations) = the business's control state:
        payments ``_held`` are frozen; ``_orders`` are the purchase orders
        raised, oldest first; process p is switched on unless
        ``_flags[p]`` is False; records in ``_quarantined`` (record id ->
        event id) are isolated; ``_escalations``, ``_notifications`` and
        ``_investigations`` are what was escalated, posted and investigated,
        oldest first.

    Representation Invariant (RI):
        1. ``_held`` is a set of non-empty strs.
        2. ``_orders`` holds PurchaseOrders with unique ids
           ``PO-0001``, ``PO-0002``, ... in order.
        3. ``_flags`` maps non-empty strs to bools.
        4. ``_quarantined`` maps non-empty record ids to non-empty event ids.
        5. ``_escalations``, ``_notifications`` and ``_investigations``
           hold only EscalationPath, Notification and InvestigationReport.

    Safety from rep exposure: every field is private; observers return
    tuples of immutable values (sorted tuples for the sets). Thread safety:
    ``execute`` holds ``_lock`` (an RLock) from reading the pending actions
    to recording the last result, so concurrent calls resolve each action
    exactly once.

    Requires: ledger is a LedgerState; authority is an AuthorityGraph
        (default DEFAULT_AUTHORITY); investigator, if given, handles
        DRILLDOWN and EXPLAIN; clock returns timezone-aware datetimes.
    Effects: creates an executor with nothing held, ordered, suspended,
        quarantined, escalated, posted or investigated.
    Returns: a new ActionExecutor.
    Raises: TypeError if ledger is not a LedgerState or authority is not an
        AuthorityGraph.
    """

    def __init__(
        self,
        ledger: LedgerState,
        authority: AuthorityGraph | None = None,
        investigator: InvestigatorAgent | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(ledger, LedgerState):
            raise TypeError("ledger must be a LedgerState")
        authority = DEFAULT_AUTHORITY if authority is None else authority
        if not isinstance(authority, AuthorityGraph):
            raise TypeError("authority must be an AuthorityGraph")
        self._ledger = ledger
        self._authority = authority
        self._investigator = investigator
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._held: set[str] = set()
        self._orders: list[PurchaseOrder] = []
        self._flags: dict[str, bool] = {}
        self._quarantined: dict[str, str] = {}
        self._escalations: list[EscalationPath] = []
        self._notifications: list[Notification] = []
        self._investigations: list[InvestigationReport] = []
        self._check_rep()

    def _check_rep(self) -> None:
        def require(condition: bool, clause: str) -> None:
            if not condition:
                raise AssertionError(f"ActionExecutor rep invariant violated: {clause}")

        require(all(isinstance(p, str) and p for p in self._held), "1: held ids are non-empty strs")
        require(
            [o.po_id for o in self._orders] == [f"PO-{i:04d}" for i in range(1, len(self._orders) + 1)],
            "2: purchase order ids are PO-0001, PO-0002, ... in order",
        )
        require(all(isinstance(k, str) and k and isinstance(v, bool) for k, v in self._flags.items()), "3: flags")
        require(all(r and e for r, e in self._quarantined.items()), "4: quarantine ids non-empty")
        require(all(isinstance(e, EscalationPath) for e in self._escalations), "5: escalations")
        require(all(isinstance(n, Notification) for n in self._notifications), "5: notifications")
        require(all(isinstance(r, InvestigationReport) for r in self._investigations), "5: investigations")

    # ------------------------------------------------------------ mutators

    def execute(self, event_id: str) -> tuple[ControlActionResult, ...]:
        """Carries out every pending action of one event, in rule order.

        Requires: nothing.
        Effects: changes the control state as each action says and records
            one result per action in the ledger.
        Returns: the new results, in action order; () if nothing was
            pending (the event was already executed).
        Raises: KeyError if the ledger has no event ``event_id``.
        """
        with self._lock:
            self._check_rep()
            try:
                event = self._ledger.event(event_id)
                results = []
                for action in self._ledger.pending_actions(event_id):
                    status, detail = self._perform(event, action)
                    result = ControlActionResult(event_id, action, status, detail, self._clock())
                    self._ledger.record_result(result)
                    results.append(result)
                return tuple(results)
            finally:
                self._check_rep()

    def execute_all(self) -> tuple[ControlActionResult, ...]:
        """Carries out the pending actions of every event, oldest first.

        Requires: nothing.
        Effects: as ``execute`` for each event in the ledger.
        Returns: all new results, in event then action order.
        Raises: nothing (AssertionError only if a rep is corrupted).
        """
        with self._lock:
            return tuple(r for event in self._ledger.events() for r in self.execute(event.event_id))

    def _perform(self, event: AuditEvent, action: Action) -> tuple[ActionStatus, str]:
        if isinstance(action, (Alert, Finding)):
            return self._notify(event, action.verb, action.severity, action.message)
        if isinstance(action, Reorder):
            return self._reorder(event, action)
        if isinstance(action, SimpleAction):
            if action.verb is Verb.QUARANTINE:
                return self._quarantine(event)
            return self._investigate(event, action)
        verb, target = action.verb, action.target
        if verb in CHANNELS:
            return self._notify(event, verb, None, target)
        if verb is Verb.HOLD:
            return self._hold(event)
        if verb is Verb.SUSPEND:
            return self._suspend(target)
        if verb is Verb.ESCALATE:
            return self._escalate(event, target)
        return self._investigate(event, action)  # DRILLDOWN

    def _notify(self, event: AuditEvent, verb: Verb, severity: Severity | None, message: str) -> tuple[ActionStatus, str]:
        channel = CHANNELS[verb]
        self._notifications.append(Notification(event.event_id, verb, severity, channel, message))
        level = f" {severity.value}" if severity else ""
        return ActionStatus.EXECUTED, f"{verb.value}{level} posted to {channel}: {message}"

    def _hold(self, event: AuditEvent) -> tuple[ActionStatus, str]:
        if event.stream is not Stream.PAYMENTS:
            return ActionStatus.FAILED, f"HOLD needs a payment, but {event.record_id} is on {event.stream.value}"
        if event.record_id in self._held:
            return ActionStatus.SKIPPED, f"payment {event.record_id} is already held"
        self._held.add(event.record_id)
        return ActionStatus.EXECUTED, f"payment {event.record_id} frozen"

    def _reorder(self, event: AuditEvent, action: Reorder) -> tuple[ActionStatus, str]:
        quantity = action.quantity
        if quantity != int(quantity) or quantity < 1:
            return ActionStatus.FAILED, f"cannot order {quantity} units"
        sku = event.context.get("sku")
        sku = sku if isinstance(sku, str) and sku else event.record_id
        order = PurchaseOrder(f"PO-{len(self._orders) + 1:04d}", sku, int(quantity), event.event_id)
        self._orders.append(order)
        return ActionStatus.EXECUTED, f"{order.po_id}: restock {order.quantity} units of {sku}"

    def _suspend(self, process: str) -> tuple[ActionStatus, str]:
        if self._flags.get(process, True) is False:
            return ActionStatus.SKIPPED, f"{process} is already suspended"
        self._flags[process] = False
        return ActionStatus.EXECUTED, f"{process} suspended"

    def _quarantine(self, event: AuditEvent) -> tuple[ActionStatus, str]:
        if event.record_id in self._quarantined:
            return ActionStatus.SKIPPED, f"record {event.record_id} is already quarantined"
        self._quarantined[event.record_id] = event.event_id
        return ActionStatus.EXECUTED, f"record {event.record_id} quarantined"

    def _escalate(self, event: AuditEvent, role: str) -> tuple[ActionStatus, str]:
        amount = _amount_at_stake(event)
        try:
            path = resolve_escalation(self._authority, role, amount)
        except KeyError:
            return ActionStatus.FAILED, f"no role {role!r} in the authority graph"
        except EscalationError as err:
            return ActionStatus.FAILED, str(err)
        self._escalations.append(path)
        return ActionStatus.EXECUTED, f"escalated {amount:g} to {path.approver} via {' -> '.join(path.path)}"

    def _investigate(self, event: AuditEvent, action: Action) -> tuple[ActionStatus, str]:
        if self._investigator is None:
            return ActionStatus.SKIPPED, f"{action}: no investigator configured"
        try:
            report = self._investigator.investigate(event, action)
        except (ValueError, LookupError) as err:
            return ActionStatus.FAILED, f"{action}: {err}"
        self._investigations.append(report)
        return ActionStatus.EXECUTED, report.summary

    # ------------------------------------------------------------ observers

    def _observe[T](self, read: Callable[[], T]) -> T:
        with self._lock:
            self._check_rep()
            try:
                return read()
            finally:
                self._check_rep()

    def is_held(self, payment_id: str) -> bool:
        """Requires: nothing.
        Returns: True iff the payment is frozen.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: payment_id in self._held)

    def held_payments(self) -> tuple[str, ...]:
        """Requires: nothing.
        Returns: the frozen payment ids, sorted.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(sorted(self._held)))

    def purchase_orders(self) -> tuple[PurchaseOrder, ...]:
        """Requires: nothing.
        Returns: the purchase orders raised, oldest first.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(self._orders))

    def process_enabled(self, process: str) -> bool:
        """Requires: nothing.
        Returns: False iff the process was suspended; True otherwise.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: self._flags.get(process, True))

    def is_quarantined(self, record_id: str) -> bool:
        """Requires: nothing.
        Returns: True iff the record is quarantined.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: record_id in self._quarantined)

    def quarantined(self) -> tuple[str, ...]:
        """Requires: nothing.
        Returns: the quarantined record ids, sorted.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(sorted(self._quarantined)))

    def escalations(self) -> tuple[EscalationPath, ...]:
        """Requires: nothing.
        Returns: every successful escalation, oldest first.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(self._escalations))

    def notifications(self) -> tuple[Notification, ...]:
        """Requires: nothing.
        Returns: every notification posted, oldest first.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(self._notifications))

    def investigations(self) -> tuple[InvestigationReport, ...]:
        """Requires: nothing.
        Returns: every investigation report, oldest first.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        return self._observe(lambda: tuple(self._investigations))
