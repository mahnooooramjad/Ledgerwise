"""The investigator agent: answers DRILLDOWN <metric> and EXPLAIN with evidence.

When a rule fires with ``DRILLDOWN gross_margin`` or ``EXPLAIN``, the agent
runs a bounded tool loop. A model (the deterministic ``PlannerModel`` by
default, or a ``ScriptedModel`` in tests) picks tools each round; the
agent runs them and feeds the results back, until the model answers or
``max_tool_rounds`` is used up. That loop follows the analyst subgraph of
TradingAgents v0.7.1: after the last allowed round the model gets one
wrap-up turn, and that turn ends the loop whatever it asks for.

The tools are the four of the ai-business-analyst reference project, ported
to run offline and deterministically behind the ``InvestigatorBackend``
protocol:

* ``query_sql``: read-only SQL over the business tables (its sql_tool).
* ``analyze``: a closed set of pandas operations (group_by, filter, top_n,
  describe) instead of a free-form Python REPL, so no model output is ever
  executed as code.
* ``search_documents``: TF-IDF search over local audit SOPs instead of an
  embedding store that needs an API key (its rag_tool).
* ``make_chart``: a PNG chart rendered with matplotlib's Agg backend (its
  chart_tool).

A fifth tool, ``trace_root_causes``, is the Step 2 recursive search over
the metric dependency graph. Nothing here imports the reference project,
LangChain or any network client.
"""

from __future__ import annotations

import math
import operator
import re
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, runtime_checkable

import matplotlib

matplotlib.use("Agg")

import pandas as pd  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from ledgerwise.agents.narrative import Narrative  # noqa: E402
from ledgerwise.domain.records import AuditEvent  # noqa: E402
from ledgerwise.dsl.ast import Action, SimpleAction, Stream, TargetedAction, Verb  # noqa: E402
from ledgerwise.routing.escalation_router import (  # noqa: E402
    MetricDependencyGraph,
    RootCauseTrace,
    trace_root_causes,
)

#: The relational tables of the offline warehouse, one per stream, in
#: stream order: sales, inventory, payments, approvals, returns, customers.
TABLES: tuple[str, ...] = (
    "sales_transactions",
    "inventory_stock",
    "vendor_payments",
    "approval_requests",
    "customer_returns",
    "customer_accounts",
)

#: Tables ``analyze`` may load: the six above plus the daily metric history.
ANALYSIS_TABLES: frozenset[str] = frozenset(TABLES) | {"metric_daily"}

#: Which metric EXPLAIN investigates for a rule on each stream.
EXPLAIN_SUBJECTS: Mapping[Stream, str] = MappingProxyType(
    {
        Stream.SALES: "revenue",
        Stream.INVENTORY: "stock_level",
        Stream.PAYMENTS: "amount",
        Stream.APPROVALS: "amount",
        Stream.RETURNS: "refund_rate",
        Stream.CUSTOMERS: "active_customers",
    }
)

#: How Ledgerwise's metrics drive one another.
DEFAULT_METRIC_GRAPH = MetricDependencyGraph(
    {
        "gross_margin": ("revenue", "unit_cost"),
        "revenue": ("units_sold", "avg_price"),
        "units_sold": ("active_customers", "stockout_days"),
        "unit_cost": ("raw_cotton_price", "freight_rate"),
        "refund_rate": ("refund_amount", "units_sold"),
        "stock_level": ("units_sold", "reorder_point"),
        "amount": (),
    }
)

#: A metric whose latest value is this many percent off its prior mean is
#: anomalous.
ANOMALY_THRESHOLD_PCT = 10.0

#: Latest value of every metric against the mean of the days before it.
METRIC_MOVEMENT_SQL = (
    "WITH last_day AS (SELECT MAX(day) AS day FROM metric_daily), "
    "latest AS (SELECT metric, value FROM metric_daily WHERE day = (SELECT day FROM last_day)), "
    "base AS (SELECT metric, AVG(value) AS mean FROM metric_daily "
    "WHERE day < (SELECT day FROM last_day) GROUP BY metric) "
    "SELECT latest.metric AS metric, ROUND(100.0 * (latest.value - base.mean) / base.mean, 2) AS pct_change "
    "FROM latest JOIN base ON base.metric = latest.metric ORDER BY latest.metric"
)

_IDENTIFIER = re.compile(r"[a-z_][a-z_0-9]*")

type Cell = int | float | str | bytes | None


class ToolError(Exception):
    """A tool refused or failed a request (bad SQL, unknown table, no data).

    Requires: message is a str.
    Effects: creates the exception.
    Returns: a new ToolError.
    Raises: nothing.
    """


# ============================================================ value types


@dataclass(frozen=True, slots=True)
class QueryResult:
    """A table of results: column names and rows of plain Python values.

    Requires: columns is a tuple of strs; rows is a tuple of tuples, each
        as long as columns.
    Effects: creates an immutable result.
    Returns: a new QueryResult.
    Raises: TypeError if columns, rows or a row is not a tuple; ValueError
        if a row's length differs from the number of columns.
    """

    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.columns, tuple) or not all(isinstance(c, str) for c in self.columns):
            raise TypeError("columns must be a tuple of strs")
        if not isinstance(self.rows, tuple) or not all(isinstance(r, tuple) for r in self.rows):
            raise TypeError("rows must be a tuple of tuples")
        for row in self.rows:
            if len(row) != len(self.columns):
                raise ValueError(f"row {row!r} has {len(row)} values for {len(self.columns)} columns")

    def column(self, name: str) -> tuple[Cell, ...]:
        """Requires: nothing.
        Returns: the values of column ``name``, one per row.
        Raises: KeyError if there is no such column.
        """
        if name not in self.columns:
            raise KeyError(name)
        index = self.columns.index(name)
        return tuple(row[index] for row in self.rows)

    def __len__(self) -> int:
        return len(self.rows)


class Operation(Enum):
    """The closed set of pandas operations ``analyze`` can run.

    Requires: nothing; members are fixed.
    Effects: none; members are immutable singletons.
    Returns: not applicable (an enumeration).
    Raises: ValueError when looked up by an unknown value.
    """

    GROUP_BY = "group_by"
    FILTER = "filter"
    TOP_N = "top_n"
    DESCRIBE = "describe"


#: Aggregates allowed in GROUP_BY.
AGGREGATES: frozenset[str] = frozenset({"sum", "mean", "count", "min", "max"})

#: Comparators allowed in FILTER.
COMPARATORS: Mapping[str, Callable[[object, object], object]] = MappingProxyType(
    {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq, "!=": operator.ne}
)


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    """One pandas operation over one table, described as data.

    GROUP_BY needs ``by``, ``column`` and an ``agg`` in AGGREGATES; FILTER
    needs ``column``, a ``comparator`` in COMPARATORS and a ``value``;
    TOP_N needs ``column`` and ``n >= 1``; DESCRIBE takes an optional
    ``column``. ``operation`` may be given as its string value.

    Requires: the fields an operation needs, as above.
    Effects: converts a string operation to an Operation.
    Returns: a new, immutable AnalysisRequest.
    Raises: ValueError for an unknown operation, a missing field, an
        unknown aggregate or comparator, or n < 1.
    """

    table: str
    operation: Operation | str
    column: str | None = None
    by: str | None = None
    agg: str = "sum"
    comparator: str | None = None
    value: int | float | str | None = None
    n: int = 5

    def __post_init__(self) -> None:
        if not isinstance(self.table, str) or not self.table:
            raise ValueError("table must be a non-empty str")
        object.__setattr__(self, "operation", Operation(self.operation))
        op = self.operation
        if op is not Operation.DESCRIBE and not self.column:
            raise ValueError(f"{op.value} needs a column")
        if op is Operation.GROUP_BY:
            if not self.by:
                raise ValueError("group_by needs by")
            if self.agg not in AGGREGATES:
                raise ValueError(f"aggregate must be one of {sorted(AGGREGATES)}")
        elif op is Operation.FILTER:
            if self.comparator not in COMPARATORS:
                raise ValueError(f"comparator must be one of {list(COMPARATORS)}")
            if self.value is None:
                raise ValueError("filter needs a value")
        elif op is Operation.TOP_N:
            if isinstance(self.n, bool) or not isinstance(self.n, int) or self.n < 1:
                raise ValueError("n must be a whole number >= 1")


@dataclass(frozen=True, slots=True)
class SopDocument:
    """A standard operating procedure the investigator can cite.

    Requires: doc_id, title and body are non-empty strs.
    Effects: creates an immutable document.
    Returns: a new SopDocument.
    Raises: ValueError if a field is empty or not a str.
    """

    doc_id: str
    title: str
    body: str

    def __post_init__(self) -> None:
        for name in ("doc_id", "title", "body"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty str")


@dataclass(frozen=True, slots=True)
class DocumentHit:
    """One search result: which SOP matched, how well, and the best sentence.

    Requires: score > 0; the other fields are strs.
    Effects: creates an immutable hit.
    Returns: a new DocumentHit.
    Raises: nothing (values are produced by the backend).
    """

    doc_id: str
    title: str
    score: float
    excerpt: str


#: The company's audit and analysis procedures, searchable offline.
AUDIT_SOPS: tuple[SopDocument, ...] = (
    SopDocument(
        "SOP-01",
        "Authority Limits and Escalation",
        "Every approval must stay within the approver's authority limit. "
        "An approval above the limit is escalated to internal audit. "
        "Payments above 50000 are escalated up the chain: finance manager, then VP finance, then CFO. "
        "If an approver is unavailable the escalation passes to the next level of authority.",
    ),
    SopDocument(
        "SOP-02",
        "Duplicate Payment Control",
        "A duplicate payment is the same vendor paid the same amount more than once within seven days. "
        "Hold every suspected duplicate payment before release. "
        "Accounts payable compares the vendor invoice number and confirms with the vendor before paying again.",
    ),
    SopDocument(
        "SOP-03",
        "Inventory Reorder Procedure",
        "When stock falls below the reorder point, procurement raises a purchase order to restock. "
        "The standard reorder quantity is 200 units unless the buyer overrides it. "
        "Stock with no sale for 90 days is reviewed for markdown.",
    ),
    SopDocument(
        "SOP-04",
        "Refund Handling and Suspension",
        "Automatic refunds are suspended when the refund rate doubles against its 30 day mean "
        "or more than 50 refunds post in one day. "
        "During a suspension every refund needs manual review by customer service.",
    ),
    SopDocument(
        "SOP-05",
        "Data Quality and Quarantine",
        "A sales record with missing fields is quarantined and excluded from analysis. "
        "The data team repairs the source extract and replays the quarantined record.",
    ),
    SopDocument(
        "SOP-06",
        "Gross Margin Review",
        "When gross margin falls, review unit cost drivers first: raw cotton price and freight rate. "
        "Then review revenue drivers: units sold, average price and stockout days. "
        "Report the cost movement to the CFO with a chart of each driver.",
    ),
)

_STOPWORDS = frozenset(
    "a an and are at be before by each every for from in is it its more no of on or than the then to "
    "unless when with within".split()
)


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


def _sanitize_filename(value: str) -> str:
    # Ported from ai-business-analyst's chart_tool: keep names portable.
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in value)
    return cleaned.strip("_") or "chart"


def _plain(value: object) -> Cell:
    if hasattr(value, "item"):
        value = value.item()  # numpy scalar -> Python scalar
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (int, float, str, bytes)) or value is None:
        return value
    return str(value)


def _from_frame(frame: pd.DataFrame) -> QueryResult:
    rows = tuple(tuple(_plain(v) for v in row) for row in frame.itertuples(index=False, name=None))
    return QueryResult(tuple(str(c) for c in frame.columns), rows)


# ============================================================ backend protocol


@runtime_checkable
class InvestigatorBackend(Protocol):
    """The four tools the investigator can call.

    Requires: implementations make no state-changing calls to the data.
    Effects: none (a protocol).
    Returns: not applicable.
    Raises: not applicable.
    """

    def query_sql(self, sql: str) -> QueryResult:
        """Requires: sql is one read-only statement.
        Returns: the statement's result.
        Raises: ToolError if the statement is refused or fails.
        """
        ...

    def analyze(self, request: AnalysisRequest) -> QueryResult:
        """Requires: request names a known table and columns.
        Returns: the result of the operation.
        Raises: ToolError for an unknown table or column.
        """
        ...

    def search_documents(self, query: str, k: int = 3) -> tuple[DocumentHit, ...]:
        """Requires: k >= 1.
        Returns: at most k matching documents, best first.
        Raises: ValueError if k < 1.
        """
        ...

    def make_chart(self, title: str, data: QueryResult, x: str, y: str) -> Path:
        """Requires: data has columns x and y and at least one row.
        Effects: writes a PNG file.
        Returns: the file's path.
        Raises: ToolError if the data cannot be charted.
        """
        ...


# ============================================================ offline backend


def _seed(conn: sqlite3.Connection, documents: tuple[SopDocument, ...]) -> None:
    conn.executescript(
        """
        CREATE TABLE sales_transactions (txn_id TEXT PRIMARY KEY, day INTEGER, region TEXT, product TEXT,
            units INTEGER, revenue REAL, unit_cost REAL, gross_margin REAL);
        CREATE TABLE inventory_stock (sku TEXT PRIMARY KEY, warehouse TEXT, stock_level INTEGER,
            reorder_point INTEGER, days_since_last_sale INTEGER, stock_value REAL);
        CREATE TABLE vendor_payments (payment_id TEXT PRIMARY KEY, day INTEGER, vendor_id INTEGER,
            amount REAL, is_weekend INTEGER, status TEXT);
        CREATE TABLE approval_requests (request_id TEXT PRIMARY KEY, approver TEXT, amount REAL,
            approver_limit REAL);
        CREATE TABLE customer_returns (return_id TEXT PRIMARY KEY, day INTEGER, customer_id TEXT,
            product TEXT, refund_amount REAL, refund_rate REAL);
        CREATE TABLE customer_accounts (customer_id TEXT PRIMARY KEY, region TEXT, active INTEGER,
            last_order_day INTEGER);
        CREATE TABLE metric_daily (day INTEGER, metric TEXT, value REAL, PRIMARY KEY (day, metric));
        CREATE TABLE sop_documents (doc_id TEXT PRIMARY KEY, title TEXT, body TEXT);
        """
    )
    regions = ("north", "south", "east", "west")
    products = ("denim_jacket", "cotton_tee", "chino")
    sales = []
    for day in range(1, 15):
        for r, region in enumerate(regions):
            units = 160 + 10 * ((day + r) % 4) - (40 if day == 14 else 0)
            unit_cost = 40.0 if day < 14 else 47.0
            revenue = units * 62.5
            margin = round(100 * (revenue - units * unit_cost) / revenue, 2)
            sales.append((f"TXN-{day:02d}{r}", day, region, products[(day + r) % 3], units, revenue, unit_cost, margin))
    conn.executemany("INSERT INTO sales_transactions VALUES (?,?,?,?,?,?,?,?)", sales)
    conn.executemany(
        "INSERT INTO inventory_stock VALUES (?,?,?,?,?,?)",
        [
            ("SKU-1001", "lahore", 520, 100, 2, 26000.0),
            ("SKU-1002", "lahore", 310, 120, 5, 15500.0),
            ("SKU-1003", "karachi", 450, 150, 1, 22500.0),
            ("SKU-1004", "karachi", 80, 100, 3, 4000.0),
            ("SKU-1005", "islamabad", 140, 60, 120, 8400.0),
            ("SKU-1006", "islamabad", 600, 200, 4, 30000.0),
        ],
    )
    conn.executemany(
        "INSERT INTO vendor_payments VALUES (?,?,?,?,?,?)",
        [
            ("PAY-0101", 1, 11, 4321.0, 0, "paid"),
            ("PAY-0102", 2, 12, 6875.5, 0, "paid"),
            ("PAY-0103", 3, 42, 8750.0, 0, "paid"),
            ("PAY-0104", 5, 42, 8750.0, 0, "held"),
            ("PAY-0105", 6, 15, 15000.0, 1, "paid"),
            ("PAY-0106", 8, 16, 72500.0, 0, "held"),
            ("PAY-0107", 9, 17, 3999.9, 0, "paid"),
            ("PAY-0108", 10, 18, 51250.0, 0, "held"),
            ("PAY-0109", 12, 19, 2210.0, 0, "paid"),
            ("PAY-0110", 13, 20, 18450.0, 1, "paid"),
        ],
    )
    conn.executemany(
        "INSERT INTO approval_requests VALUES (?,?,?,?)",
        [
            ("APR-01", "clerk", 800.0, 1000.0),
            ("APR-02", "finance_manager", 9500.0, 10000.0),
            ("APR-03", "finance_manager", 25000.0, 10000.0),
            ("APR-04", "vp_finance", 60000.0, 100000.0),
            ("APR-05", "clerk", 950.0, 1000.0),
        ],
    )
    customers = [(f"CUS-{i:03d}", regions[i % 4], 0 if i in (3, 7) else 1, 14 - i) for i in range(1, 11)]
    conn.executemany("INSERT INTO customer_accounts VALUES (?,?,?,?)", customers)
    conn.executemany(
        "INSERT INTO customer_returns VALUES (?,?,?,?,?,?)",
        [
            (f"RET-{i:02d}", i, f"CUS-{(i % 10) + 1:03d}", products[i % 3], 40.0 + 7 * i, 1.8 + 0.1 * (i % 4))
            for i in range(1, 13)
        ],
    )
    movement = {  # metric: (usual value, value on the latest day)
        "gross_margin": (32.0, 18.0),
        "revenue": (100000.0, 82000.0),
        "units_sold": (2500.0, 2050.0),
        "avg_price": (40.0, 40.0),
        "active_customers": (1200.0, 1180.0),
        "stockout_days": (1.0, 4.0),
        "unit_cost": (40.0, 47.0),
        "raw_cotton_price": (2.0, 2.6),
        "freight_rate": (500.0, 505.0),
        "refund_rate": (2.0, 2.1),
        "refund_amount": (1500.0, 1550.0),
        "stock_level": (500.0, 470.0),
        "reorder_point": (100.0, 100.0),
        "amount": (20000.0, 20500.0),
    }
    daily = []
    for metric, (usual, latest) in movement.items():
        for day in range(1, 14):  # small wiggle whose mean is exactly the usual value
            daily.append((day, metric, usual * (1 + 0.004 * ((day % 3) - 1))))
        daily.append((14, metric, latest))
    conn.executemany("INSERT INTO metric_daily VALUES (?,?,?)", daily)
    conn.executemany("INSERT INTO sop_documents VALUES (?,?,?)", [(d.doc_id, d.title, d.body) for d in documents])
    conn.commit()


class OfflineBackend:
    """The default investigator backend: deterministic, offline, read-only.

    An in-memory SQLite warehouse holds one table per stream (TABLES), the
    daily metric history ``metric_daily`` and the SOP documents. Charts are
    written under ``out_dir``. No call opens a network connection.

    Abstraction Function (AF):
        AF(_conn, _documents, _idf, _out_dir) = a read-only business
        warehouse whose tables are those in ``_conn``, a searchable corpus
        ``_documents`` weighted by inverse document frequency ``_idf``, and
        a chart folder ``_out_dir``.

    Representation Invariant (RI):
        1. ``_documents`` is a non-empty tuple of SopDocument with unique ids.
        2. ``_idf`` maps every token of every document to a weight > 0.
        3. ``_conn`` is open and has ``query_only`` on.
        4. ``_out_dir`` is a Path.

    Safety from rep exposure: the connection is private and read-only;
    results are immutable QueryResult and DocumentHit values; documents()
    returns the tuple of frozen documents. Thread safety: one RLock guards
    the connection, which is opened with ``check_same_thread=False``.

    Requires: documents is a non-empty tuple of SopDocument with unique ids.
    Effects: creates and seeds the in-memory database; does not touch disk
        until make_chart is called.
    Returns: a new OfflineBackend.
    Raises: ValueError if documents is empty or has duplicate ids.
    """

    def __init__(self, out_dir: Path | str = Path("out/charts"), documents: tuple[SopDocument, ...] = AUDIT_SOPS) -> None:
        if not documents or len({d.doc_id for d in documents}) != len(documents):
            raise ValueError("documents must be non-empty with unique ids")
        self._lock = threading.RLock()
        self._out_dir = Path(out_dir)
        self._documents = tuple(documents)
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        _seed(self._conn, self._documents)
        self._conn.execute("PRAGMA query_only = ON")
        df = Counter(t for d in self._documents for t in set(_tokens(f"{d.title} {d.body}")))
        n = len(self._documents)
        self._idf = {t: math.log((n + 1) / (c + 1)) + 1.0 for t, c in df.items()}
        self._check_rep()

    def _check_rep(self) -> None:
        def require(condition: bool, clause: str) -> None:
            if not condition:
                raise AssertionError(f"OfflineBackend rep invariant violated: {clause}")

        require(isinstance(self._documents, tuple) and len(self._documents) > 0, "1: documents non-empty")
        require(len({d.doc_id for d in self._documents}) == len(self._documents), "1: unique ids")
        require(all(w > 0 for w in self._idf.values()), "2: idf weights positive")
        require(self._conn.execute("PRAGMA query_only").fetchone()[0] == 1, "3: query_only on")
        require(isinstance(self._out_dir, Path), "4: out_dir is a Path")

    def tables(self) -> tuple[str, ...]:
        """Lists the warehouse's tables.

        Requires: nothing.
        Returns: every table name, sorted.
        Raises: AssertionError if the rep invariant is broken.
        """
        with self._lock:
            self._check_rep()
            try:
                rows = self._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
                return tuple(name for (name,) in rows)
            finally:
                self._check_rep()

    def documents(self) -> tuple[SopDocument, ...]:
        """Requires: nothing.
        Returns: the searchable SOP documents.
        Raises: AssertionError if the rep invariant is broken.
        """
        with self._lock:
            self._check_rep()
            return self._documents

    def query_sql(self, sql: str) -> QueryResult:
        """Runs one read-only SQL statement.

        Requires: sql is a single SELECT (or WITH ... SELECT) statement.
        Effects: none; the database is opened query-only.
        Returns: the column names and rows of the result.
        Raises: ToolError if sql is not a str, holds more than one
            statement, is not a query, writes, or fails in SQLite.
        """
        with self._lock:
            self._check_rep()
            try:
                if not isinstance(sql, str):
                    raise ToolError("sql must be a str")
                statement = sql.strip().rstrip(";").strip()
                if not statement:
                    raise ToolError("empty SQL")
                if ";" in statement:
                    raise ToolError("only one statement is allowed")
                if statement.split(None, 1)[0].upper() not in ("SELECT", "WITH"):
                    raise ToolError("only SELECT queries are allowed")
                try:
                    cursor = self._conn.execute(statement)
                    rows = cursor.fetchall()
                except sqlite3.Error as err:
                    raise ToolError(f"SQL failed: {err}") from err
                columns = tuple(d[0] for d in cursor.description or ())
                return QueryResult(columns, tuple(tuple(row) for row in rows))
            finally:
                self._check_rep()

    def analyze(self, request: AnalysisRequest) -> QueryResult:
        """Runs one pandas operation from the closed set over one table.

        Requires: request is an AnalysisRequest.
        Effects: none.
        Returns: GROUP_BY: (by, column) sorted by ``by``; FILTER: the
            matching rows; TOP_N: the n largest rows by column, largest
            first; DESCRIBE: ("statistic", column...) summary rows.
        Raises: ToolError for a table outside ANALYSIS_TABLES, an unknown
            column, or data the operation cannot handle; TypeError if
            request is not an AnalysisRequest.
        """
        if not isinstance(request, AnalysisRequest):
            raise TypeError("request must be an AnalysisRequest")
        with self._lock:
            self._check_rep()
            try:
                if request.table not in ANALYSIS_TABLES:
                    raise ToolError(f"unknown table {request.table!r}")
                frame = pd.read_sql_query(f'SELECT * FROM "{request.table}"', self._conn)
                for name in (request.column, request.by):
                    if name is not None and name not in frame.columns:
                        raise ToolError(f"{request.table} has no column {name!r}")
                try:
                    return _from_frame(self._run(frame, request))
                except (TypeError, ValueError) as err:
                    raise ToolError(f"{request.operation.value} failed: {err}") from err
            finally:
                self._check_rep()

    @staticmethod
    def _run(frame: pd.DataFrame, request: AnalysisRequest) -> pd.DataFrame:
        match request.operation:
            case Operation.GROUP_BY:
                return frame.groupby(request.by, sort=True)[request.column].agg(request.agg).reset_index()
            case Operation.FILTER:
                mask = COMPARATORS[request.comparator](frame[request.column], request.value)
                return frame[mask].reset_index(drop=True)
            case Operation.TOP_N:
                return frame.nlargest(request.n, request.column, keep="first").reset_index(drop=True)
            case _:
                selected = frame[[request.column]] if request.column else frame
                numeric = selected.select_dtypes(include=["number", "bool"])
                if request.column is None and not numeric.empty:
                    selected = numeric
                summary = selected.describe()
                numeric_stats = {"mean", "std", "min", "25%", "50%", "75%", "max"}
                for column in summary.columns:
                    if pd.api.types.is_numeric_dtype(selected[column]):
                        summary[column] = pd.to_numeric(summary[column], errors="coerce")
                    else:
                        for stat in numeric_stats:
                            if stat in summary.index:
                                summary.loc[stat, column] = None
                return summary.reset_index(names="statistic")

    def search_documents(self, query: str, k: int = 3) -> tuple[DocumentHit, ...]:
        """Ranks the SOP documents against a query by TF-IDF.

        A document's score is the sum, over distinct query terms, of the
        term's frequency in the document divided by the document's length,
        times the term's inverse document frequency.

        Requires: k is a whole number >= 1.
        Effects: none.
        Returns: at most k hits with score > 0, best first; ties by doc_id;
            () if no query term occurs in any document.
        Raises: ValueError if k < 1.
        """
        if isinstance(k, bool) or not isinstance(k, int) or k < 1:
            raise ValueError("k must be a whole number >= 1")
        with self._lock:
            self._check_rep()
            try:
                terms = set(_tokens(query))
                hits: list[DocumentHit] = []
                for doc in self._documents:
                    words = _tokens(f"{doc.title} {doc.body}")
                    counts = Counter(words)
                    score = sum(counts[t] / len(words) * self._idf[t] for t in terms if t in counts)
                    if score > 0:
                        hits.append(DocumentHit(doc.doc_id, doc.title, round(score, 6), self._excerpt(doc, terms)))
                hits.sort(key=lambda h: (-h.score, h.doc_id))
                return tuple(hits[:k])
            finally:
                self._check_rep()

    @staticmethod
    def _excerpt(doc: SopDocument, terms: set[str]) -> str:
        sentences = re.split(r"(?<=[.!?])\s+", doc.body)
        for sentence in sentences:
            if terms & set(_tokens(sentence)):
                return sentence
        return sentences[0]

    def make_chart(self, title: str, data: QueryResult, x: str, y: str) -> Path:
        """Renders data as a PNG chart with matplotlib's Agg backend.

        A numeric x axis gives a line chart; any other gives a bar chart.

        Requires: data has columns x and y, at least one row, and numeric y.
        Effects: creates out_dir if needed and writes (or overwrites)
            ``out_dir/<sanitised title>.png``.
        Returns: the path of the PNG file.
        Raises: ToolError if data is empty, lacks x or y, or y is not
            numeric.
        """
        with self._lock:
            self._check_rep()
            try:
                if not data.rows:
                    raise ToolError("nothing to chart: the data has no rows")
                if x not in data.columns or y not in data.columns:
                    raise ToolError(f"data has no column {x if x not in data.columns else y!r}")
                xs, ys = data.column(x), data.column(y)
                if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in ys):
                    raise ToolError(f"{y} is not numeric")
                figure = Figure(figsize=(6.4, 3.6))
                FigureCanvasAgg(figure)
                axes = figure.add_subplot()
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in xs):
                    axes.plot(xs, ys, marker="o")
                else:
                    axes.bar([str(v) for v in xs], ys)
                axes.set_title(title)
                axes.set_xlabel(x)
                axes.set_ylabel(y)
                figure.tight_layout()
                self._out_dir.mkdir(parents=True, exist_ok=True)
                path = self._out_dir / f"{_sanitize_filename(title)}.png"
                figure.savefig(path, format="png", dpi=100)
                return path
            finally:
                self._check_rep()


# ============================================================ the agent loop


def _freeze(value: object) -> object:
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(_freeze(v) for v in value))  # type: ignore[type-var]
    return value


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A model's request to run one tool with named arguments.

    Requires: name is a non-empty str; arguments is a mapping from strs.
    Effects: copies arguments into a read-only mapping, turning lists and
        sets into tuples.
    Returns: a new, immutable ToolCall.
    Raises: ValueError if name is empty; TypeError if arguments is not a
        mapping.
    """

    name: str
    arguments: Mapping[str, object] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("tool name must be a non-empty str")
        if not isinstance(self.arguments, Mapping):
            raise TypeError("arguments must be a mapping")
        object.__setattr__(self, "arguments", MappingProxyType({k: _freeze(v) for k, v in self.arguments.items()}))


@dataclass(frozen=True, slots=True)
class ModelTurn:
    """One model reply: tool calls to run, or (with none) a final answer.

    A final answer may carry a structured ``narrative`` (the LLM model's
    write-up); the deterministic models leave it None.

    Requires: tool_calls is a tuple of ToolCall; text is a str; narrative is
        None or a Narrative.
    Effects: none.
    Returns: a new, immutable ModelTurn.
    Raises: TypeError if a field has the wrong type.
    """

    tool_calls: tuple[ToolCall, ...] = ()
    text: str = ""
    narrative: Narrative | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.tool_calls, tuple) or not all(isinstance(c, ToolCall) for c in self.tool_calls):
            raise TypeError("tool_calls must be a tuple of ToolCall")
        if not isinstance(self.text, str):
            raise TypeError("text must be a str")
        if self.narrative is not None and not isinstance(self.narrative, Narrative):
            raise TypeError("narrative must be None or a Narrative")


@dataclass(frozen=True, slots=True)
class ToolExchange:
    """A tool call and what came back, as the model sees it next round.

    Requires: round >= 1; ok is True iff error is empty; output is an
        immutable value (None when not ok).
    Effects: none.
    Returns: a new, immutable ToolExchange.
    Raises: ValueError if ok and error disagree.
    """

    round: int
    call: ToolCall
    ok: bool
    output: object = None
    error: str = ""

    def __post_init__(self) -> None:
        if self.ok == bool(self.error):
            raise ValueError("an exchange is ok exactly when it has no error")


@dataclass(frozen=True, slots=True)
class InvestigationTask:
    """What the agent was asked to investigate.

    Requires: subject is the metric to explain; the rest come from the
        audit event and the triggering action.
    Effects: none.
    Returns: a new, immutable InvestigationTask.
    Raises: nothing.
    """

    event_id: str
    rule_name: str
    stream: Stream
    trigger: Verb
    subject: str


@dataclass(frozen=True, slots=True)
class InvestigationReport:
    """The investigator's answer to one DRILLDOWN or EXPLAIN.

    ``root_causes`` and ``trace`` come from the last successful
    trace_root_causes call (empty / None if there was none); ``documents``
    and ``charts`` collect every successful search and chart.
    ``narrative`` is the final turn's structured write-up, or None when the
    model gave plain text only (the offline planner does).

    Requires: rounds_used >= 0; every sequence is a tuple.
    Effects: none.
    Returns: a new, immutable InvestigationReport.
    Raises: nothing (values are produced by InvestigatorAgent).
    """

    event_id: str
    rule_name: str
    trigger: Verb
    subject: str
    root_causes: tuple[str, ...]
    trace: RootCauseTrace | None
    exchanges: tuple[ToolExchange, ...]
    documents: tuple[DocumentHit, ...]
    charts: tuple[str, ...]
    summary: str
    rounds_used: int
    wrapped_up: bool
    narrative: Narrative | None = None


class InvestigatorModel(Protocol):
    """Chooses the next tool calls, or answers.

    Requires: implementations are deterministic for a given transcript if
        reports must be reproducible.
    Effects: none (a protocol).
    Returns: not applicable.
    Raises: not applicable.
    """

    def next_turn(self, task: InvestigationTask, transcript: tuple[ToolExchange, ...], wrap_up: bool) -> ModelTurn:
        """Requires: transcript holds every exchange so far, oldest first.
        Returns: the next turn; when wrap_up is True the agent ignores any
            tool calls and uses only the text.
        Raises: whatever the model raises; the agent does not catch it.
        """
        ...


class ScriptedModel:
    """A model that replays fixed turns, for tests (as in TradingAgents).

    After the script runs out it answers with an empty final turn.

    Abstraction Function (AF): AF(_turns, _position) = a conversation that
        has given its first ``_position`` scripted turns.
    Representation Invariant (RI): 0 <= _position; _turns is a tuple of
        ModelTurn.
    Thread safety: an RLock guards ``_position``.

    Requires: turns is a tuple of ModelTurn.
    Effects: creates the model at the start of its script.
    Returns: a new ScriptedModel.
    Raises: TypeError if turns is not a tuple of ModelTurn.
    """

    def __init__(self, turns: tuple[ModelTurn, ...]) -> None:
        if not isinstance(turns, tuple) or not all(isinstance(t, ModelTurn) for t in turns):
            raise TypeError("turns must be a tuple of ModelTurn")
        self._turns = turns
        self._position = 0
        self._lock = threading.RLock()

    def next_turn(self, task: InvestigationTask, transcript: tuple[ToolExchange, ...], wrap_up: bool) -> ModelTurn:
        """Requires: nothing.
        Effects: advances the script by one turn.
        Returns: the next scripted turn, or ModelTurn() once exhausted.
        Raises: nothing.
        """
        with self._lock:
            self._position += 1
            index = self._position - 1
            return self._turns[index] if index < len(self._turns) else ModelTurn()

    @property
    def calls(self) -> int:
        """Requires: nothing.
        Returns: how many turns have been asked for.
        Raises: nothing.
        """
        with self._lock:
            return self._position


class PlannerModel:
    """The default, deterministic model: a fixed investigation plan.

    Round 1 measures every metric's movement (SQL) and searches the SOPs;
    round 2 traces root causes through the anomalous metrics (those at
    least ANOMALY_THRESHOLD_PCT off their mean); round 3 charts the root
    causes' movement; then it writes the summary.

    Requires: nothing.
    Effects: none; the planner keeps no state.
    Returns: a new PlannerModel.
    Raises: nothing.
    """

    def next_turn(self, task: InvestigationTask, transcript: tuple[ToolExchange, ...], wrap_up: bool) -> ModelTurn:
        """Requires: transcript holds every exchange so far.
        Returns: the next step of the plan, or the summary when the plan is
            done or wrap_up is True.
        Raises: nothing.
        """
        tried = {x.call.name for x in transcript}
        if wrap_up:
            return ModelTurn((), self._summary(task, transcript))
        if "query_sql" not in tried:
            query = f"{task.subject} {task.rule_name}".replace("_", " ")
            return ModelTurn(
                (
                    ToolCall("query_sql", {"sql": METRIC_MOVEMENT_SQL}),
                    ToolCall("search_documents", {"query": query, "k": 2}),
                )
            )
        if "trace_root_causes" not in tried:
            arguments: dict[str, object] = {"metric": task.subject}
            movement = self._movement(transcript)
            if movement:
                arguments["anomalous"] = tuple(m for m, pct in movement.items() if abs(pct) >= ANOMALY_THRESHOLD_PCT)
            return ModelTurn((ToolCall("trace_root_causes", arguments),))
        causes = self._causes(transcript)
        if "make_chart" not in tried and causes and all(_IDENTIFIER.fullmatch(c) for c in causes):
            names = ", ".join(f"'{c}'" for c in causes)
            sql = f"SELECT metric, pct_change FROM ({METRIC_MOVEMENT_SQL}) WHERE metric IN ({names})"
            title = f"{task.subject} root causes"
            return ModelTurn((ToolCall("make_chart", {"title": title, "sql": sql, "x": "metric", "y": "pct_change"}),))
        return ModelTurn((), self._summary(task, transcript))

    @staticmethod
    def _movement(transcript: tuple[ToolExchange, ...]) -> dict[str, float]:
        for x in transcript:
            if x.ok and isinstance(x.output, QueryResult) and x.output.columns == ("metric", "pct_change"):
                return {str(m): float(p) for m, p in x.output.rows if isinstance(p, (int, float))}
        return {}

    @staticmethod
    def _causes(transcript: tuple[ToolExchange, ...]) -> tuple[str, ...]:
        traces = [x.output for x in transcript if x.ok and isinstance(x.output, RootCauseTrace)]
        return traces[-1].root_causes if traces else ()

    def _summary(self, task: InvestigationTask, transcript: tuple[ToolExchange, ...]) -> str:
        movement = self._movement(transcript)
        causes = self._causes(transcript)
        head = f"{task.trigger.value} {task.subject} for rule {task.rule_name}"
        if causes:
            moves = ", ".join(f"{c} ({movement[c]:+.1f}%)" if c in movement else c for c in causes)
            text = f"{head}: root cause{'s' if len(causes) > 1 else ''} {moves}."
        else:
            text = f"{head}: no root cause could be traced."
        docs = [h for x in transcript if x.ok and isinstance(x.output, tuple) for h in x.output]
        if docs:
            text += f" Procedure: {docs[0].title}."
        charts = [x.output for x in transcript if x.ok and x.call.name == "make_chart"]
        if charts:
            text += f" Chart: {charts[0]}."
        return text


class InvestigatorAgent:
    """Runs the bounded tool loop that answers DRILLDOWN and EXPLAIN.

    Abstraction Function (AF): AF(_backend, _model, _graph, _max_rounds) =
        an investigator that uses the tools of ``_backend`` and the metric
        graph ``_graph``, guided by ``_model``, for at most ``_max_rounds``
        rounds of tool calls per investigation.
    Representation Invariant (RI): 1 <= _max_rounds <= 20; _graph is a
        MetricDependencyGraph. The agent keeps no state between
        investigations, so it is safe to share across threads as long as
        its backend and model are.

    Requires: backend satisfies InvestigatorBackend (default: a new
        OfflineBackend); model has a ``next_turn`` like InvestigatorModel
        (default: PlannerModel); max_tool_rounds is a whole number 1..20.
    Effects: creates the agent.
    Returns: a new InvestigatorAgent.
    Raises: ValueError if max_tool_rounds is outside 1..20.
    """

    def __init__(
        self,
        backend: InvestigatorBackend | None = None,
        model: InvestigatorModel | None = None,
        graph: MetricDependencyGraph = DEFAULT_METRIC_GRAPH,
        max_tool_rounds: int = 4,
    ) -> None:
        if isinstance(max_tool_rounds, bool) or not isinstance(max_tool_rounds, int) or not 1 <= max_tool_rounds <= 20:
            raise ValueError("max_tool_rounds must be a whole number from 1 to 20")
        self._backend: InvestigatorBackend = backend if backend is not None else OfflineBackend()
        self._model: InvestigatorModel = model if model is not None else PlannerModel()
        self._graph = graph
        self._max_rounds = max_tool_rounds

    def investigate(self, event: AuditEvent, action: Action) -> InvestigationReport:
        """Investigates one DRILLDOWN or EXPLAIN action of an audit event.

        DRILLDOWN m investigates metric m; EXPLAIN investigates the stream's
        metric in EXPLAIN_SUBJECTS. Each round runs every tool call of the
        model's turn in order; a failing call is recorded as an exchange
        with its error and the loop goes on. After max_tool_rounds rounds
        the model gets one wrap-up turn, which ends the loop.

        Requires: event is an AuditEvent; action is DRILLDOWN or EXPLAIN.
        Effects: whatever the tools do (OfflineBackend writes chart files).
        Returns: an InvestigationReport.
        Raises: ValueError if action is not DRILLDOWN or EXPLAIN.
        """
        if isinstance(action, TargetedAction) and action.verb is Verb.DRILLDOWN:
            subject = action.target
        elif isinstance(action, SimpleAction) and action.verb is Verb.EXPLAIN:
            subject = EXPLAIN_SUBJECTS[event.stream]
        else:
            raise ValueError(f"the investigator handles DRILLDOWN and EXPLAIN, not {action}")
        task = InvestigationTask(event.event_id, event.rule_name, event.stream, action.verb, subject)

        transcript: list[ToolExchange] = []
        rounds = 0
        while True:
            wrap_up = rounds >= self._max_rounds
            turn = self._model.next_turn(task, tuple(transcript), wrap_up)
            if wrap_up or not turn.tool_calls:
                break
            rounds += 1
            for call in turn.tool_calls:
                transcript.append(self._exchange(rounds, call))

        traces = [x.output for x in transcript if x.ok and isinstance(x.output, RootCauseTrace)]
        trace = traces[-1] if traces else None
        documents: dict[str, DocumentHit] = {}
        for x in transcript:
            if x.ok and x.call.name == "search_documents":
                for hit in x.output:  # type: ignore[union-attr]
                    documents.setdefault(hit.doc_id, hit)
        summary = turn.text or f"{action.verb.value} {subject}: stopped after {rounds} tool rounds."
        return InvestigationReport(
            event_id=event.event_id,
            rule_name=event.rule_name,
            trigger=action.verb,
            subject=subject,
            root_causes=trace.root_causes if trace else (),
            trace=trace,
            exchanges=tuple(transcript),
            documents=tuple(documents.values()),
            charts=tuple(str(x.output) for x in transcript if x.ok and x.call.name == "make_chart"),
            summary=summary,
            rounds_used=rounds,
            wrapped_up=wrap_up,
            narrative=turn.narrative,
        )

    def _exchange(self, round_number: int, call: ToolCall) -> ToolExchange:
        try:
            return ToolExchange(round_number, call, True, self._run(call))
        except (ToolError, LookupError, ValueError, TypeError) as err:
            return ToolExchange(round_number, call, False, None, f"{type(err).__name__}: {err}")

    def _run(self, call: ToolCall) -> object:
        args = call.arguments

        def need(name: str) -> object:
            if name not in args:
                raise ToolError(f"{call.name} needs argument {name!r}")
            return args[name]

        match call.name:
            case "query_sql":
                return self._backend.query_sql(str(need("sql")))
            case "analyze":
                return self._backend.analyze(AnalysisRequest(**dict(args)))  # type: ignore[arg-type]
            case "search_documents":
                return self._backend.search_documents(str(need("query")), int(args.get("k", 3)))  # type: ignore[call-overload]
            case "make_chart":
                data = self._backend.query_sql(str(need("sql")))
                return str(self._backend.make_chart(str(need("title")), data, str(need("x")), str(need("y"))))
            case "trace_root_causes":
                anomalous = args.get("anomalous")
                return trace_root_causes(self._graph, str(need("metric")), anomalous)  # type: ignore[arg-type]
        raise ToolError(f"unknown tool {call.name!r}")
