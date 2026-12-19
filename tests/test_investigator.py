"""Tests for the investigator agent, the action executor and the stream simulator.

Modules: ledgerwise.agents.investigator_agent, ledgerwise.agents.action_executor,
ledgerwise.streaming.simulator. Every test runs offline: the autouse
``no_network`` fixture makes any socket connection or DNS lookup fail.

Testing strategy (partitions):

OfflineBackend.query_sql
- read query: single table / aggregate / join; seed data mirrors the six
  streams (a duplicate vendor payment, a low-stock SKU, an over-limit
  approval exist).
- refused: write statement (DELETE, DROP, INSERT) / two statements /
  syntax error / unknown table -> ToolError, data unchanged.

OfflineBackend.analyze (closed set of pandas operations, no eval)
- operation: group_by / filter / top_n / describe; result agrees with SQL.
- malformed request: unknown operation, missing column, bad aggregate,
  bad comparator, n < 1 -> ValueError.
- unknown table or column -> ToolError.

OfflineBackend.search_documents (local TF-IDF over audit SOPs)
- query matches one SOP best / several / none (empty result).
- k: 1 / larger than the corpus / 0 (ValueError); deterministic order.

OfflineBackend.make_chart (matplotlib Agg)
- valid data -> PNG file inside out_dir; unsafe title sanitised.
- empty data / unknown column -> ToolError.

InvestigatorAgent
- trigger: DRILLDOWN <metric> / EXPLAIN / any other action (ValueError).
- default planner: root causes found through trace_root_causes, backed by
  SQL, document and chart evidence, within max_tool_rounds.
- ScriptedModel: answers at once (0 rounds) / keeps calling tools (stops
  at max_tool_rounds, then one wrap-up turn) / unknown tool or bad
  arguments (error recorded, loop continues).
- max_tool_rounds: 1..20 valid; 0 and 21 rejected.
- backend: OfflineBackend / any object satisfying InvestigatorBackend.
- imports: nothing from the reference repo's app package or LangChain.

ActionExecutor
- action kind: ALERT / FINDING / FLAG / RECOMMEND / REPORT (notification),
  HOLD (payment frozen), REORDER (purchase order), SUSPEND (process flag
  off), QUARANTINE (record isolated), ESCALATE (resolve_escalation),
  DRILLDOWN / EXPLAIN (investigator present / absent).
- repeat: action already in effect -> SKIPPED; event already executed ->
  no new results; unknown event -> KeyError.
- escalation: approved at depth 0 / k; unknown role or exhausted chain ->
  FAILED.
- concurrency: many threads executing one event resolve each action once.
- observers return tuples.

StreamSimulator
- streams: all six appear; every record carries its stream's schema.
- scenarios: each of the 14 rules, replayed alone, fires exactly once, on
  its final record; unknown scenario -> KeyError.
- full timeline: chronological, unique ids, fires each rule exactly once;
  deterministic across instances; naive start -> ValueError.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import socket
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from conftest import read_policy
from ledgerwise.agents import action_executor as executor_module
from ledgerwise.agents import investigator_agent as investigator_module
from ledgerwise.agents.action_executor import DEFAULT_AUTHORITY, ActionExecutor, Notification, PurchaseOrder
from ledgerwise.agents.investigator_agent import (
    TABLES,
    AnalysisRequest,
    DocumentHit,
    InvestigationReport,
    InvestigatorAgent,
    InvestigatorBackend,
    ModelTurn,
    OfflineBackend,
    Operation,
    QueryResult,
    ScriptedModel,
    ToolCall,
    ToolError,
)
from ledgerwise.domain.ledger_state import LedgerState
from ledgerwise.domain.records import ActionStatus, AuditEvent, Role
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.dsl.ast import Alert, Finding, Reorder, Severity, SimpleAction, Stream, TargetedAction, Verb
from ledgerwise.dsl.evaluator import Evaluator
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.dsl.validator import STREAM_SCHEMAS
from ledgerwise.routing.escalation_router import AuthorityGraph, AuthorityNode
from ledgerwise.streaming import simulator as simulator_module
from ledgerwise.streaming.simulator import SCENARIOS, StreamSimulator

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
FIXED_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
POLICIES = (
    (Role.ANALYST, parse_policy(read_policy("analyst")).policy),
    (Role.AUDIT, parse_policy(read_policy("audit")).policy),
)
ALL_RULES = POLICIES[0][1].rule_names + POLICIES[1][1].rule_names


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to open a connection or resolve a host fails the test."""

    def blocked(*args, **kwargs):
        raise RuntimeError("network access is blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture
def backend(tmp_path: Path) -> OfflineBackend:
    return OfflineBackend(out_dir=tmp_path / "charts")


def replay(records):
    """Feeds records through a fresh WindowStore and both policies."""
    store = WindowStore()
    evaluator = Evaluator(store)
    fired = []
    for record in records:
        store.add(record)
        for role, policy in POLICIES:
            for outcome in evaluator.evaluate(policy, record.stream, record):
                if outcome.fired:
                    fired.append((role, outcome, record))
    return fired


def events_from(records) -> list[AuditEvent]:
    return [
        AuditEvent.from_outcome(f"EVT-{i:04d}", role, outcome, record)
        for i, (role, outcome, record) in enumerate(replay(records), start=1)
    ]


def ledger_with(*events: AuditEvent) -> LedgerState:
    ledger = LedgerState()
    for event in events:
        ledger.append_event(event)
    return ledger


def scenario_event(rule: str) -> AuditEvent:
    (event,) = events_from(StreamSimulator(START).scenario(rule))
    return event


def manual_event(*actions, stream=Stream.PAYMENTS, record_id="PAY-9999", context=None, event_id="EVT-M") -> AuditEvent:
    return AuditEvent(
        event_id, "manual", Role.AUDIT, stream, record_id, START, tuple(actions), context or {"amount": 500.0}
    )


# ================================================================ network guard and imports


def test_network_guard_blocks_connections() -> None:
    with pytest.raises(RuntimeError):
        socket.create_connection(("example.com", 80))


def test_investigator_imports_nothing_from_the_reference_app_or_langchain() -> None:
    tree = ast.parse(inspect.getsource(investigator_module))
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not any(name == "app" or name.startswith(("app.", "langchain")) for name in imported)


# ================================================================ OfflineBackend: SQL


class TestQuerySql:
    def test_tables_mirror_the_six_streams(self, backend: OfflineBackend) -> None:
        assert TABLES == (
            "sales_transactions",
            "inventory_stock",
            "vendor_payments",
            "approval_requests",
            "customer_returns",
            "customer_accounts",
        )
        assert set(TABLES) <= set(backend.tables())

    def test_select_returns_columns_and_rows(self, backend: OfflineBackend) -> None:
        result = backend.query_sql("SELECT COUNT(*) AS n FROM vendor_payments")
        assert isinstance(result, QueryResult)
        assert result.columns == ("n",) and result.rows[0][0] > 0
        assert isinstance(result.rows, tuple) and isinstance(result.rows[0], tuple)

    def test_seed_data_holds_the_audit_signals(self, backend: OfflineBackend) -> None:
        duplicates = backend.query_sql(
            "SELECT vendor_id, amount, COUNT(*) AS c FROM vendor_payments GROUP BY vendor_id, amount HAVING c > 1"
        )
        low_stock = backend.query_sql("SELECT sku FROM inventory_stock WHERE stock_level < reorder_point")
        over_limit = backend.query_sql("SELECT request_id FROM approval_requests WHERE amount > approver_limit")
        assert len(duplicates) >= 1 and len(low_stock) >= 1 and len(over_limit) >= 1

    def test_join_across_tables(self, backend: OfflineBackend) -> None:
        result = backend.query_sql(
            "SELECT r.return_id, a.region FROM customer_returns r "
            "JOIN customer_accounts a ON a.customer_id = r.customer_id"
        )
        assert result.columns == ("return_id", "region") and len(result) > 0

    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM vendor_payments",
            "DROP TABLE vendor_payments",
            "INSERT INTO vendor_payments (payment_id) VALUES ('X')",
            "SELECT 1; DELETE FROM vendor_payments",
            "SELEC * FROM vendor_payments",
            "SELECT * FROM no_such_table",
        ],
    )
    def test_writes_and_bad_sql_are_refused(self, backend: OfflineBackend, sql: str) -> None:
        before = backend.query_sql("SELECT COUNT(*) FROM vendor_payments").rows
        with pytest.raises(ToolError):
            backend.query_sql(sql)
        assert backend.query_sql("SELECT COUNT(*) FROM vendor_payments").rows == before

    def test_query_result_checks_its_shape(self) -> None:
        with pytest.raises(ValueError):
            QueryResult(("a", "b"), ((1,),))
        result = QueryResult(("a", "b"), ((1, 2), (3, 4)))
        assert result.column("b") == (2, 4)
        with pytest.raises(KeyError):
            result.column("c")


# ================================================================ OfflineBackend: pandas


class TestAnalyze:
    def test_operations_are_a_closed_set(self) -> None:
        assert {op.value for op in Operation} == {"group_by", "filter", "top_n", "describe"}

    def test_group_by_agrees_with_sql(self, backend: OfflineBackend) -> None:
        result = backend.analyze(AnalysisRequest("sales_transactions", "group_by", column="revenue", by="region"))
        sql = backend.query_sql(
            "SELECT region, SUM(revenue) AS revenue FROM sales_transactions GROUP BY region ORDER BY region"
        )
        assert result.columns == ("region", "revenue")
        assert [r[0] for r in result.rows] == [r[0] for r in sql.rows]
        assert [r[1] for r in result.rows] == pytest.approx([r[1] for r in sql.rows])

    def test_group_by_with_another_aggregate(self, backend: OfflineBackend) -> None:
        result = backend.analyze(
            AnalysisRequest("vendor_payments", Operation.GROUP_BY, column="amount", by="vendor_id", agg="count")
        )
        assert sum(r[1] for r in result.rows) == backend.query_sql("SELECT COUNT(*) FROM vendor_payments").rows[0][0]

    def test_filter(self, backend: OfflineBackend) -> None:
        result = backend.analyze(
            AnalysisRequest("vendor_payments", "filter", column="amount", comparator=">", value=50000)
        )
        amounts = result.column("amount")
        assert amounts and all(a > 50000 for a in amounts)
        assert len(result) == backend.query_sql("SELECT COUNT(*) FROM vendor_payments WHERE amount > 50000").rows[0][0]

    def test_top_n_is_sorted_descending(self, backend: OfflineBackend) -> None:
        result = backend.analyze(AnalysisRequest("vendor_payments", "top_n", column="amount", n=3))
        amounts = result.column("amount")
        assert len(amounts) == 3 and list(amounts) == sorted(amounts, reverse=True)

    def test_describe(self, backend: OfflineBackend) -> None:
        result = backend.analyze(AnalysisRequest("customer_returns", "describe", column="refund_rate"))
        assert result.columns == ("statistic", "refund_rate")
        assert {"count", "mean", "std", "min", "max"} <= set(result.column("statistic"))
        assert all(isinstance(v, float) for v in result.column("refund_rate"))

    def test_describe_text_column_returns_summary_not_tool_error(self, backend: OfflineBackend) -> None:
        result = backend.analyze(AnalysisRequest("inventory_stock", "describe", column="warehouse"))
        assert result.columns == ("statistic", "warehouse")
        stats = {stat: value for stat, value in result.rows}
        assert stats["count"] == 6
        assert stats["unique"] == 3
        assert stats["top"] in {"lahore", "karachi", "islamabad"}

    def test_describe_mixed_table_keeps_text_columns(self, backend: OfflineBackend) -> None:
        result = backend.analyze(AnalysisRequest("sales_transactions", "describe"))
        assert "region" in result.columns
        assert "product" in result.columns
        assert "revenue" in result.columns
        stats = {row[0]: dict(zip(result.columns[1:], row[1:])) for row in result.rows}
        assert stats["count"]["region"] == 56
        assert stats["unique"]["region"] == 4
        assert stats["top"]["region"] in {"north", "south", "east", "west"}

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"operation": "eval", "column": "amount"},
            {"operation": "group_by", "column": "amount"},
            {"operation": "group_by", "column": "amount", "by": "vendor_id", "agg": "__import__"},
            {"operation": "filter", "column": "amount", "comparator": "in", "value": 1},
            {"operation": "filter", "column": "amount", "comparator": ">"},
            {"operation": "top_n", "column": "amount", "n": 0},
            {"operation": "top_n"},
        ],
    )
    def test_malformed_requests(self, kwargs: dict) -> None:
        with pytest.raises(ValueError):
            AnalysisRequest("vendor_payments", **kwargs)

    def test_unknown_table_or_column(self, backend: OfflineBackend) -> None:
        with pytest.raises(ToolError):
            backend.analyze(AnalysisRequest("sqlite_master", "describe"))
        with pytest.raises(ToolError):
            backend.analyze(AnalysisRequest("vendor_payments", "top_n", column="salary"))

    def test_request_is_frozen(self) -> None:
        request = AnalysisRequest("vendor_payments", "describe")
        assert request.operation is Operation.DESCRIBE
        with pytest.raises(dataclasses.FrozenInstanceError):
            request.table = "x"  # type: ignore[misc]


# ================================================================ OfflineBackend: documents


class TestSearchDocuments:
    @pytest.mark.parametrize(
        "query,expected",
        [
            ("duplicate vendor payment", "Duplicate"),
            ("reorder point stock", "Reorder"),
            ("refund suspension", "Refund"),
            ("authority limit escalation", "Authority"),
            ("missing fields quarantine", "Quarantine"),
        ],
    )
    def test_best_match_first(self, backend: OfflineBackend, query: str, expected: str) -> None:
        hits = backend.search_documents(query)
        assert hits and isinstance(hits[0], DocumentHit) and expected in hits[0].title

    def test_scores_descend_and_k_limits(self, backend: OfflineBackend) -> None:
        hits = backend.search_documents("payment approval limit", k=2)
        assert len(hits) <= 2
        assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
        assert all(h.score > 0 and h.excerpt for h in hits)

    def test_k_larger_than_corpus(self, backend: OfflineBackend) -> None:
        assert len(backend.search_documents("payment", k=100)) <= len(backend.documents())

    def test_no_match_and_bad_k(self, backend: OfflineBackend) -> None:
        assert backend.search_documents("zzzz qqqq") == ()
        with pytest.raises(ValueError):
            backend.search_documents("payment", k=0)

    def test_deterministic(self, tmp_path: Path) -> None:
        a = OfflineBackend(out_dir=tmp_path).search_documents("margin cost")
        b = OfflineBackend(out_dir=tmp_path).search_documents("margin cost")
        assert a == b


# ================================================================ OfflineBackend: charts


class TestMakeChart:
    def test_png_written_inside_out_dir(self, backend: OfflineBackend, tmp_path: Path) -> None:
        data = backend.query_sql("SELECT day, value FROM metric_daily WHERE metric = 'raw_cotton_price' ORDER BY day")
        path = backend.make_chart("Raw cotton price / day", data, "day", "value")
        assert path.parent == tmp_path / "charts" and path.suffix == ".png"
        assert "/" not in path.name and " " not in path.name
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    def test_bar_chart_for_categories(self, backend: OfflineBackend) -> None:
        data = backend.analyze(AnalysisRequest("sales_transactions", "group_by", column="revenue", by="region"))
        assert backend.make_chart("Revenue by region", data, "region", "revenue").exists()

    def test_bad_chart_input(self, backend: OfflineBackend) -> None:
        with pytest.raises(ToolError):
            backend.make_chart("empty", QueryResult(("x", "y"), ()), "x", "y")
        with pytest.raises(ToolError):
            backend.make_chart("bad", QueryResult(("x", "y"), ((1, 2),)), "x", "z")


# ================================================================ InvestigatorAgent


class StubBackend:
    """A minimal InvestigatorBackend that records what it was asked."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def query_sql(self, sql: str) -> QueryResult:
        self.asked.append(sql)
        return QueryResult(("n",), ((1,),))

    def analyze(self, request: AnalysisRequest) -> QueryResult:
        return QueryResult(("n",), ())

    def search_documents(self, query: str, k: int = 3) -> tuple[DocumentHit, ...]:
        return ()

    def make_chart(self, title: str, data: QueryResult, x: str, y: str) -> Path:
        raise ToolError("no charts here")


def looping_model(n: int = 10) -> ScriptedModel:
    return ScriptedModel(tuple(ModelTurn((ToolCall("query_sql", {"sql": "SELECT 1"}),)) for _ in range(n)))


class TestInvestigatorAgent:
    def test_backends_satisfy_the_protocol(self, backend: OfflineBackend) -> None:
        assert isinstance(backend, InvestigatorBackend)
        assert isinstance(StubBackend(), InvestigatorBackend)

    def test_drilldown_finds_root_causes_with_evidence(self, backend: OfflineBackend) -> None:
        event = scenario_event("margin_squeeze")
        report = InvestigatorAgent(backend).investigate(event, TargetedAction(Verb.DRILLDOWN, "gross_margin"))
        assert isinstance(report, InvestigationReport)
        assert report.subject == "gross_margin" and report.trigger is Verb.DRILLDOWN
        assert report.root_causes == ("stockout_days", "raw_cotton_price")
        assert report.trace is not None and report.trace.metric == "gross_margin"
        tools = {x.call.name for x in report.exchanges if x.ok}
        assert {"query_sql", "search_documents", "trace_root_causes", "make_chart"} <= tools
        assert report.documents and report.charts and all(Path(c).exists() for c in report.charts)
        assert 1 <= report.rounds_used <= 4 and not report.wrapped_up
        assert "raw_cotton_price" in report.summary and report.event_id == event.event_id

    def test_explain_investigates_the_stream_metric(self, backend: OfflineBackend) -> None:
        report = InvestigatorAgent(backend).investigate(scenario_event("revenue_spike"), SimpleAction(Verb.EXPLAIN))
        assert report.trigger is Verb.EXPLAIN and report.subject == "revenue"
        assert report.root_causes == ("stockout_days",)

    @pytest.mark.parametrize(
        "action", [TargetedAction(Verb.HOLD, "transaction"), SimpleAction(Verb.QUARANTINE), Reorder(200)]
    )
    def test_other_actions_are_rejected(self, backend: OfflineBackend, action) -> None:
        with pytest.raises(ValueError):
            InvestigatorAgent(backend).investigate(scenario_event("large_txn"), action)

    def test_model_that_answers_at_once_uses_no_tools(self, backend: OfflineBackend) -> None:
        model = ScriptedModel((ModelTurn((), "Nothing to investigate."),))
        report = InvestigatorAgent(backend, model).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        assert report.rounds_used == 0 and report.exchanges == () and report.summary == "Nothing to investigate."
        assert report.root_causes == () and report.trace is None and model.calls == 1

    def test_tool_loop_is_bounded_by_max_tool_rounds(self, backend: OfflineBackend) -> None:
        model = looping_model()
        report = InvestigatorAgent(backend, model, max_tool_rounds=2).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        assert report.rounds_used == 2 and report.wrapped_up
        assert len(report.exchanges) == 2 and model.calls == 3  # two tool rounds, then one wrap-up turn

    def test_bad_tool_calls_are_recorded_and_the_loop_continues(self, backend: OfflineBackend) -> None:
        model = ScriptedModel(
            (
                ModelTurn((ToolCall("delete_everything", {}), ToolCall("query_sql", {"sql": "DROP TABLE x"}))),
                ModelTurn((ToolCall("trace_root_causes", {"metric": "no_such_metric"}),)),
                ModelTurn((ToolCall("query_sql", {}),)),
                ModelTurn((), "done"),
            )
        )
        report = InvestigatorAgent(backend, model).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        assert [x.ok for x in report.exchanges] == [False, False, False, False]
        assert all(x.error for x in report.exchanges) and report.summary == "done"
        assert report.rounds_used == 3 and not report.wrapped_up

    def test_scripted_analysis_and_document_tools(self, backend: OfflineBackend) -> None:
        model = ScriptedModel(
            (
                ModelTurn(
                    (
                        ToolCall("analyze", {"table": "vendor_payments", "operation": "top_n", "column": "amount", "n": 2}),
                        ToolCall("search_documents", {"query": "duplicate payment", "k": 1}),
                    )
                ),
                ModelTurn((), "checked"),
            )
        )
        report = InvestigatorAgent(backend, model).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        top, docs = report.exchanges
        assert top.ok and len(top.output) == 2 and docs.ok and len(report.documents) == 1

    def test_any_backend_satisfying_the_protocol_can_be_injected(self) -> None:
        stub = StubBackend()
        model = ScriptedModel((ModelTurn((ToolCall("query_sql", {"sql": "SELECT 1"}),)), ModelTurn((), "ok")))
        report = InvestigatorAgent(stub, model).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        assert stub.asked == ["SELECT 1"] and report.exchanges[0].ok

    @pytest.mark.parametrize("rounds", [0, 21])
    def test_max_tool_rounds_is_validated(self, rounds: int) -> None:
        with pytest.raises(ValueError):
            InvestigatorAgent(StubBackend(), max_tool_rounds=rounds)

    def test_report_is_immutable(self, backend: OfflineBackend) -> None:
        report = InvestigatorAgent(backend).investigate(
            scenario_event("revenue_drop"), TargetedAction(Verb.DRILLDOWN, "revenue")
        )
        assert isinstance(report.exchanges, tuple) and isinstance(report.charts, tuple)
        with pytest.raises(dataclasses.FrozenInstanceError):
            report.summary = "x"  # type: ignore[misc]

    def test_tool_call_arguments_are_frozen(self) -> None:
        call = ToolCall("trace_root_causes", {"metric": "revenue", "anomalous": ["revenue"]})
        assert call.arguments["anomalous"] == ("revenue",)
        with pytest.raises(TypeError):
            call.arguments["metric"] = "x"  # type: ignore[index]


# ================================================================ ActionExecutor


def run(event: AuditEvent, **kwargs) -> tuple[ActionExecutor, LedgerState, tuple]:
    ledger = ledger_with(event)
    executor = ActionExecutor(ledger, clock=lambda: FIXED_NOW, **kwargs)
    return executor, ledger, executor.execute(event.event_id)


class TestActionExecutor:
    def test_hold_and_escalate_for_a_large_payment(self) -> None:
        event = scenario_event("large_txn")
        executor, ledger, results = run(event)
        assert [r.status for r in results] == [ActionStatus.EXECUTED] * 3
        assert executor.is_held(event.record_id) and executor.held_payments() == (event.record_id,)
        assert executor.escalations()[0].path == ("finance_manager", "vp_finance")
        assert ledger.pending_actions(event.event_id) == () and ledger.results_for(event.event_id) == results
        assert all(r.completed_at == FIXED_NOW for r in results)

    def test_second_execution_adds_nothing(self) -> None:
        event = scenario_event("duplicate_payment")
        executor, _, _ = run(event)
        assert executor.execute(event.event_id) == ()

    def test_hold_of_an_already_held_payment_is_skipped(self) -> None:
        first = scenario_event("large_txn")
        again = manual_event(TargetedAction(Verb.HOLD, "transaction"), record_id=first.record_id)
        ledger = ledger_with(first, dataclasses.replace(again, fired_at=FIXED_NOW))
        executor = ActionExecutor(ledger, clock=lambda: FIXED_NOW)
        executor.execute(first.event_id)
        (result,) = executor.execute(again.event_id)
        assert result.status is ActionStatus.SKIPPED and executor.held_payments() == (first.record_id,)

    def test_hold_outside_payments_fails(self) -> None:
        event = manual_event(TargetedAction(Verb.HOLD, "transaction"), stream=Stream.SALES, record_id="TXN-1")
        _, _, (result,) = run(event)
        assert result.status is ActionStatus.FAILED

    def test_reorder_creates_a_purchase_order(self) -> None:
        event = scenario_event("stockout_risk")
        executor, _, results = run(event)
        (order,) = executor.purchase_orders()
        assert isinstance(order, PurchaseOrder) and order.quantity == 200
        # stock schema has no sku; executor falls back to record_id.
        assert order.sku == event.record_id and order.event_id == event.event_id
        assert [r.status for r in results] == [ActionStatus.EXECUTED] * 2

    def test_suspend_flips_the_process_flag_once(self) -> None:
        event = scenario_event("refund_surge")
        executor, _, _ = run(event)
        assert executor.process_enabled("auto_refunds") is False
        again = dataclasses.replace(manual_event(TargetedAction(Verb.SUSPEND, "auto_refunds")), fired_at=FIXED_NOW)
        ledger = ledger_with(event, again)
        executor = ActionExecutor(ledger, clock=lambda: FIXED_NOW)
        executor.execute(event.event_id)
        assert executor.execute(again.event_id)[0].status is ActionStatus.SKIPPED

    def test_unknown_process_is_enabled_by_default(self) -> None:
        executor = ActionExecutor(LedgerState())
        assert executor.process_enabled("auto_refunds") is True

    def test_quarantine_isolates_the_record(self) -> None:
        event = scenario_event("bad_record")
        executor, _, (result,) = run(event)
        assert result.status is ActionStatus.EXECUTED
        assert executor.is_quarantined(event.record_id) and executor.quarantined() == (event.record_id,)

    def test_escalation_approved_at_depth_zero(self) -> None:
        event = scenario_event("over_limit_approval")
        executor, _, _ = run(event)
        (path,) = executor.escalations()
        assert path.approver == "internal_audit" and path.depth == 0

    def test_escalation_to_unknown_role_fails(self) -> None:
        _, _, (result,) = run(manual_event(TargetedAction(Verb.ESCALATE, "ceo")))
        assert result.status is ActionStatus.FAILED and "ceo" in result.detail

    def test_exhausted_escalation_fails(self) -> None:
        graph = AuthorityGraph((AuthorityNode("cfo", 1000),))
        event = manual_event(TargetedAction(Verb.ESCALATE, "cfo"), context={"amount": 5000.0})
        executor, _, (result,) = run(event, authority=graph)
        assert result.status is ActionStatus.FAILED and executor.escalations() == ()

    @pytest.mark.parametrize(
        "action,channel",
        [
            (Alert(Severity.HIGH, "Receivables at risk"), "management"),
            (Finding(Severity.LOW, "Round sum"), "audit_log"),
            (TargetedAction(Verb.FLAG, "anomaly"), "anomaly_flags"),
            (TargetedAction(Verb.RECOMMEND, "markdown"), "recommendations"),
            (TargetedAction(Verb.REPORT, "churn"), "reports"),
        ],
    )
    def test_notifications(self, action, channel: str) -> None:
        executor, _, (result,) = run(manual_event(action))
        (note,) = executor.notifications()
        assert isinstance(note, Notification) and note.channel == channel and note.verb is action.verb
        assert result.status is ActionStatus.EXECUTED

    def test_drilldown_without_investigator_is_skipped(self) -> None:
        event = scenario_event("margin_squeeze")
        _, _, results = run(event)
        assert [r.status for r in results] == [ActionStatus.EXECUTED, ActionStatus.SKIPPED]

    def test_drilldown_with_investigator(self, backend: OfflineBackend) -> None:
        event = scenario_event("margin_squeeze")
        executor, _, results = run(event, investigator=InvestigatorAgent(backend))
        assert results[1].status is ActionStatus.EXECUTED and "raw_cotton_price" in results[1].detail
        assert executor.investigations()[0].subject == "gross_margin"

    def test_unknown_event(self) -> None:
        with pytest.raises(KeyError):
            ActionExecutor(LedgerState()).execute("EVT-404")

    def test_concurrent_execution_resolves_each_action_once(self) -> None:
        event = scenario_event("large_txn")
        ledger = ledger_with(event)
        executor = ActionExecutor(ledger)
        results: list = []
        barrier = threading.Barrier(8)

        def work() -> None:
            barrier.wait()
            results.extend(executor.execute(event.event_id))

        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(results) == 3 and len(executor.escalations()) == 1 and len(executor.held_payments()) == 1

    def test_default_authority_chain(self) -> None:
        assert DEFAULT_AUTHORITY.escalates_to("clerk") == ("finance_manager",)
        assert {"finance_manager", "vp_finance", "cfo", "internal_audit"} <= set(DEFAULT_AUTHORITY.roles())

    def test_full_timeline_end_state(self, backend: OfflineBackend) -> None:
        events = events_from(StreamSimulator(START).records())
        ledger = ledger_with(*events)
        executor = ActionExecutor(ledger, investigator=InvestigatorAgent(backend), clock=lambda: FIXED_NOW)
        results = executor.execute_all()
        assert results and all(r.status is ActionStatus.EXECUTED for r in results)
        assert all(ledger.pending_actions(e.event_id) == () for e in events)
        assert len(executor.held_payments()) == 2 and len(executor.purchase_orders()) == 1
        assert executor.process_enabled("auto_refunds") is False and len(executor.quarantined()) == 1
        assert sorted(p.approver for p in executor.escalations()) == ["cfo", "internal_audit", "vp_finance"]
        assert sorted(r.subject for r in executor.investigations()) == ["gross_margin", "revenue", "revenue"]
        assert Counter(n.channel for n in executor.notifications()) == {
            "management": 5,
            "audit_log": 5,
            "anomaly_flags": 1,
            "recommendations": 1,
            "reports": 2,
        }
        assert executor.execute_all() == ()

    def test_observers_return_tuples(self) -> None:
        executor = ActionExecutor(LedgerState())
        for observer in (
            executor.held_payments,
            executor.purchase_orders,
            executor.quarantined,
            executor.escalations,
            executor.notifications,
            executor.investigations,
        ):
            assert observer() == ()

    def test_module_exposes_no_mutable_defaults(self) -> None:
        assert isinstance(executor_module.DEFAULT_AUTHORITY, AuthorityGraph)


# ================================================================ StreamSimulator


class TestStreamSimulator:
    def test_scenarios_cover_all_14_rules(self) -> None:
        assert set(SCENARIOS) == set(ALL_RULES) and len(SCENARIOS) == 14

    def test_all_six_streams_are_emitted(self) -> None:
        assert {r.stream for r in StreamSimulator(START).records()} == set(Stream)

    def test_every_record_carries_its_stream_schema(self) -> None:
        for record in StreamSimulator(START).records():
            assert STREAM_SCHEMAS[record.stream] <= set(record), record.record_id

    def test_every_record_matches_exact_stream_schema(self) -> None:
        for record in StreamSimulator(START).records():
            assert set(record.fields) == set(STREAM_SCHEMAS[record.stream]), record.record_id

    @pytest.mark.parametrize("rule", sorted(SCENARIOS))
    def test_each_scenario_fires_its_rule_once_on_its_last_record(self, rule: str) -> None:
        records = StreamSimulator(START).scenario(rule)
        fired = [(outcome.rule.name, record.record_id) for _, outcome, record in replay(records)]
        assert fired == [(rule, records[-1].record_id)]

    def test_full_timeline_fires_every_rule_exactly_once(self) -> None:
        records = StreamSimulator(START).records()
        assert [r.timestamp for r in records] == sorted(r.timestamp for r in records)
        assert len({r.record_id for r in records}) == len(records)
        fired = Counter(outcome.rule.name for _, outcome, _ in replay(records))
        assert fired == Counter(ALL_RULES)

    def test_iteration_matches_records_and_is_deterministic(self) -> None:
        assert tuple(StreamSimulator(START)) == StreamSimulator(START).records()

    def test_weekend_payment_is_posted_on_a_weekend(self) -> None:
        last = StreamSimulator(START).scenario("weekend_round_payment")[-1]
        assert last.timestamp.weekday() >= 5 and last["is_weekend"] == 1

    def test_unknown_scenario_and_naive_start(self) -> None:
        with pytest.raises(KeyError):
            StreamSimulator(START).scenario("no_such_rule")
        with pytest.raises(ValueError):
            StreamSimulator(datetime(2026, 1, 5))

    def test_simulator_module_has_a_scenario_per_rule(self) -> None:
        assert simulator_module.SCENARIOS == SCENARIOS
