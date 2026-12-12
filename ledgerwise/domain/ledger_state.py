"""LedgerState: the append-only audit ledger and the edge-trigger memory.

Assignment 2's evaluator is level-triggered: a rule fires on every record
for which its condition holds. ``LedgerState.trigger`` adds the agent
runtime's edge-triggering (fire once, re-arm when the condition is false),
and the ledger keeps what fired and what was done about it.
"""

from __future__ import annotations

import threading
from collections import Counter

from ledgerwise.dsl.ast import Action
from ledgerwise.domain.records import AuditEvent, ControlActionResult


def _require(condition: bool, clause: str) -> None:
    if not condition:
        raise AssertionError(f"LedgerState rep invariant violated: {clause}")


class LedgerState:
    """A thread-safe, append-only ledger of audit events and action results.

    Abstraction Function (AF):
        AF(_events, _by_id, _results, _disarmed) = the chronological audit
        history ``_events``; for each event ``e``, the results of the actions
        already carried out, ``_results.get(e.event_id, [])``, in the order
        they were recorded; and the edge-trigger state of every rule key:
        a key in ``_disarmed`` has fired and waits for its condition to turn
        false; every other key is armed.

    Representation Invariant (RI):
        1. Every element of ``_events`` is an AuditEvent and event ids are
           unique.
        2. ``_by_id`` maps exactly the ids in ``_events`` to those same
           event objects.
        3. ``_events`` is sorted by ``fired_at`` (non-decreasing).
        4. Every key of ``_results`` is in ``_by_id``; its list is non-empty
           and holds ControlActionResults with that ``event_id``.
        5. For each event, every result's action is one of the event's
           actions, and no action has more results than it has occurrences
           in ``event.actions``.
        6. ``_disarmed`` is a set of non-empty strs.

    Safety from rep exposure: all fields are private; observers return
    tuples of immutable events, results and actions; mutators store only
    immutable values received from the caller. Thread safety: every public
    method holds ``_lock`` (an RLock) for its whole body, including both
    ``_check_rep`` calls, so ``trigger`` is an atomic test-and-set.

    Requires: nothing.
    Effects: creates an empty ledger in which every rule key is armed.
    Returns: a new LedgerState.
    Raises: nothing.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: list[AuditEvent] = []
        self._by_id: dict[str, AuditEvent] = {}
        self._results: dict[str, list[ControlActionResult]] = {}
        self._disarmed: set[str] = set()
        self._check_rep()

    def _check_rep(self) -> None:
        """Asserts every RI clause; raises AssertionError naming the first broken one."""
        ids = [e.event_id for e in self._events]
        _require(all(isinstance(e, AuditEvent) for e in self._events), "1: events are AuditEvents")
        _require(len(ids) == len(set(ids)), "1: event ids are unique")
        _require(set(self._by_id) == set(ids), "2: index holds exactly the event ids")
        _require(all(self._by_id[e.event_id] is e for e in self._events), "2: index points at the events")
        _require(
            all(self._events[i].fired_at <= self._events[i + 1].fired_at for i in range(len(self._events) - 1)),
            "3: events are in time order",
        )
        for event_id, results in self._results.items():
            _require(event_id in self._by_id, f"4: results for unknown event {event_id}")
            _require(bool(results), f"4: result list of {event_id} is non-empty")
            _require(
                all(isinstance(r, ControlActionResult) and r.event_id == event_id for r in results),
                f"4: results filed under {event_id} belong to it",
            )
            allowed = Counter(self._by_id[event_id].actions)
            used = Counter(r.action for r in results)
            _require(all(used[a] <= allowed[a] for a in used), f"5: results of {event_id} match its actions")
        _require(all(isinstance(k, str) and k for k in self._disarmed), "6: rule keys are non-empty strs")

    # ------------------------------------------------------------ events

    def append_event(self, event: AuditEvent) -> None:
        """Appends one audit event to the ledger.

        Requires: ``event`` is an AuditEvent with a new id, fired no earlier
            than the last appended event.
        Effects: adds ``event`` at the end of the history.
        Returns: None.
        Raises: TypeError if ``event`` is not an AuditEvent; ValueError for a
            duplicate id or an event older than the last one. The ledger is
            unchanged on error.
        """
        with self._lock:
            self._check_rep()
            try:
                if not isinstance(event, AuditEvent):
                    raise TypeError(f"expected an AuditEvent, got {type(event).__name__}")
                if event.event_id in self._by_id:
                    raise ValueError(f"event id {event.event_id!r} is already in the ledger")
                if self._events and event.fired_at < self._events[-1].fired_at:
                    raise ValueError("the ledger is append-only: event is older than the last one")
                self._events.append(event)
                self._by_id[event.event_id] = event
            finally:
                self._check_rep()

    def event(self, event_id: str) -> AuditEvent:
        """Looks up one event.

        Requires: nothing.
        Effects: none.
        Returns: the event with id ``event_id``.
        Raises: KeyError if there is none.
        """
        with self._lock:
            self._check_rep()
            try:
                return self._by_id[event_id]
            finally:
                self._check_rep()

    def events(self) -> tuple[AuditEvent, ...]:
        """Lists the whole history.

        Requires: nothing.
        Effects: none.
        Returns: a new tuple of all events, oldest first.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._lock:
            self._check_rep()
            try:
                return tuple(self._events)
            finally:
                self._check_rep()

    def __len__(self) -> int:
        """Counts the events.

        Requires: nothing.
        Effects: none.
        Returns: the number of events in the ledger.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._lock:
            self._check_rep()
            try:
                return len(self._events)
            finally:
                self._check_rep()

    # ------------------------------------------------------------ results

    def record_result(self, result: ControlActionResult) -> None:
        """Records the outcome of carrying out one action of an event.

        Requires: ``result.event_id`` names an event in the ledger;
            ``result.action`` is one of its actions that is still pending.
        Effects: appends ``result`` to the event's results.
        Returns: None.
        Raises: TypeError if ``result`` is not a ControlActionResult;
            ValueError for an unknown event, an action the event does not
            have, or an action already resolved. The ledger is unchanged on
            error.
        """
        with self._lock:
            self._check_rep()
            try:
                if not isinstance(result, ControlActionResult):
                    raise TypeError(f"expected a ControlActionResult, got {type(result).__name__}")
                event = self._by_id.get(result.event_id)
                if event is None:
                    raise ValueError(f"no event {result.event_id!r} in the ledger")
                if result.action not in event.actions:
                    raise ValueError(f"event {event.event_id} has no action {result.action}")
                done = sum(1 for r in self._results.get(event.event_id, []) if r.action == result.action)
                if done >= event.actions.count(result.action):
                    raise ValueError(f"action {result.action} of {event.event_id} is already resolved")
                self._results.setdefault(event.event_id, []).append(result)
            finally:
                self._check_rep()

    def results_for(self, event_id: str) -> tuple[ControlActionResult, ...]:
        """Lists the recorded results of one event.

        Requires: nothing.
        Effects: none.
        Returns: a new tuple of the event's results, in recording order.
        Raises: KeyError if there is no event ``event_id``.
        """
        with self._lock:
            self._check_rep()
            try:
                if event_id not in self._by_id:
                    raise KeyError(event_id)
                return tuple(self._results.get(event_id, ()))
            finally:
                self._check_rep()

    def pending_actions(self, event_id: str) -> tuple[Action, ...]:
        """Lists the actions of one event that have no result yet.

        Requires: nothing.
        Effects: none.
        Returns: the event's actions in rule order, minus one occurrence for
            each recorded result.
        Raises: KeyError if there is no event ``event_id``.
        """
        with self._lock:
            self._check_rep()
            try:
                event = self._by_id[event_id]
                resolved = Counter(r.action for r in self._results.get(event_id, ()))
                pending: list[Action] = []
                for action in event.actions:
                    if resolved[action]:
                        resolved[action] -= 1
                    else:
                        pending.append(action)
                return tuple(pending)
            finally:
                self._check_rep()

    # ------------------------------------------------------------ edge trigger

    def trigger(self, rule_key: str, condition: bool) -> bool:
        """Edge-triggers a rule: fires once, re-arms when its condition is false.

        Requires: ``rule_key`` is a non-empty str naming a rule (optionally
            qualified, e.g. by an entity); ``condition`` is the rule's
            level-triggered result for the current record.
        Effects: if ``condition`` is True, disarms the key; if False, arms it.
            The test and the update are one atomic step.
        Returns: True iff ``condition`` is True and the key was armed.
        Raises: TypeError if ``condition`` is not a bool; ValueError if
            ``rule_key`` is empty (TypeError if it is not a str).
        """
        with self._lock:
            self._check_rep()
            try:
                if not isinstance(rule_key, str):
                    raise TypeError("rule_key must be a str")
                if not rule_key:
                    raise ValueError("rule_key must not be empty")
                if not isinstance(condition, bool):
                    raise TypeError("condition must be a bool")
                if not condition:
                    self._disarmed.discard(rule_key)
                    return False
                fired = rule_key not in self._disarmed
                self._disarmed.add(rule_key)
                return fired
            finally:
                self._check_rep()

    def is_armed(self, rule_key: str) -> bool:
        """Reports whether a rule would fire on its next true condition.

        Requires: nothing.
        Effects: none.
        Returns: True iff ``rule_key`` is not disarmed.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._lock:
            self._check_rep()
            try:
                return rule_key not in self._disarmed
            finally:
                self._check_rep()
