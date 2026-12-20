"""Pollable external sources for Ledgerwise records.

A ``StreamSource`` yields immutable :class:`TelemetryRecord` values in
ingestion order. ``CsvSource`` tails an append-only CSV file and
``SqliteSource`` reads rows whose ``rowid`` is newer than the last one seen.
Both map each row onto :data:`STREAM_SCHEMAS` exactly, so the runtime sees the
same field contract as the simulator; no business rule is reimplemented here.
"""

from __future__ import annotations

import csv
import math
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from ledgerwise.dsl.ast import Stream
from ledgerwise.dsl.validator import STREAM_SCHEMAS
from ledgerwise.domain.records import Scalar, TelemetryRecord

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SourceError(ValueError):
    """A source row could not be mapped to a telemetry record.

    Requires: ``message`` is a str.
    Effects: none; the message is kept for the audit trail.
    Returns: a ``SourceError``.
    Raises: nothing.
    """


@dataclass(frozen=True, slots=True)
class PollResult:
    """One poll of an external source.

    Requires: ``records`` and ``errors`` are tuples.
    Effects: none; immutable value.
    Returns: valid records in ingestion order and diagnostics for skipped rows.
    Raises: nothing.
    """

    records: tuple[TelemetryRecord, ...]
    errors: tuple[str, ...]


@runtime_checkable
class StreamSource(Protocol):
    """A pollable source of new business records.

    Requires: implementations keep and advance their own cursor.
    Effects: none for the protocol itself.
    Returns: a ``PollResult`` from ``poll`` and ``None`` from ``close``.
    Raises: ``OSError`` or ``ValueError`` for an unusable source.
    """

    def poll(self, limit: int = 100) -> PollResult:
        """Reads at most ``limit`` records not seen by earlier polls.

        Requires: ``limit`` is a positive int.
        Effects: advances the source cursor past every row examined.
        Returns: a ``PollResult`` with valid records and row diagnostics.
        Raises: ``OSError`` or ``ValueError`` if the source cannot be read.
        """
        ...

    def close(self) -> None:
        """Releases any resource held by the source.

        Requires: nothing.
        Effects: closes file or database handles, if any.
        Returns: ``None``.
        Raises: nothing intentionally.
        """
        ...


def _check_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive int")


def _timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value.astimezone(UTC)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"invalid timestamp {value!r}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return parsed.astimezone(UTC)
    raise TypeError(f"timestamp must be a str or datetime, got {type(value).__name__}")


def _scalar(value: object) -> Scalar:
    if value is None:
        raise ValueError("empty field value")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("field value must be finite")
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty field value")
        lowered = text.lower()
        if lowered in {"true", "false"}:
            return lowered == "true"
        try:
            return int(text)
        except ValueError:
            pass
        try:
            number = float(text)
        except ValueError:
            return text
        if not math.isfinite(number):
            raise ValueError("field value must be finite")
        return number
    raise TypeError(f"field value must be int, float, str or bool, got {type(value).__name__}")


def _record_from_row(
    row: Mapping[str, object],
    *,
    stream_column: str,
    id_column: str,
    timestamp_column: str,
) -> TelemetryRecord:
    row = dict(row)
    metadata = {stream_column, id_column, timestamp_column}
    if "rowid" in row:
        metadata.add("rowid")
    missing_metadata = metadata.difference(row)
    if missing_metadata:
        raise SourceError(f"missing metadata column(s): {', '.join(sorted(missing_metadata))}")

    try:
        stream = Stream(str(row[stream_column]).strip())
    except ValueError as exc:
        raise SourceError(f"unknown stream {row[stream_column]!r}") from exc
    record_id = str(row[id_column]).strip()
    if not record_id:
        raise SourceError("record_id must not be empty")
    when = _timestamp(row[timestamp_column])

    raw_fields = {str(key): value for key, value in row.items() if str(key) not in metadata}
    schema = STREAM_SCHEMAS[stream]
    unknown = set(raw_fields).difference(schema)
    if unknown:
        raise SourceError(f"metric column(s) not in {stream.value} schema: {', '.join(sorted(unknown))}")
    absent = schema.difference(raw_fields)
    if absent:
        raise SourceError(f"missing {stream.value} metric column(s): {', '.join(sorted(absent))}")

    fields = {name: _scalar(raw_fields[name]) for name in sorted(schema)}
    return TelemetryRecord(stream, when, record_id, fields)


class CsvSource:
    """Tails an append-only CSV file from its current data-row offset.

    Requires: ``path`` is an existing UTF-8 CSV file with a header row.
    Effects: none at construction; reading advances the row offset.
    Returns: a source whose ``poll`` yields new records in file order.
    Raises: ``FileNotFoundError`` if the file does not exist.
    """

    def __init__(
        self,
        path: Path | str,
        *,
        stream_column: str = "stream",
        id_column: str = "record_id",
        timestamp_column: str = "timestamp",
    ) -> None:
        self._path = Path(path)
        if not self._path.is_file():
            raise FileNotFoundError(f"CSV file not found: {self._path}")
        self._stream_column = stream_column
        self._id_column = id_column
        self._timestamp_column = timestamp_column
        self._rows_read = 0

    def poll(self, limit: int = 100) -> PollResult:
        """Reads the next unread CSV data rows.

        Requires: ``limit`` is a positive int.
        Effects: advances the row offset past every row examined, including
            rows that could not be mapped.
        Returns: a ``PollResult`` with valid records and per-row diagnostics.
        Raises: ``OSError`` or ``SourceError`` if the file has no usable header.
        """
        _check_limit(limit)
        records: list[TelemetryRecord] = []
        errors: list[str] = []
        with self._path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise SourceError("CSV file has no header row")
            for line, row in enumerate(reader, start=2):
                if line - 2 < self._rows_read:
                    continue
                if len(records) >= limit:
                    break
                try:
                    records.append(
                        _record_from_row(
                            row,
                            stream_column=self._stream_column,
                            id_column=self._id_column,
                            timestamp_column=self._timestamp_column,
                        )
                    )
                except (SourceError, TypeError, ValueError, KeyError) as exc:
                    errors.append(f"{self._path}:{line}: {exc}")
                finally:
                    self._rows_read += 1
        return PollResult(tuple(records), tuple(errors))

    def close(self) -> None:
        """Releases the source.

        Requires: nothing.
        Effects: none; the CSV is opened afresh for each poll.
        Returns: ``None``.
        Raises: nothing.
        """
        return None


class SqliteSource:
    """Reads new rows from a SQLite table in ``rowid`` order.

    Requires: ``path`` is an existing SQLite database and all identifiers are
        simple SQL names.
    Effects: opens one query-only connection at construction.
    Returns: a source whose ``poll`` yields new records in ``rowid`` order.
    Raises: ``sqlite3.Error`` if the database cannot be opened.
    """

    def __init__(
        self,
        path: Path | str,
        table: str = "records",
        *,
        stream_column: str = "stream",
        id_column: str = "record_id",
        timestamp_column: str = "timestamp",
    ) -> None:
        self._path = Path(path)
        for name, value in (
            ("table", table),
            ("stream_column", stream_column),
            ("id_column", id_column),
            ("timestamp_column", timestamp_column),
        ):
            if not _IDENTIFIER.fullmatch(value):
                raise ValueError(f"{name} must be a simple SQL identifier")
        self._table = table
        self._stream_column = stream_column
        self._id_column = id_column
        self._timestamp_column = timestamp_column
        self._last_rowid = 0
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def poll(self, limit: int = 100) -> PollResult:
        """Reads rows whose ``rowid`` is newer than the last poll.

        Requires: ``limit`` is a positive int.
        Effects: advances the ``rowid`` cursor past every row examined.
        Returns: a ``PollResult`` with valid records and per-row diagnostics.
        Raises: ``sqlite3.Error`` if the query fails.
        """
        _check_limit(limit)
        statement = (
            f'SELECT rowid, * FROM "{self._table}" '
            f"WHERE rowid > ? ORDER BY rowid LIMIT ?"
        )
        rows = self._conn.execute(statement, (self._last_rowid, limit)).fetchall()
        records: list[TelemetryRecord] = []
        errors: list[str] = []
        for row in rows:
            try:
                records.append(
                    _record_from_row(
                        row,
                        stream_column=self._stream_column,
                        id_column=self._id_column,
                        timestamp_column=self._timestamp_column,
                    )
                )
            except (SourceError, TypeError, ValueError, KeyError) as exc:
                errors.append(f"{self._path}:rowid {row['rowid']}: {exc}")
            finally:
                self._last_rowid = max(self._last_rowid, int(row["rowid"]))
        return PollResult(tuple(records), tuple(errors))

    def close(self) -> None:
        """Closes the SQLite connection.

        Requires: nothing.
        Effects: closes the connection; further polls will fail.
        Returns: ``None``.
        Raises: nothing.
        """
        self._conn.close()
