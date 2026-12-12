"""Immutable domain records: what arrives, what fired, and what was done.

Every type here is a ``@dataclass(frozen=True, slots=True)``. Sequences are
tuples and mappings are ``MappingProxyType`` views of private copies, and
every stored value is an immutable scalar (int, float, str or bool). So no
caller can change a record after construction, neither through an attribute
nor through a reference it kept or received: zero mutable references leak.

Timestamps must be timezone-aware and are normalised to UTC, so records
from different sources compare and sort correctly.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from types import MappingProxyType

from ledgerwise.dsl.ast import ACTION_TYPES, Action, Stream
from ledgerwise.dsl.evaluator import RuleOutcome

#: The value types a record field may hold; all are immutable.
type Scalar = int | float | str | bool


class Role(Enum):
    """The agent role a rule belongs to.

    Requires: nothing; members are fixed.
    Effects: none; members are immutable singletons.
    Returns: not applicable (an enumeration).
    Raises: ValueError when looked up by an unknown value.
    """

    ANALYST = "analyst"
    AUDIT = "audit"


class ActionStatus(Enum):
    """The outcome of carrying out one action of a fired rule.

    Requires: nothing; members are fixed.
    Effects: none; members are immutable singletons.
    Returns: not applicable (an enumeration).
    Raises: ValueError when looked up by an unknown value.
    """

    EXECUTED = "executed"
    SKIPPED = "skipped"
    FAILED = "failed"


# ---------------------------------------------------------------- helpers


def _utc(value: object, what: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{what} must be a datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware")
    return value.astimezone(UTC)


def _non_empty(value: object, what: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str, got {type(value).__name__}")
    if not value:
        raise ValueError(f"{what} must not be empty")


def _frozen_scalars(mapping: object, what: str) -> Mapping[str, Scalar]:
    if not isinstance(mapping, Mapping):
        raise TypeError(f"{what} must be a mapping, got {type(mapping).__name__}")
    copy: dict[str, Scalar] = {}
    for key, value in mapping.items():
        _non_empty(key, f"{what} key")
        if not isinstance(value, (int, float, str, bool)):
            raise TypeError(f"{what}[{key!r}] must be int, float, str or bool, got {type(value).__name__}")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{what}[{key!r}] must be finite")
        copy[key] = value
    return MappingProxyType(copy)


# ---------------------------------------------------------------- records


@dataclass(frozen=True, slots=True)
class TelemetryRecord(Mapping[str, Scalar]):
    """One business record arriving on a stream, readable as a metric mapping.

    It is a read-only ``Mapping`` from metric name to value, so the
    Assignment 2 evaluator can use it directly as its record; ``stream``,
    ``timestamp`` and ``record_id`` say where and when it arrived.

    Requires: ``stream`` is a Stream; ``timestamp`` is a timezone-aware
        datetime; ``record_id`` is a non-empty str; ``fields`` maps non-empty
        str keys to int, float (finite), str or bool values.
    Effects: copies ``fields`` into a private dict exposed only as a
        ``MappingProxyType``; converts ``timestamp`` to UTC.
    Returns: an immutable, hashable record; equal records have equal fields.
    Raises: TypeError for wrong types or non-scalar values; ValueError for a
        naive timestamp, an empty id or key, or a non-finite float.
    """

    stream: Stream
    timestamp: datetime
    record_id: str
    fields: Mapping[str, Scalar] = field(hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.stream, Stream):
            raise TypeError(f"stream must be a Stream, got {type(self.stream).__name__}")
        object.__setattr__(self, "timestamp", _utc(self.timestamp, "timestamp"))
        _non_empty(self.record_id, "record_id")
        object.__setattr__(self, "fields", _frozen_scalars(self.fields, "fields"))

    def __getitem__(self, key: str) -> Scalar:
        return self.fields[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.fields)

    def __len__(self) -> int:
        return len(self.fields)


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """A rule that fired on a record: the ledger's unit of history.

    Requires: ``event_id``, ``rule_name`` and ``record_id`` are non-empty
        strs; ``role`` is a Role; ``stream`` is a Stream; ``fired_at`` is a
        timezone-aware datetime; ``actions`` is a non-empty tuple of AST
        actions; ``context`` maps non-empty str keys to scalars (usually a
        snapshot of the record's fields).
    Effects: copies ``context`` into a read-only view; converts ``fired_at``
        to UTC.
    Returns: an immutable, hashable event.
    Raises: TypeError for wrong types (including a list of actions);
        ValueError for empty names, a naive time or no actions.
    """

    event_id: str
    rule_name: str
    role: Role
    stream: Stream
    record_id: str
    fired_at: datetime
    actions: tuple[Action, ...]
    context: Mapping[str, Scalar] = field(hash=False)

    def __post_init__(self) -> None:
        _non_empty(self.event_id, "event_id")
        _non_empty(self.rule_name, "rule_name")
        _non_empty(self.record_id, "record_id")
        if not isinstance(self.role, Role):
            raise TypeError("role must be a Role")
        if not isinstance(self.stream, Stream):
            raise TypeError("stream must be a Stream")
        object.__setattr__(self, "fired_at", _utc(self.fired_at, "fired_at"))
        if not isinstance(self.actions, tuple):
            raise TypeError(f"actions must be a tuple, got {type(self.actions).__name__}")
        if not self.actions:
            raise ValueError("an audit event needs at least one action")
        if not all(isinstance(a, ACTION_TYPES) for a in self.actions):
            raise TypeError("every action must be an AST action")
        object.__setattr__(self, "context", _frozen_scalars(self.context, "context"))

    @classmethod
    def from_outcome(cls, event_id: str, role: Role, outcome: RuleOutcome, record: TelemetryRecord) -> AuditEvent:
        """Builds the event for a rule that fired on a record.

        Requires: ``outcome.fired`` is True and ``outcome.error`` is None;
            ``record`` is the record the outcome was evaluated on, on the
            rule's stream; ``event_id`` is non-empty.
        Effects: none; reads its arguments only.
        Returns: an AuditEvent with the rule's name, stream and actions, the
            record's id, its timestamp as ``fired_at``, and a snapshot of its
            fields as ``context``.
        Raises: ValueError if the outcome did not fire or the record is on
            another stream; TypeError / ValueError as for the constructor.
        """
        if not outcome.fired or outcome.error is not None:
            raise ValueError(f"rule {outcome.rule.name} did not fire; there is no event to record")
        if record.stream is not outcome.rule.stream:
            raise ValueError(f"record is on {record.stream.value}, rule watches {outcome.rule.stream.value}")
        return cls(
            event_id=event_id,
            rule_name=outcome.rule.name,
            role=role,
            stream=record.stream,
            record_id=record.record_id,
            fired_at=record.timestamp,
            actions=outcome.rule.actions,
            context=record.fields,
        )


@dataclass(frozen=True, slots=True)
class ControlActionResult:
    """What happened when one action of an audit event was carried out.

    Requires: ``event_id`` is non-empty; ``action`` is an AST action;
        ``status`` is an ActionStatus; ``detail`` is a str; ``completed_at``
        is a timezone-aware datetime.
    Effects: converts ``completed_at`` to UTC.
    Returns: an immutable, hashable result.
    Raises: TypeError for wrong types; ValueError for an empty id or a
        naive time.
    """

    event_id: str
    action: Action
    status: ActionStatus
    detail: str
    completed_at: datetime

    def __post_init__(self) -> None:
        _non_empty(self.event_id, "event_id")
        if not isinstance(self.action, ACTION_TYPES):
            raise TypeError("action must be an AST action")
        if not isinstance(self.status, ActionStatus):
            raise TypeError("status must be an ActionStatus")
        if not isinstance(self.detail, str):
            raise TypeError("detail must be a str")
        object.__setattr__(self, "completed_at", _utc(self.completed_at, "completed_at"))
