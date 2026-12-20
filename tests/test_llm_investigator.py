"""Tests for the LLM investigator, its narrative reports and rule suggestions.

Modules: ledgerwise.agents.narrative, ledgerwise.agents.llm_model and the
small extension of ledgerwise.agents.investigator_agent (an optional
``narrative`` on ModelTurn and InvestigationReport).

Every test runs offline. The autouse ``no_network`` fixture makes any socket
connection or DNS lookup fail, and the LLM is replaced by ``FakeChatClient``,
which replays canned replies and records every request. The one live test is
marked ``live`` and runs only with ``-m live`` and a real OPENAI_API_KEY.

Testing strategy (partitions):

LLMSettings
- api key: present in the environment / missing / blank -> MissingApiKeyError.
- model: default / overridden by LEDGERWISE_LLM_MODEL.
- repr: never contains the key.
- limits: timeout, max_output_tokens, max_rows positive / non-positive.

check_rule_text (our grammar and validator judge LLM-written rules)
- valid rule / several valid rules.
- syntax error / semantic error (metric not in the stream's schema) /
  empty text (no rule at all) -> valid False with issues.

Value types (Narrative, CauseExplanation, RuleSuggestion)
- frozen; tuples only; empty summary or inconsistent valid flag rejected.

LLMInvestigatorModel (driven by the real InvestigatorAgent and OfflineBackend)
- reply kind: tool calls / final structured answer / wrap-up turn (no tools
  offered, the loop ends).
- message building: system prompt first, tool results carry the ids of the
  calls they answer, the narrative schema is always requested.
- tool arguments: valid / null fields dropped / malformed JSON / unknown
  tool -> an error exchange, the loop goes on.
- tool output: small result / more rows than max_rows -> truncated and
  flagged, never silently.
- failure: client raises / final answer is not valid JSON / refusal ->
  planner fallback for the rest of that investigation, reason recorded,
  the client is not called again for that event.
- hung request: the whole investigation has a wall-clock budget far below the
  runtime ack timeout, and a blocking fake falls back to the planner.
- suggested rule in the narrative: valid / invalid / absent.
- concurrency: 8 investigations at once share one model.
- rep: _check_rep rejects corrupted counters.
- default agent: still the offline PlannerModel, narrative None.

suggest_rule (plain English -> checked LedgerPolicy draft)
- valid on the first attempt / invalid then repaired with the issues fed
  back / invalid on every attempt -> valid False.
- empty request or max_attempts outside 1..5 -> ValueError; client failure
  propagates as LLMUnavailableError.

OpenAIChatClient (adapter over the OpenAI SDK, with a fake SDK object)
- request: strict tools, json_schema response format, no ``tools`` key
  when none are offered.
- reply: text / tool calls / refusal converted to ChatReply.
- SDK error -> LLMUnavailableError.
"""

from __future__ import annotations

import io
import json
import os
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import dataclasses
import openai
import pytest

from conftest import read_policy
from ledgerwise import llm_demo
from ledgerwise.agents import llm_model
from ledgerwise.agents.investigator_agent import (
    InvestigationReport,
    InvestigatorAgent,
    OfflineBackend,
    PlannerModel,
)
from ledgerwise.agents.llm_model import (
    DEFAULT_MODEL,
    NARRATIVE_SCHEMA,
    TOOL_SCHEMAS,
    ChatReply,
    ChatToolCall,
    LLMInvestigatorModel,
    LLMSettings,
    LLMUnavailableError,
    MissingApiKeyError,
    OpenAIChatClient,
    suggest_rule,
)
from ledgerwise.agents.narrative import (
    CauseExplanation,
    Confidence,
    Narrative,
    RuleSuggestion,
    check_rule_text,
)
from ledgerwise.domain.records import AuditEvent, Role
from ledgerwise.domain.window_store import WindowStore
from ledgerwise.dsl.ast import SimpleAction, TargetedAction, Verb
from ledgerwise.dsl.evaluator import Evaluator
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.streaming.simulator import StreamSimulator

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
POLICIES = (
    (Role.ANALYST, parse_policy(read_policy("analyst")).policy),
    (Role.AUDIT, parse_policy(read_policy("audit")).policy),
)
DRILL_MARGIN = TargetedAction(Verb.DRILLDOWN, "gross_margin")
VALID_RULE = 'RULE big_refund ON returns\n  WHEN refund_amount > 5000\n  THEN ALERT HIGH "Large refund"\nEND'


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


# ================================================================ helpers


class FakeChatClient:
    """Replays canned replies (or raises canned exceptions), thread-safely."""

    def __init__(self, replies=(), default=None) -> None:
        self._replies = list(replies)
        self._default = default
        self._lock = threading.Lock()
        self.requests: list[dict] = []

    def complete(self, messages, tools, response_schema):
        with self._lock:
            self.requests.append({"messages": messages, "tools": tools, "schema": response_schema})
            reply = self._replies.pop(0) if self._replies else self._default
        if isinstance(reply, BaseException):
            raise reply
        if reply is None:
            raise AssertionError("FakeChatClient ran out of replies")
        return reply


class HangingChatClient:
    """A fake LLM that blocks until released; never touches the network."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.requests = 0

    def complete(self, messages, tools, response_schema):
        self.requests += 1
        self.release.wait(2.0)
        return answer()


def calls(*pairs: tuple[str, object]) -> ChatReply:
    """A reply asking for tools; arguments may be a dict or raw JSON text."""
    return ChatReply(
        "",
        tuple(
            ChatToolCall(f"call_{i}", name, args if isinstance(args, str) else json.dumps(args))
            for i, (name, args) in enumerate(pairs)
        ),
        "tool_calls",
    )


def answer(summary="Margin fell because raw cotton got dearer.", *, causes=None, rule=None, confidence="high") -> ChatReply:
    payload = {
        "summary": summary,
        "causes": causes if causes is not None else [{"metric": "raw_cotton_price", "explanation": "up 18%"}],
        "recommended_actions": ["Renegotiate the cotton contract"],
        "confidence": confidence,
        "suggested_rule": rule,
    }
    return ChatReply(json.dumps(payload), (), "stop")


def scenario_event(rule: str) -> AuditEvent:
    store = WindowStore()
    evaluator = Evaluator(store)
    fired = []
    for record in StreamSimulator(START).scenario(rule):
        store.add(record)
        for role, policy in POLICIES:
            for outcome in evaluator.evaluate(policy, record.stream, record):
                if outcome.fired:
                    fired.append(AuditEvent.from_outcome(f"EVT-{len(fired) + 1:04d}", role, outcome, record))
    (event,) = fired
    return event


def investigate(client, backend, *, max_tool_rounds=4, event=None, action=DRILL_MARGIN, model=None):
    model = model or LLMInvestigatorModel(client, model_name="fake-llm")
    agent = InvestigatorAgent(backend, model, max_tool_rounds=max_tool_rounds)
    return agent.investigate(event or scenario_event("margin_squeeze"), action), model


# ================================================================ LLMSettings


class TestLLMSettings:
    def test_reads_the_key_and_default_model_from_the_environment(self) -> None:
        settings = LLMSettings.from_env({"OPENAI_API_KEY": "sk-test-123"})
        assert settings.api_key == "sk-test-123" and settings.model == DEFAULT_MODEL

    def test_model_can_be_overridden(self) -> None:
        settings = LLMSettings.from_env({"OPENAI_API_KEY": "sk-x", "LEDGERWISE_LLM_MODEL": "my-model"})
        assert settings.model == "my-model"

    @pytest.mark.parametrize("environ", [{}, {"OPENAI_API_KEY": ""}, {"OPENAI_API_KEY": "   "}])
    def test_missing_or_blank_key_is_rejected(self, environ) -> None:
        with pytest.raises(MissingApiKeyError):
            LLMSettings.from_env(environ)
        assert issubclass(MissingApiKeyError, ValueError)

    def test_repr_never_shows_the_key(self) -> None:
        settings = LLMSettings("sk-secret-value")
        assert "sk-secret-value" not in repr(settings) and "sk-secret-value" not in str(settings)

    def test_default_request_timeout_is_well_below_the_runtime_ack_timeout(self) -> None:
        settings = LLMSettings("sk-x")
        assert settings.timeout_s <= 10.0

    @pytest.mark.parametrize("field", ["timeout_s", "max_output_tokens", "max_rows"])
    def test_limits_must_be_positive(self, field) -> None:
        with pytest.raises(ValueError):
            LLMSettings("sk-x", **{field: 0})

    def test_settings_are_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            LLMSettings("sk-x").model = "other"  # type: ignore[misc]


# ================================================================ check_rule_text


class TestCheckRuleText:
    def test_valid_rule_passes_our_grammar_and_validator(self) -> None:
        result = check_rule_text(VALID_RULE, request="alert on big refunds")
        assert result.valid and result.issues == () and result.rule_names == ("big_refund",)
        assert result.request == "alert on big refunds" and result.attempts == 1

    def test_several_valid_rules(self) -> None:
        second = VALID_RULE.replace("big_refund", "big_refund_two")
        assert check_rule_text(VALID_RULE + "\n\n" + second).rule_names == ("big_refund", "big_refund_two")

    def test_syntax_error_is_reported_with_its_position(self) -> None:
        result = check_rule_text(VALID_RULE.replace("WHEN", "WHN"))
        assert not result.valid and any(issue.startswith("line ") for issue in result.issues)

    def test_semantic_error_is_reported(self) -> None:
        result = check_rule_text(VALID_RULE.replace("refund_amount", "overdue_amount"))
        assert not result.valid and any("overdue_amount" in issue for issue in result.issues)

    @pytest.mark.parametrize("text", ["", "   ", "# only a comment"])
    def test_text_without_a_rule_is_invalid(self, text) -> None:
        result = check_rule_text(text)
        assert not result.valid and result.issues


# ================================================================ value types


class TestValueTypes:
    def test_narrative_is_frozen_and_holds_tuples(self) -> None:
        narrative = Narrative(
            "summary", (CauseExplanation("revenue", "fell"),), ("act",), Confidence.HIGH, None, "fake-llm"
        )
        assert isinstance(narrative.causes, tuple) and isinstance(narrative.recommended_actions, tuple)
        with pytest.raises(dataclasses.FrozenInstanceError):
            narrative.summary = "x"  # type: ignore[misc]

    def test_narrative_rejects_an_empty_summary_and_lists(self) -> None:
        with pytest.raises(ValueError):
            Narrative("", (), (), Confidence.LOW, None, "fake-llm")
        with pytest.raises(TypeError):
            Narrative("s", [], (), Confidence.LOW, None, "fake-llm")  # type: ignore[arg-type]

    def test_rule_suggestion_valid_flag_must_match_its_issues(self) -> None:
        with pytest.raises(ValueError):
            RuleSuggestion("req", VALID_RULE, True, ("line 1:0 broken",), ("big_refund",))
        with pytest.raises(ValueError):
            RuleSuggestion("req", VALID_RULE, False, (), ("big_refund",))


# ================================================================ LLMInvestigatorModel


class TestLLMInvestigator:
    def test_tool_round_then_structured_answer(self, backend) -> None:
        client = FakeChatClient(
            [
                calls(("query_sql", {"sql": "SELECT COUNT(*) AS n FROM metric_daily"}), ("trace_root_causes", {"metric": "gross_margin", "anomalous": None})),
                answer(rule=VALID_RULE),
            ]
        )
        report, model = investigate(client, backend)
        assert isinstance(report, InvestigationReport) and report.rounds_used == 1 and not report.wrapped_up
        assert [x.call.name for x in report.exchanges] == ["query_sql", "trace_root_causes"]
        assert all(x.ok for x in report.exchanges) and report.root_causes
        narrative = report.narrative
        assert isinstance(narrative, Narrative) and narrative.generated_by == "fake-llm"
        assert report.summary == narrative.summary and narrative.fallback_reason is None
        assert narrative.causes == (CauseExplanation("raw_cotton_price", "up 18%"),)
        assert narrative.confidence is Confidence.HIGH and narrative.recommended_actions == ("Renegotiate the cotton contract",)
        assert narrative.suggested_rule is not None and narrative.suggested_rule.valid
        assert model.calls == 2 and model.fallbacks == 0

    def test_messages_pair_tool_results_with_their_calls(self, backend) -> None:
        client = FakeChatClient([calls(("query_sql", {"sql": "SELECT 1 AS one"})), answer()])
        investigate(client, backend)
        first, second = client.requests
        assert first["messages"][0]["role"] == "system" and first["messages"][1]["role"] == "user"
        assert "gross_margin" in first["messages"][1]["content"]
        assert {t["function"]["name"] for t in first["tools"]} == {t["function"]["name"] for t in TOOL_SCHEMAS}
        assert first["schema"] == NARRATIVE_SCHEMA and second["schema"] == NARRATIVE_SCHEMA
        assistant, tool = second["messages"][2], second["messages"][3]
        assert assistant["role"] == "assistant" and tool["role"] == "tool"
        assert tool["tool_call_id"] == assistant["tool_calls"][0]["id"]
        assert json.loads(tool["content"])["rows"] == [[1]]

    def test_wrap_up_turn_offers_no_tools_and_ends_the_loop(self, backend) -> None:
        sql = calls(("query_sql", {"sql": "SELECT 1 AS one"}))
        client = FakeChatClient([sql, answer("Out of budget, best answer.")])
        report, _ = investigate(client, backend, max_tool_rounds=1)
        assert report.wrapped_up and report.rounds_used == 1
        wrap = client.requests[-1]
        assert wrap["tools"] == () and wrap["schema"] == NARRATIVE_SCHEMA
        assert wrap["messages"][-1]["role"] == "user" and "final" in wrap["messages"][-1]["content"].lower()
        assert report.summary == "Out of budget, best answer."

    def test_null_arguments_are_dropped_before_the_tool_runs(self, backend) -> None:
        args = {"table": "vendor_payments", "operation": "top_n", "column": "amount", "by": None, "agg": None,
                "comparator": None, "value": None, "n": None}
        client = FakeChatClient([calls(("analyze", args)), answer()])
        report, _ = investigate(client, backend)
        (exchange,) = report.exchanges
        assert exchange.ok and "by" not in exchange.call.arguments and len(exchange.output) == 5

    @pytest.mark.parametrize("bad", [("query_sql", "{not json"), ("drop_database", {"x": 1}), ("query_sql", "[1, 2]")])
    def test_bad_tool_calls_become_error_exchanges(self, backend, bad) -> None:
        client = FakeChatClient([calls(bad), answer()])
        report, _ = investigate(client, backend)
        (exchange,) = report.exchanges
        assert not exchange.ok and exchange.error
        tool_message = client.requests[1]["messages"][3]
        assert "error" in json.loads(tool_message["content"])

    def test_large_results_are_truncated_and_flagged(self, backend) -> None:
        client = FakeChatClient([calls(("query_sql", {"sql": "SELECT * FROM metric_daily"})), answer()])
        model = LLMInvestigatorModel(client, model_name="fake-llm", max_rows=3)
        investigate(client, backend, model=model)
        payload = json.loads(client.requests[1]["messages"][3]["content"])
        assert len(payload["rows"]) == 3 and payload["truncated"] is True and payload["row_count"] > 3

    @pytest.mark.parametrize(
        "failure",
        [
            LLMUnavailableError("APIConnectionError: connection refused"),
            ChatReply("{this is not json", (), "stop"),
            ChatReply("", (), "stop", refusal="I can't help with that"),
        ],
        ids=["client-error", "invalid-json", "refusal"],
    )
    def test_failures_fall_back_to_the_planner(self, backend, failure) -> None:
        client = FakeChatClient([failure])
        report, model = investigate(client, backend)
        planner = InvestigatorAgent(backend).investigate(scenario_event("margin_squeeze"), DRILL_MARGIN)
        assert report.root_causes == planner.root_causes == ("stockout_days", "raw_cotton_price")
        narrative = report.narrative
        assert narrative is not None and narrative.generated_by == "planner"
        assert narrative.fallback_reason and report.summary == narrative.summary
        assert len(client.requests) == 1 and model.fallbacks == 1
        assert model.degraded_events() == (report.event_id,)

    def test_hung_llm_call_falls_back_within_the_investigation_budget(self, backend, monkeypatch) -> None:
        monkeypatch.setattr(llm_model, "INVESTIGATION_TIMEOUT_S", 0.05)
        client = HangingChatClient()
        try:
            started = time.monotonic()
            report, model = investigate(client, backend)
            elapsed = time.monotonic() - started
        finally:
            client.release.set()

        assert elapsed < 0.5
        assert client.requests == 1 and model.fallbacks == 1
        narrative = report.narrative
        assert narrative is not None and narrative.generated_by == "planner"
        assert narrative.fallback_reason and "timeout" in narrative.fallback_reason.lower()

    def test_invalid_suggested_rule_is_kept_but_marked_invalid(self, backend) -> None:
        client = FakeChatClient([answer(rule="RULE oops ON sales WHN revenue > 1 THEN ALERT END")])
        report, _ = investigate(client, backend)
        suggestion = report.narrative.suggested_rule
        assert suggestion is not None and not suggestion.valid and suggestion.issues

    def test_no_suggested_rule_gives_none(self, backend) -> None:
        report, _ = investigate(FakeChatClient([answer(rule=None)]), backend)
        assert report.narrative.suggested_rule is None

    def test_explain_uses_the_stream_metric(self, backend) -> None:
        client = FakeChatClient([answer()])
        report, _ = investigate(client, backend, event=scenario_event("revenue_spike"), action=SimpleAction(Verb.EXPLAIN))
        assert report.subject == "revenue" and "revenue" in client.requests[0]["messages"][1]["content"]

    def test_eight_concurrent_investigations_share_one_model(self, backend) -> None:
        client = FakeChatClient(default=answer())
        model = LLMInvestigatorModel(client, model_name="fake-llm")
        agent = InvestigatorAgent(backend, model)
        event = scenario_event("margin_squeeze")
        reports: list[InvestigationReport] = []
        errors: list[BaseException] = []
        barrier = threading.Barrier(8)

        def worker(i: int) -> None:
            try:
                barrier.wait()
                reports.append(agent.investigate(dataclasses.replace(event, event_id=f"EVT-C{i}"), DRILL_MARGIN))
            except BaseException as exc:  # noqa: BLE001 - asserted below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not errors and len(reports) == 8
        assert all(r.narrative and r.narrative.generated_by == "fake-llm" for r in reports)
        assert model.calls == 8 and model.fallbacks == 0
        model._check_rep()

    def test_check_rep_rejects_corrupted_counters(self) -> None:
        model = LLMInvestigatorModel(FakeChatClient(), model_name="fake-llm")
        model._check_rep()
        model._fallbacks = model._calls + 1
        with pytest.raises(AssertionError):
            model._check_rep()

    def test_constructor_validates_its_arguments(self) -> None:
        with pytest.raises(TypeError):
            LLMInvestigatorModel(object())  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            LLMInvestigatorModel(FakeChatClient(), model_name="")
        with pytest.raises(ValueError):
            LLMInvestigatorModel(FakeChatClient(), max_rows=0)

    def test_from_env_without_a_key_fails_loudly(self, monkeypatch) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with pytest.raises(MissingApiKeyError):
            LLMInvestigatorModel.from_env()

    def test_default_agent_is_still_the_offline_planner(self, backend) -> None:
        report = InvestigatorAgent(backend).investigate(scenario_event("margin_squeeze"), DRILL_MARGIN)
        assert report.narrative is None and report.root_causes == ("stockout_days", "raw_cotton_price")
        assert isinstance(InvestigatorAgent()._model, PlannerModel)

    def test_tool_schemas_are_strict(self) -> None:
        assert {t["function"]["name"] for t in TOOL_SCHEMAS} == {
            "query_sql", "analyze", "search_documents", "make_chart", "trace_root_causes"
        }
        for tool in TOOL_SCHEMAS:
            function = tool["function"]
            params = function["parameters"]
            assert function["strict"] is True and params["additionalProperties"] is False
            assert sorted(params["required"]) == sorted(params["properties"])
        assert NARRATIVE_SCHEMA["strict"] is True


# ================================================================ suggest_rule


class TestSuggestRule:
    def test_valid_on_the_first_attempt(self) -> None:
        client = FakeChatClient([ChatReply(json.dumps({"rule": VALID_RULE}), (), "stop")])
        suggestion = suggest_rule("alert when a refund is above 5000", client)
        assert suggestion.valid and suggestion.attempts == 1 and suggestion.rule_names == ("big_refund",)
        system = client.requests[0]["messages"][0]["content"]
        assert "grammar LedgerPolicy" in system and "refund_amount" in system
        assert client.requests[0]["tools"] == ()

    def test_invalid_draft_is_repaired_with_the_issues_fed_back(self) -> None:
        broken = VALID_RULE.replace("refund_amount", "overdue_amount")
        client = FakeChatClient(
            [ChatReply(json.dumps({"rule": broken}), (), "stop"), ChatReply(json.dumps({"rule": VALID_RULE}), (), "stop")]
        )
        suggestion = suggest_rule("alert on big refunds", client)
        assert suggestion.valid and suggestion.attempts == 2
        assert "overdue_amount" in client.requests[1]["messages"][-1]["content"]

    def test_invalid_on_every_attempt(self) -> None:
        broken = ChatReply(json.dumps({"rule": "RULE x ON sales WHN END"}), (), "stop")
        suggestion = suggest_rule("anything", FakeChatClient(default=broken), max_attempts=3)
        assert not suggestion.valid and suggestion.attempts == 3 and suggestion.issues

    @pytest.mark.parametrize("kwargs", [{"request": ""}, {"request": "x", "max_attempts": 0}, {"request": "x", "max_attempts": 6}])
    def test_bad_arguments_are_rejected(self, kwargs) -> None:
        with pytest.raises(ValueError):
            suggest_rule(client=FakeChatClient(), **kwargs)

    def test_client_failure_propagates(self) -> None:
        with pytest.raises(LLMUnavailableError):
            suggest_rule("x", FakeChatClient([LLMUnavailableError("down")]))


# ================================================================ OpenAIChatClient


class FakeSDK:
    """Mimics ``client.chat.completions.create`` of the OpenAI SDK."""

    def __init__(self, message=None, error=None) -> None:
        self.kwargs: dict = {}
        self._message = message
        self._error = error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.kwargs = kwargs
        if self._error:
            raise self._error
        return SimpleNamespace(choices=[SimpleNamespace(message=self._message, finish_reason="stop")])


class TestOpenAIChatClient:
    def test_request_shape_and_text_reply(self) -> None:
        sdk = FakeSDK(SimpleNamespace(content='{"a": 1}', tool_calls=None, refusal=None))
        client = OpenAIChatClient(LLMSettings("sk-x", model="m-1", max_output_tokens=777), sdk_client=sdk)
        reply = client.complete(({"role": "user", "content": "hi"},), TOOL_SCHEMAS, NARRATIVE_SCHEMA)
        assert reply == ChatReply('{"a": 1}', (), "stop", None)
        kwargs = sdk.kwargs
        assert kwargs["model"] == "m-1" and kwargs["max_completion_tokens"] == 777
        assert kwargs["tools"] and all(t["function"]["strict"] for t in kwargs["tools"])
        assert kwargs["response_format"] == {"type": "json_schema", "json_schema": NARRATIVE_SCHEMA}
        assert kwargs["messages"] == [{"role": "user", "content": "hi"}]

    def test_no_tools_key_when_none_are_offered(self) -> None:
        sdk = FakeSDK(SimpleNamespace(content="x", tool_calls=None, refusal=None))
        OpenAIChatClient(LLMSettings("sk-x"), sdk_client=sdk).complete(({"role": "user", "content": "hi"},), (), None)
        assert "tools" not in sdk.kwargs and "response_format" not in sdk.kwargs

    def test_tool_calls_and_refusals_are_converted(self) -> None:
        call = SimpleNamespace(id="c1", function=SimpleNamespace(name="query_sql", arguments='{"sql": "SELECT 1"}'))
        sdk = FakeSDK(SimpleNamespace(content=None, tool_calls=[call], refusal="no"))
        reply = OpenAIChatClient(LLMSettings("sk-x"), sdk_client=sdk).complete(({"role": "user", "content": "hi"},), TOOL_SCHEMAS, None)
        assert reply.text == "" and reply.refusal == "no"
        assert reply.tool_calls == (ChatToolCall("c1", "query_sql", '{"sql": "SELECT 1"}'),)

    def test_sdk_errors_become_llm_unavailable(self) -> None:
        sdk = FakeSDK(error=openai.OpenAIError("rate limited"))
        with pytest.raises(LLMUnavailableError, match="rate limited"):
            OpenAIChatClient(LLMSettings("sk-x"), sdk_client=sdk).complete(({"role": "user", "content": "hi"},), (), None)


# ================================================================ llm_demo (command line)


class TestLLMDemo:
    def test_offline_run_prints_every_investigation(self, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)  # charts go to tmp_path/out/charts
        out = io.StringIO()
        assert llm_demo.main(["--offline", "--scenario", "margin_squeeze"], out=out, environ={}) == 0
        text = out.getvalue()
        assert "offline planner" in text and "margin_squeeze: DRILLDOWN gross_margin" in text
        assert "raw_cotton_price" in text

    def test_missing_key_exits_with_status_2(self) -> None:
        out = io.StringIO()
        assert llm_demo.main(["--scenario", "margin_squeeze"], out=out, environ={}) == 2
        assert "OPENAI_API_KEY" in out.getvalue()

    def test_suggest_needs_the_llm(self) -> None:
        out = io.StringIO()
        assert llm_demo.main(["--offline", "--suggest", "x"], out=out, environ={}) == 2

    def test_formatting_shows_narrative_and_rule_verdict(self, backend) -> None:
        client = FakeChatClient([answer(rule="RULE oops ON sales WHN revenue > 1 THEN ALERT END")])
        report, _ = investigate(client, backend)
        text = llm_demo.format_report(report)
        assert "written by: fake-llm" in text and "cause raw_cotton_price" in text
        assert "REJECTED by LedgerPolicy" in text and "recommend: Renegotiate" in text


# ================================================================ live (opt-in)


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("OPENAI_API_KEY"), reason="needs OPENAI_API_KEY")
def test_live_investigation_against_openai(backend, monkeypatch) -> None:
    monkeypatch.undo()  # the live test needs the network
    report = InvestigatorAgent(backend, LLMInvestigatorModel.from_env()).investigate(
        scenario_event("margin_squeeze"), DRILL_MARGIN
    )
    assert report.narrative is not None and report.summary
