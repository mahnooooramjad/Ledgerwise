"""A deterministic simulator of Ledgerwise's six business streams.

For each of the 14 rules in analyst.policy and audit.policy the simulator
has a scenario: a short, realistic run of records on the rule's stream
(normal trading first, so the window functions have a baseline) whose
final record makes that rule, and only that rule, fire.

Scenarios on the same stream are 42 days apart, longer than the widest
window in the policies (30 days), so one scenario's history never leaks
into another's windows. Scenarios on different streams run side by side,
so the full timeline interleaves sales, inventory, payments, approvals,
returns and customers the way a live feed would.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

from ledgerwise.domain.records import Scalar, TelemetryRecord
from ledgerwise.dsl.ast import Stream

#: The scenario for each rule: (stream, rule name), in policy order.
_PLAN: tuple[tuple[Stream, str], ...] = (
    (Stream.SALES, "revenue_drop"),
    (Stream.SALES, "revenue_spike"),
    (Stream.SALES, "margin_squeeze"),
    (Stream.SALES, "target_hit"),
    (Stream.INVENTORY, "stockout_risk"),
    (Stream.INVENTORY, "dead_stock"),
    (Stream.PAYMENTS, "overdue_ar"),
    (Stream.CUSTOMERS, "churn_signal"),
    (Stream.PAYMENTS, "large_txn"),
    (Stream.PAYMENTS, "duplicate_payment"),
    (Stream.PAYMENTS, "weekend_round_payment"),
    (Stream.APPROVALS, "over_limit_approval"),
    (Stream.RETURNS, "refund_surge"),
    (Stream.SALES, "bad_record"),
)

#: The names of the 14 scenarios, one per rule.
SCENARIOS: tuple[str, ...] = tuple(name for _, name in _PLAN)

#: Days between consecutive scenarios on one stream (> the 30-day window).
SPACING_DAYS = 42

_PREFIX = {
    Stream.SALES: "TXN",
    Stream.INVENTORY: "STK",
    Stream.PAYMENTS: "PAY",
    Stream.APPROVALS: "APR",
    Stream.RETURNS: "RET",
    Stream.CUSTOMERS: "CUS",
}

type Step = tuple[int, dict[str, Scalar]]  # (day offset, fields)


def _sale(**changes: Scalar) -> dict[str, Scalar]:
    """Builds a sales record using only the declared sales schema fields.

    Requires:
        - `changes` keys are valid sales metric names with scalar values.
    Effects:
        - None.
    Returns:
        - A dict containing the sales schema fields, with overrides applied.
    Raises:
        - Never raises intentionally.
    """
    fields: dict[str, Scalar] = {
        "revenue": 10000.0,
        "gross_margin": 35.0,
        "unit_cost": 40.0,
        "monthly_target": 1_000_000.0,
        "missing_fields": 0,
    }
    return fields | changes


def _stock(**changes: Scalar) -> dict[str, Scalar]:
    """Builds an inventory record using only the declared inventory schema fields.

    Requires:
        - `changes` keys are valid inventory metric names with scalar values.
    Effects:
        - None.
    Returns:
        - A dict containing the inventory schema fields, with overrides applied.
    Raises:
        - Never raises intentionally.
    """
    fields: dict[str, Scalar] = {
        "stock_level": 500,
        "reorder_point": 100,
        "days_since_last_sale": 3,
        "stock_value": 20000.0,
    }
    return fields | changes


def _payment(i: int, **changes: Scalar) -> dict[str, Scalar]:
    # Distinct vendors and odd amounts: normal payments never repeat or round.
    fields: dict[str, Scalar] = {
        "vendor_id": 100 + i,
        "amount": 4321.0 + 7 * i,
        "overdue_invoices": 2,
        "overdue_amount": 20000.0,
    }
    return fields | changes


def _approval(**changes: Scalar) -> dict[str, Scalar]:
    """Builds an approvals record using only the declared approvals schema fields.

    Requires:
        - `changes` keys are valid approvals metric names with scalar values.
    Effects:
        - None.
    Returns:
        - A dict containing the approvals schema fields, with overrides applied.
    Raises:
        - Never raises intentionally.
    """
    return {"amount": 5000.0, "approver_limit": 10000.0} | changes


def _scenario_steps(name: str, first_day: datetime) -> list[Step]:
    saturday = (5 - first_day.weekday()) % 7 or 7
    saturday = saturday if saturday >= 2 else saturday + 7
    match name:
        case "revenue_drop":
            return [(d, _sale()) for d in range(8)] + [(8, _sale(revenue=8000.0))]
        case "revenue_spike":
            return [(d, _sale(revenue=10100.0 if d % 2 == 0 else 9900.0)) for d in range(10)] + [
                (10, _sale(revenue=20000.0))
            ]
        case "margin_squeeze":
            return [(d, _sale(gross_margin=30.0)) for d in range(10)] + [
                (10, _sale(gross_margin=18.0, unit_cost=46.0))
            ]
        case "target_hit":
            return [(d, _sale(monthly_target=100_000.0)) for d in range(11)]
        case "bad_record":
            return [(d, _sale()) for d in range(3)] + [(3, _sale(missing_fields=2))]
        case "stockout_risk":
            return [(0, _stock()), (1, _stock(stock_level=300)), (2, _stock(stock_level=180)), (3, _stock(stock_level=80))]
        case "dead_stock":
            dead = {"stock_level": 140, "reorder_point": 60, "stock_value": 8400.0}
            return [(d, _stock(**dead, days_since_last_sale=88 + d)) for d in range(4)]
        case "overdue_ar":
            return [(d, _payment(d)) for d in range(3)] + [
                (3, _payment(3, overdue_invoices=14, overdue_amount=160000.0))
            ]
        case "large_txn":
            return [(d, _payment(d)) for d in range(3)] + [(3, _payment(3, vendor_id=16, amount=72500.0))]
        case "duplicate_payment":
            return [
                (0, _payment(0)),
                (1, _payment(1, vendor_id=42, amount=8750.0)),
                (2, _payment(2)),
                (3, _payment(3, vendor_id=42, amount=8750.0)),
            ]
        case "weekend_round_payment":
            return [(0, _payment(0)), (1, _payment(1)), (saturday, _payment(2, vendor_id=15, amount=15000.0))]
        case "over_limit_approval":
            return [(d, _approval(amount=4000.0 + 500 * d)) for d in range(3)] + [(3, _approval(amount=25000.0))]
        case "refund_surge":
            return [(d, {"refund_rate": 2.1 if d % 2 == 0 else 1.9, "refund_amount": 120.0}) for d in range(10)] + [
                (10, {"refund_rate": 5.5, "refund_amount": 310.0})
            ]
        case "churn_signal":
            counts = (1200, 1195, 1190, 1180, 1100)
            return [(7 * w, {"active_customers": n}) for w, n in enumerate(counts)]
    raise KeyError(name)  # unreachable: names are checked by the caller


class StreamSimulator:
    """Emits the six streams' records for all 14 rule scenarios.

    Abstraction Function (AF): AF(_start) = the timeline in which the k-th
        scenario on each stream starts at ``_start + 42k days``.
    Representation Invariant (RI): ``_start`` is a timezone-aware datetime.
        The simulator holds nothing else, so it is immutable and
        thread-safe; every call recomputes the same records.

    Requires: start is a timezone-aware datetime.
    Effects: creates the simulator.
    Returns: a new StreamSimulator.
    Raises: TypeError if start is not a datetime; ValueError if it is naive.
    """

    __slots__ = ("_start",)

    def __init__(self, start: datetime) -> None:
        if not isinstance(start, datetime):
            raise TypeError("start must be a datetime")
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("start must be timezone-aware")
        self._start = start

    def scenario(self, name: str) -> tuple[TelemetryRecord, ...]:
        """The records of one rule's scenario, as they appear in the timeline.

        Requires: nothing.
        Returns: the scenario's records, oldest first; replayed alone, they
            make rule ``name`` fire on the last record and nowhere else.
        Raises: KeyError if name is not in SCENARIOS.
        """
        if name not in SCENARIOS:
            raise KeyError(name)
        stream = next(s for s, n in _PLAN if n == name)
        slot = [n for s, n in _PLAN if s is stream].index(name)
        first_day = self._start + timedelta(days=SPACING_DAYS * slot)
        minute = list(Stream).index(stream) * 5
        records = []
        for n, (day, fields) in enumerate(_scenario_steps(name, first_day)):
            when = first_day + timedelta(days=day, minutes=minute)
            if stream is Stream.PAYMENTS:
                fields = fields | {"is_weekend": 1 if when.weekday() >= 5 else 0}
            record_id = f"{_PREFIX[stream]}-{SCENARIOS.index(name) + 1:02d}{n:02d}"
            records.append(TelemetryRecord(stream, when, record_id, fields))
        return tuple(records)

    def records(self) -> tuple[TelemetryRecord, ...]:
        """The full timeline: every scenario's records, interleaved.

        Requires: nothing.
        Returns: all records of all 14 scenarios, sorted by timestamp
            (ties keep scenario order); record ids are unique.
        Raises: nothing.
        """
        everything = [r for name in SCENARIOS for r in self.scenario(name)]
        return tuple(sorted(everything, key=lambda r: r.timestamp))

    def __iter__(self) -> Iterator[TelemetryRecord]:
        """Requires: nothing. Returns: an iterator over records().
        Raises: nothing."""
        return iter(self.records())
