"""WindowStore: per-stream record history with real sliding-window functions.

It implements the Assignment 2 ``WindowFunctions`` protocol, so
``Evaluator(WindowStore())`` evaluates LedgerPolicy rules against real
history instead of the fixed demo values.
"""

from __future__ import annotations

import bisect
import statistics
import threading
from collections.abc import Mapping
from datetime import datetime, timedelta

from ledgerwise.dsl.ast import FuncCall, FuncName, Stream
from ledgerwise.domain.records import TelemetryRecord


def _require(condition: bool, clause: str) -> None:
    if not condition:
        raise AssertionError(f"WindowStore rep invariant violated: {clause}")


def _timestamp(record: TelemetryRecord) -> datetime:
    return record.timestamp


class WindowStore:
    """A thread-safe history of telemetry records, one timeline per stream.

    Window semantics (for a call ``f(..., w)`` evaluated on record ``r`` at
    time ``t``): the *baseline* is every stored record of the stream with a
    timestamp in ``(t - w, t]``, except ``r`` itself (matched by id), so a
    record is never compared with itself.

    - ``avg``, ``sum``, ``count``, ``stddev``: over the baseline's values of
      the metric. ``stddev`` is the population standard deviation. An empty
      baseline gives ``sum = count = 0``; ``avg`` and ``stddev`` raise.
    - ``pct_change``: ``(r[m] - earliest) / earliest * 100``, where
      ``earliest`` is the oldest baseline value of ``m``.
    - ``count_same``: 1 (for ``r``) plus the baseline records equal to ``r``
      in every listed field.
    - ``count`` counts records that have the metric, whatever its type; the
      other functions need numeric (int, float or bool) values.

    Abstraction Function (AF):
        AF(_buckets, _ids, _retention) = for each stream ``s``, the
        chronological history ``_buckets[s]`` of records that arrived on
        ``s`` and are still retained; ``_retention`` (if not None) is how
        far behind a stream's newest record history is kept.

    Representation Invariant (RI):
        1. ``_buckets`` has exactly one list per Stream member.
        2. Every element of ``_buckets[s]`` is a TelemetryRecord whose
           ``stream`` is ``s``.
        3. Each ``_buckets[s]`` is sorted by timestamp (non-decreasing).
        4. Record ids are unique across all buckets, and ``_ids`` is exactly
           the set of those ids.
        5. ``_retention`` is None or a positive timedelta.
        6. If ``_retention`` is set, every record of ``_buckets[s]`` is newer
           than ``newest(s) - _retention``.

    Safety from rep exposure: all fields are private; observers return
    tuples of immutable records, never the internal lists; ``add`` stores the
    caller's record, which is immutable, so the caller keeps no handle on the
    rep. Thread safety: every public method holds ``_lock`` (an RLock) for
    its whole body, including both ``_check_rep`` calls.

    Requires: ``retention`` is None or a positive timedelta.
    Effects: creates an empty store.
    Returns: a new WindowStore.
    Raises: TypeError if ``retention`` is not a timedelta or None;
        ValueError if it is not positive.
    """

    def __init__(self, retention: timedelta | None = None) -> None:
        if retention is not None and not isinstance(retention, timedelta):
            raise TypeError("retention must be a timedelta or None")
        if retention is not None and retention <= timedelta(0):
            raise ValueError("retention must be positive")
        self._lock = threading.RLock()
        self._buckets: dict[Stream, list[TelemetryRecord]] = {s: [] for s in Stream}
        self._ids: set[str] = set()
        self._retention = retention
        self._check_rep()

    def _check_rep(self) -> None:
        """Asserts every RI clause; raises AssertionError naming the first broken one."""
        _require(set(self._buckets) == set(Stream), "1: one bucket per stream")
        seen: set[str] = set()
        for stream, bucket in self._buckets.items():
            _require(isinstance(bucket, list), "1: buckets are lists")
            for record in bucket:
                _require(isinstance(record, TelemetryRecord), "2: bucket holds TelemetryRecords")
                _require(record.stream is stream, f"2: record {record.record_id} in the {stream.value} bucket")
                _require(record.record_id not in seen, f"4: duplicate id {record.record_id}")
                seen.add(record.record_id)
            _require(
                all(bucket[i].timestamp <= bucket[i + 1].timestamp for i in range(len(bucket) - 1)),
                f"3: {stream.value} bucket is sorted by time",
            )
            if self._retention is not None and bucket:
                cutoff = bucket[-1].timestamp - self._retention
                _require(bucket[0].timestamp > cutoff, f"6: {stream.value} holds only retained records")
        _require(self._ids == seen, "4: _ids matches the stored ids")
        _require(
            self._retention is None
            or (isinstance(self._retention, timedelta) and self._retention > timedelta(0)),
            "5: retention is None or positive",
        )

    # ------------------------------------------------------------ mutators

    def add(self, record: TelemetryRecord) -> None:
        """Stores one arriving record in its stream's timeline.

        Requires: ``record`` is a TelemetryRecord whose id is not stored yet.
            Records may arrive out of time order.
        Effects: inserts ``record`` in time order (after records with an
            equal timestamp); then, if retention is set, drops the stream's
            records at or older than ``newest - retention`` (which may be
            ``record`` itself, if it is that old).
        Returns: None.
        Raises: TypeError if ``record`` is not a TelemetryRecord; ValueError
            if its id is already stored. The store is unchanged on error.
        """
        with self._lock:
            self._check_rep()
            try:
                if not isinstance(record, TelemetryRecord):
                    raise TypeError(f"expected a TelemetryRecord, got {type(record).__name__}")
                if record.record_id in self._ids:
                    raise ValueError(f"record id {record.record_id!r} is already stored")
                bucket = self._buckets[record.stream]
                bisect.insort_right(bucket, record, key=_timestamp)
                self._ids.add(record.record_id)
                if self._retention is not None:
                    cutoff = bucket[-1].timestamp - self._retention
                    stale = bisect.bisect_right(bucket, cutoff, key=_timestamp)
                    for old in bucket[:stale]:
                        self._ids.discard(old.record_id)
                    del bucket[:stale]
            finally:
                self._check_rep()

    # ------------------------------------------------------------ observers

    def records(self, stream: Stream) -> tuple[TelemetryRecord, ...]:
        """Lists the retained history of one stream.

        Requires: ``stream`` is a Stream.
        Effects: none.
        Returns: a new tuple of the stream's records, oldest first.
        Raises: KeyError if ``stream`` is not a Stream member.
        """
        with self._lock:
            self._check_rep()
            try:
                return tuple(self._buckets[stream])
            finally:
                self._check_rep()

    def __len__(self) -> int:
        """Counts all retained records.

        Requires: nothing.
        Effects: none.
        Returns: the number of records across all streams.
        Raises: nothing (AssertionError only if the rep is corrupted).
        """
        with self._lock:
            self._check_rep()
            try:
                return len(self._ids)
            finally:
                self._check_rep()

    def value(self, call: FuncCall, stream: Stream, record: Mapping[str, object]) -> float:
        """Computes one window function for the current record (WindowFunctions).

        Requires: ``call`` passed semantic validation (it has a window and
            the right arity); ``record`` is a TelemetryRecord on ``stream``.
            ``record`` need not be stored.
        Effects: none; the store is not changed.
        Returns: the function's value as defined in the class docstring.
        Raises: LookupError when the value cannot be provided: no window,
            wrong arity, a record that is not a TelemetryRecord or is on
            another stream, an empty baseline for avg/stddev/pct_change, a
            pct_change from 0, a non-numeric value, or a metric/field missing
            from the current record where one is needed.
        """
        with self._lock:
            self._check_rep()
            try:
                return self._value(call, stream, record)
            finally:
                self._check_rep()

    # ------------------------------------------------------------ internals

    def _value(self, call: FuncCall, stream: Stream, record: Mapping[str, object]) -> float:
        if not isinstance(record, TelemetryRecord):
            raise LookupError(f"{call} needs a timestamped TelemetryRecord, got {type(record).__name__}")
        if record.stream is not stream:
            raise LookupError(f"record is on {record.stream.value}, the rule watches {stream.value}")
        if call.window is None:
            raise LookupError(f"{call} has no window")
        if call.name is FuncName.COUNT_SAME:
            if len(call.args) < 2:
                raise LookupError(f"{call} needs at least 2 fields")
        elif len(call.args) != 1:
            raise LookupError(f"{call} takes exactly 1 metric")

        baseline = self._baseline(stream, record, timedelta(hours=call.window.hours))
        metric = call.args[0]
        match call.name:
            case FuncName.AVG:
                return statistics.fmean(self._numbers(call, baseline, metric, need_one=True))
            case FuncName.SUM:
                return float(sum(self._numbers(call, baseline, metric)))
            case FuncName.COUNT:
                return float(sum(1 for r in baseline if metric in r))
            case FuncName.STDDEV:
                return statistics.pstdev(self._numbers(call, baseline, metric, need_one=True))
            case FuncName.PCT_CHANGE:
                earliest = self._numbers(call, baseline, metric, need_one=True)[0]
                current = self._number(call, record, metric)
                if earliest == 0:
                    raise LookupError(f"{call} is undefined: the earliest value in the window is 0")
                return (current - earliest) / earliest * 100.0
            case FuncName.COUNT_SAME:
                missing = [f for f in call.args if f not in record]
                if missing:
                    raise LookupError(f"{call}: current record lacks {', '.join(missing)}")
                same = sum(1 for r in baseline if all(f in r and r[f] == record[f] for f in call.args))
                return float(1 + same)
        raise LookupError(f"unsupported window function {call.name}")  # unreachable

    def _baseline(self, stream: Stream, record: TelemetryRecord, width: timedelta) -> list[TelemetryRecord]:
        bucket = self._buckets[stream]
        start, end = record.timestamp - width, record.timestamp
        lo = bisect.bisect_right(bucket, start, key=_timestamp)
        hi = bisect.bisect_right(bucket, end, key=_timestamp)
        return [r for r in bucket[lo:hi] if r.record_id != record.record_id]

    @staticmethod
    def _number(call: FuncCall, record: TelemetryRecord, metric: str) -> float:
        if metric not in record:
            raise LookupError(f"{call}: current record lacks {metric}")
        value = record[metric]
        if not isinstance(value, (int, float)):
            raise LookupError(f"{call}: {metric} is not numeric ({value!r})")
        return float(value)

    def _numbers(
        self, call: FuncCall, records: list[TelemetryRecord], metric: str, need_one: bool = False
    ) -> list[float]:
        values = [self._number(call, r, metric) for r in records if metric in r]
        if need_one and not values:
            raise LookupError(f"{call}: no {metric} values in the window")
        return values
