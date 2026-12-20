"""Service-owned monitor for continuous external stream processing.

The monitor owns one long-lived ``LedgerwiseRuntime`` for an external source so
window functions keep their history between records. It polls the source on a
background thread, submits each record through the existing runtime path, and
publishes only frozen, detached snapshots. Streamlit never receives a runtime,
worker, queue, ledger or thread.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ledgerwise.agents.investigator_agent import InvestigatorAgent, InvestigatorModel, OfflineBackend
from ledgerwise.agents.runtime import LedgerwiseRuntime
from ledgerwise.dashboard.model import DashboardData
from ledgerwise.dashboard.service import build_dashboard_data
from ledgerwise.domain.records import ActionStatus, TelemetryRecord
from ledgerwise.dsl.ast import TargetedAction, Verb
from ledgerwise.streaming.simulator import StreamSimulator
from ledgerwise.streaming.source import StreamSource

_DEFAULT_START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
_MAX_ALERTS = 200
_MAX_ERRORS = 50


@dataclass(frozen=True, slots=True)
class Alert:
    """One new alert derived from a published dashboard snapshot.

    Requires: ``key``, ``kind``, ``severity``, ``title`` and ``detail`` are
        non-empty strs; ``at`` is timezone-aware.
    Effects: none; immutable value.
    Returns: an alert suitable for read-only display.
    Raises: nothing explicitly; field types are not revalidated.
    """

    key: str
    kind: str
    severity: str
    title: str
    detail: str
    at: datetime


class StreamMonitor:
    """Polls a ``StreamSource`` and publishes detached dashboard snapshots.

    Requires: ``source`` is a ``StreamSource``; ``interval`` and
        ``batch_size`` are positive; ``out_dir`` is path-like; ``model`` is
        None or an ``InvestigatorModel``.
    Effects: creates a runtime and investigator; no thread runs until
        ``start`` or ``poll_once`` is called.
    Returns: a monitor whose ``latest``, ``alerts`` and ``errors`` are safe
        for a read-only UI.
    Raises: TypeError/ValueError for invalid constructor arguments.
    """

    def __init__(
        self,
        source: StreamSource,
        *,
        interval: float = 1.0,
        batch_size: int = 100,
        out_dir: Path | str = Path("out/charts"),
        model: InvestigatorModel | None = None,
    ) -> None:
        if not isinstance(source, StreamSource):
            raise TypeError("source must be a StreamSource")
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
            raise ValueError("interval must be a positive number")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive int")

        backend = OfflineBackend(out_dir=out_dir)
        investigator = InvestigatorAgent(backend, model=model)
        self._runtime = LedgerwiseRuntime(StreamSimulator(_DEFAULT_START), investigator=investigator)
        self._source = source
        self._interval = float(interval)
        self._batch_size = batch_size

        self._lock = threading.RLock()
        self._poll_lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._runtime_started = False
        self._stopped = False
        self._closed = False

        self._latest: DashboardData | None = None
        self._alerts: deque[Alert] = deque(maxlen=_MAX_ALERTS)
        self._seen_alerts: set[str] = set()
        self._errors: deque[str] = deque(maxlen=_MAX_ERRORS)
        self._last_poll_at: datetime | None = None

    def start(self) -> None:
        """Starts the background polling thread.

        Requires: the monitor has not been stopped.
        Effects: starts one daemon thread; later polls start the runtime.
        Returns: ``None``.
        Raises: ``RuntimeError`` if the monitor was already stopped.
        """
        with self._lock:
            if self._stopped:
                raise RuntimeError("the monitor has been stopped")
            if self._thread is not None and self._thread.is_alive():
                return
            self._wake.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="ledgerwise-stream-monitor",
                daemon=True,
            )
            self._thread.start()

    def refresh(self) -> None:
        """Wakes the polling thread for an immediate poll.

        Requires: nothing.
        Effects: sets the wake event; harmless if the thread is not running.
        Returns: ``None``.
        Raises: nothing.
        """
        self._wake.set()

    def poll_once(self) -> int:
        """Performs one synchronous poll and publishes the resulting snapshot.

        Requires: the monitor has not been stopped.
        Effects: starts the runtime if needed, submits new records through
            ``LedgerwiseRuntime.submit``, and publishes a frozen DTO.
        Returns: the number of records submitted in this poll.
        Raises: ``RuntimeError`` if the monitor has been stopped.
        """
        with self._poll_lock:
            with self._lock:
                if self._stopped:
                    raise RuntimeError("the monitor has been stopped")
                if not self._runtime_started:
                    self._runtime.start()
                    self._runtime_started = True

            try:
                result = self._source.poll(self._batch_size)
            except Exception as exc:  # a bad source must not kill the dashboard
                self._record_error(f"source poll failed: {type(exc).__name__}: {exc}")
                result = None

            if result is not None:
                for message in result.errors:
                    self._record_error(message)
                for record in result.records:
                    with self._lock:
                        if self._stopped:
                            break
                    try:
                        self._runtime.submit(record)
                    except Exception as exc:
                        self._record_error(f"{record.record_id}: {type(exc).__name__}: {exc}")
                        with self._lock:
                            self._stopped = True
                        break

            self._publish()
            with self._lock:
                self._last_poll_at = datetime.now(UTC)
            return len(result.records) if result is not None else 0

    def stop(self) -> None:
        """Stops the polling thread and drains the runtime.

        Requires: nothing.
        Effects: requests shutdown, joins the thread, stops the runtime and
            closes the source. Repeated calls are harmless.
        Returns: ``None``.
        Raises: nothing intentionally.
        """
        with self._lock:
            self._wake.set()
            thread = self._thread
            runtime_started = self._runtime_started
            self._stopped = True
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if runtime_started:
            self._runtime.stop()
            self._runtime.join(timeout=2.0)
        with self._lock:
            if not self._closed:
                self._source.close()
                self._closed = True

    def latest(self) -> DashboardData | None:
        """Returns the most recently published snapshot.

        Requires: nothing.
        Effects: none.
        Returns: the frozen ``DashboardData``, or ``None`` before the first poll.
        Raises: nothing.
        """
        with self._lock:
            return self._latest

    def alerts(self, limit: int = 20) -> tuple[Alert, ...]:
        """Returns the newest alerts derived from published snapshots.

        Requires: ``limit`` is a positive int.
        Effects: none.
        Returns: at most ``limit`` alerts, newest last.
        Raises: ``ValueError`` if ``limit`` is not positive.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive int")
        with self._lock:
            return tuple(self._alerts)[-limit:]

    def errors(self) -> tuple[str, ...]:
        """Returns diagnostics from source and submission failures.

        Requires: nothing.
        Effects: none.
        Returns: the newest diagnostics, newest last.
        Raises: nothing.
        """
        with self._lock:
            return tuple(self._errors)

    def is_running(self) -> bool:
        """Reports whether the polling thread is alive.

        Requires: nothing.
        Effects: none.
        Returns: ``True`` iff the background thread is alive.
        Raises: nothing.
        """
        with self._lock:
            thread = self._thread
            return thread is not None and thread.is_alive()

    def last_poll_at(self) -> datetime | None:
        """Returns the UTC time of the last completed poll.

        Requires: nothing.
        Effects: none.
        Returns: a timezone-aware ``datetime``, or ``None`` before the first poll.
        Raises: nothing.
        """
        with self._lock:
            return self._last_poll_at

    def _loop(self) -> None:
        while True:
            with self._lock:
                if self._stopped:
                    return
            try:
                self.poll_once()
            except RuntimeError:
                return
            self._wake.wait(self._interval)
            self._wake.clear()

    def _record_error(self, message: str) -> None:
        with self._lock:
            self._errors.append(message)

    def _publish(self) -> None:
        data = build_dashboard_data(self._runtime)
        now = datetime.now(UTC)
        with self._lock:
            self._latest = data
            for alert in _derive_alerts(data, self._seen_alerts, now):
                self._alerts.append(alert)


def _derive_alerts(data: DashboardData, seen: set[str], now: datetime) -> tuple[Alert, ...]:
    fired_at = {event.event_id: event.fired_at for event in data.events}
    found: list[Alert] = []

    for notice in data.notifications:
        key = (
            f"notification:{notice.event_id}:{notice.verb.value}:"
            f"{notice.severity.value if notice.severity else ''}:{notice.message}"
        )
        if key in seen:
            continue
        seen.add(key)
        found.append(
            Alert(
                key,
                "notification",
                notice.severity.value if notice.severity else "info",
                notice.verb.value.upper(),
                f"{notice.channel}: {notice.message}",
                fired_at.get(notice.event_id, now),
            )
        )

    for result in data.action_results:
        action = result.action
        if not (
            isinstance(action, TargetedAction)
            and action.verb is Verb.ESCALATE
            and result.status is ActionStatus.EXECUTED
        ):
            continue
        key = f"escalation:{result.event_id}:{result.detail}"
        if key in seen:
            continue
        seen.add(key)
        found.append(
            Alert(
                key,
                "escalation",
                "high",
                "ESCALATE",
                result.detail,
                fired_at.get(result.event_id, now),
            )
        )

    for failure in data.failures:
        key = (
            f"failure:{failure.event_id}:{failure.record_id}:"
            f"{failure.error_type}:{failure.message}"
        )
        if key in seen:
            continue
        seen.add(key)
        found.append(
            Alert(
                key,
                "failure",
                "error",
                failure.error_type,
                f"{failure.worker.value}: {failure.message}",
                now,
            )
        )

    return tuple(found)
