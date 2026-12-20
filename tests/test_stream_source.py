"""External source partitions for CSV and SQLite record polling.

Testing strategy (equivalence partitions)
-----------------------------------------
CSV:
- append-only tailing: first poll reads new rows, second poll reads only rows
  added after the first; metadata is stripped and schema fields are parsed.
- bad row: an undeclared metric column is reported as a diagnostic and the
  cursor still advances so later rows are not blocked.

SQLite:
- rowid watermark: only rows newer than the last poll are returned.
- identifiers: a non-simple table name is rejected before a connection opens.

Protocol:
- both concrete sources satisfy the runtime-checkable ``StreamSource``.
"""

from __future__ import annotations

import sqlite3

import pytest

from ledgerwise.domain.records import TelemetryRecord
from ledgerwise.dsl.ast import Stream
from ledgerwise.streaming.source import CsvSource, SqliteSource, StreamSource

_HEADER = "stream,record_id,timestamp,amount,vendor_id,overdue_invoices,overdue_amount,is_weekend\n"
_ROW_1 = "payments,PAY-EXT-001,2026-01-05T09:00:00Z,72500,16,2,20000,0\n"
_ROW_2 = "payments,PAY-EXT-002,2026-01-05T10:00:00Z,100,17,2,20000,1\n"


def _sqlite_db(path):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE records (stream TEXT, record_id TEXT, timestamp TEXT, "
        "amount REAL, vendor_id INTEGER, overdue_invoices INTEGER, "
        "overdue_amount REAL, is_weekend INTEGER)"
    )
    conn.execute(
        "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("payments", "PAY-EXT-001", "2026-01-05T09:00:00Z", 72500, 16, 2, 20000, 0),
    )
    conn.commit()
    conn.close()


def test_csv_source_tails_append_only_file(tmp_path) -> None:
    path = tmp_path / "records.csv"
    path.write_text(_HEADER + _ROW_1, encoding="utf-8")
    source = CsvSource(path)

    first = source.poll()
    assert first.errors == ()
    assert len(first.records) == 1
    record = first.records[0]
    assert isinstance(record, TelemetryRecord)
    assert record.stream is Stream.PAYMENTS
    assert record.record_id == "PAY-EXT-001"
    assert record["amount"] == 72500
    assert record["is_weekend"] == 0
    assert set(record.fields) == {"amount", "vendor_id", "overdue_invoices", "overdue_amount", "is_weekend"}

    path.write_text(_HEADER + _ROW_1 + _ROW_2, encoding="utf-8")
    second = source.poll()
    assert [r.record_id for r in second.records] == ["PAY-EXT-002"]
    assert source.poll().records == ()
    assert isinstance(source, StreamSource)
    source.close()


def test_csv_source_reports_bad_row_and_keeps_reading(tmp_path) -> None:
    path = tmp_path / "records.csv"
    bad_row = _ROW_1.replace("2026-01-05T09:00:00Z", "not-a-date")
    path.write_text(_HEADER + bad_row + _ROW_2, encoding="utf-8")
    source = CsvSource(path)

    result = source.poll()
    assert len(result.errors) == 1
    assert "invalid timestamp" in result.errors[0]
    assert [record.record_id for record in result.records] == ["PAY-EXT-002"]
    assert source.poll().records == ()


def test_csv_source_rejects_undeclared_metric_column(tmp_path) -> None:
    path = tmp_path / "records.csv"
    path.write_text(_HEADER.rstrip() + ",extra\n" + _ROW_1.rstrip() + ",oops\n", encoding="utf-8")
    source = CsvSource(path)

    result = source.poll()
    assert result.records == ()
    assert any("not in payments schema" in message for message in result.errors)


def test_sqlite_source_uses_rowid_watermark(tmp_path) -> None:
    path = tmp_path / "records.db"
    _sqlite_db(path)
    source = SqliteSource(path)

    first = source.poll()
    assert first.errors == ()
    assert [r.record_id for r in first.records] == ["PAY-EXT-001"]

    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("payments", "PAY-EXT-002", "2026-01-05T10:00:00Z", 100, 17, 2, 20000, 1),
    )
    conn.commit()
    conn.close()

    second = source.poll()
    assert [r.record_id for r in second.records] == ["PAY-EXT-002"]
    assert source.poll().records == ()
    assert isinstance(source, StreamSource)
    source.close()


def test_sqlite_source_rejects_unsafe_identifier(tmp_path) -> None:
    path = tmp_path / "records.db"
    with pytest.raises(ValueError, match="table must be a simple SQL identifier"):
        SqliteSource(path, "records; DROP TABLE records")
