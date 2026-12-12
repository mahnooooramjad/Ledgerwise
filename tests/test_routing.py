"""Tests for recursive search and routing (ledgerwise.routing.escalation_router).

Covers AuthorityNode, AuthorityGraph, EscalationPath, resolve_escalation,
MetricDependencyGraph (alias DependencyGraph), RootCauseTrace,
trace_root_causes and EscalationError.

Testing strategy (partitions):

AuthorityNode
- limit: 0 / positive / infinite (accepted); negative / NaN (ValueError).
- role: identifier / empty (ValueError); escalates_to: tuple / list
  (TypeError) / duplicate targets (ValueError).

AuthorityGraph (immutable ADT)
- roles: unique / duplicated (ValueError); escalation targets: known /
  unknown (ValueError); self-loop and cycles allowed.
- lookup: known role / unknown role (KeyError).
- with_availability: returns a new graph, the original is unchanged.
- rep exposure: observers return tuples / immutable nodes.
- _check_rep: corrupted index or dangling target raises AssertionError.

resolve_escalation (recursive, level by level)
- base case 1: the start role approves at depth 0; amount == limit
  (boundary) approves, amount just above does not.
- recursion: approver at depth k = 1, 2, 3; unavailable roles are passed
  through; nearest approver wins over a preferred but deeper one; ties at
  one depth go to the first in escalation order.
- base case 2: chain exhausted / start has no superiors -> EscalationError
  listing every role examined.
- base case 3: cycles (A -> B -> A) and self-loops terminate with
  EscalationError or the approver, never RecursionError; number of
  recursive calls <= |V| + 1.
- inputs: unknown start (KeyError); negative / NaN amount (ValueError).
- long chains (300 levels) stay within the recursion limit.

MetricDependencyGraph (immutable ADT)
- drivers named but not declared become leaves; duplicates (ValueError);
  list instead of tuple (TypeError); unknown metric lookup (KeyError).
- rep exposure and _check_rep corruption, as for AuthorityGraph.

trace_root_causes (recursive, depth first)
- base case: metric is a leaf / has no suspect drivers -> itself.
- no anomaly set: every reachable leaf is a root cause, in driver order.
- anomaly set: only anomalous drivers are followed; deepest anomalous
  nodes are the root causes; normal intermediate nodes stop the trace.
- diamond (shared driver): root cause listed once, both paths kept.
- cycles and self-loops terminate; anomaly names outside the graph
  (ValueError); unknown metric (KeyError).
- integration: the DRILLDOWN target of margin_squeeze.

DTOs: EscalationPath and RootCauseTrace are frozen with tuple fields and
check their own invariants.
"""

from __future__ import annotations

import dataclasses
import math
from types import MappingProxyType

import pytest

import ledgerwise.routing.escalation_router as router
from ledgerwise.dsl.ast import TargetedAction, Verb
from ledgerwise.dsl.parser import parse_policy
from ledgerwise.routing.escalation_router import (
    AuthorityGraph,
    AuthorityNode,
    DependencyGraph,
    EscalationError,
    EscalationPath,
    MetricDependencyGraph,
    RootCauseTrace,
    resolve_escalation,
    trace_root_causes,
)

from conftest import read_policy


def chain(**overrides: AuthorityNode) -> AuthorityGraph:
    """clerk (1k) -> finance_manager (10k) -> vp_finance (100k) -> cfo (1M)."""
    nodes = {
        "clerk": AuthorityNode("clerk", 1_000, True, ("finance_manager",)),
        "finance_manager": AuthorityNode("finance_manager", 10_000, True, ("vp_finance",)),
        "vp_finance": AuthorityNode("vp_finance", 100_000, True, ("cfo",)),
        "cfo": AuthorityNode("cfo", 1_000_000, True, ()),
    }
    nodes.update(overrides)
    return AuthorityGraph(tuple(nodes.values()))


MARGIN = MetricDependencyGraph(
    {
        "gross_margin": ("revenue", "unit_cost"),
        "unit_cost": ("raw_cotton_price", "freight_rate"),
    }
)


# ================================================================ AuthorityNode


class TestAuthorityNode:
    @pytest.mark.parametrize("limit", [0, 500.5, math.inf])
    def test_valid_limits(self, limit: float) -> None:
        assert AuthorityNode("cfo", limit).limit == limit

    @pytest.mark.parametrize("limit", [-1, math.nan])
    def test_bad_limits(self, limit: float) -> None:
        with pytest.raises(ValueError):
            AuthorityNode("cfo", limit)

    def test_defaults_available_with_no_superiors(self) -> None:
        node = AuthorityNode("board", math.inf)
        assert node.is_available is True and node.escalates_to == ()

    def test_bad_role_and_targets(self) -> None:
        with pytest.raises(ValueError):
            AuthorityNode("", 1)
        with pytest.raises(TypeError):
            AuthorityNode("clerk", 1, True, ["cfo"])  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            AuthorityNode("clerk", 1, True, ("cfo", "cfo"))

    def test_frozen(self) -> None:
        with pytest.raises(dataclasses.FrozenInstanceError):
            AuthorityNode("cfo", 1).limit = 2  # type: ignore[misc]


# ================================================================ AuthorityGraph


class TestAuthorityGraph:
    def test_lookup_and_roles(self) -> None:
        graph = chain()
        assert graph.roles() == ("clerk", "finance_manager", "vp_finance", "cfo")
        assert graph.node("cfo").limit == 1_000_000
        assert "cfo" in graph and "ceo" not in graph and len(graph) == 4
        with pytest.raises(KeyError):
            graph.node("ceo")

    def test_duplicate_role_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            AuthorityGraph((AuthorityNode("cfo", 1), AuthorityNode("cfo", 2)))

    def test_unknown_target_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            AuthorityGraph((AuthorityNode("clerk", 1, True, ("ghost",)),))

    def test_nodes_must_be_a_tuple(self) -> None:
        with pytest.raises(TypeError):
            AuthorityGraph([AuthorityNode("cfo", 1)])  # type: ignore[arg-type]

    def test_cycles_and_self_loops_are_allowed(self) -> None:
        AuthorityGraph((AuthorityNode("a", 1, True, ("b",)), AuthorityNode("b", 1, True, ("a",))))
        AuthorityGraph((AuthorityNode("a", 1, True, ("a",)),))

    def test_with_availability_returns_a_new_graph(self) -> None:
        graph = chain()
        away = graph.with_availability("vp_finance", False)
        assert away.node("vp_finance").is_available is False
        assert graph.node("vp_finance").is_available is True
        with pytest.raises(KeyError):
            graph.with_availability("ceo", False)

    def test_no_rep_exposure(self) -> None:
        graph = chain()
        assert isinstance(graph.roles(), tuple)
        assert isinstance(graph._nodes, MappingProxyType)  # whitebox
        with pytest.raises(TypeError):
            graph._nodes["cfo"] = AuthorityNode("cfo", 0)  # type: ignore[index]

    def test_corrupted_index_is_caught(self) -> None:
        graph = chain()
        graph._nodes = MappingProxyType({"clerk": graph.node("cfo")})  # key != role
        with pytest.raises(AssertionError):
            graph.roles()

    def test_dangling_target_is_caught(self) -> None:
        graph = chain()
        graph._nodes = MappingProxyType({"clerk": AuthorityNode("clerk", 1, True, ("ghost",))})
        with pytest.raises(AssertionError):
            len(graph)


# ================================================================ resolve_escalation


class TestResolveEscalation:
    def test_base_case_start_approves_at_depth_zero(self) -> None:
        path = resolve_escalation(chain(), "clerk", 500)
        assert (path.approver, path.path, path.depth, path.skipped) == ("clerk", ("clerk",), 0, ())

    def test_amount_equal_to_limit_is_approved(self) -> None:
        assert resolve_escalation(chain(), "clerk", 1_000).approver == "clerk"
        assert resolve_escalation(chain(), "clerk", 1_000.01).approver == "finance_manager"

    @pytest.mark.parametrize(
        "amount,approver,depth",
        [(5_000, "finance_manager", 1), (75_000, "vp_finance", 2), (750_000, "cfo", 3)],
    )
    def test_recursion_finds_approver_at_depth_k(self, amount: float, approver: str, depth: int) -> None:
        path = resolve_escalation(chain(), "clerk", amount)
        assert (path.approver, path.depth) == (approver, depth)
        assert path.path[0] == "clerk" and path.path[-1] == approver
        assert path.skipped == path.path[:-1]

    def test_unavailable_role_is_passed_through(self) -> None:
        graph = chain().with_availability("vp_finance", False)
        path = resolve_escalation(graph, "clerk", 75_000)
        assert path.path == ("clerk", "finance_manager", "vp_finance", "cfo")
        assert path.skipped == ("clerk", "finance_manager", "vp_finance")

    def test_nearest_approver_beats_a_preferred_deeper_one(self) -> None:
        graph = AuthorityGraph(
            (
                AuthorityNode("clerk", 0, True, ("team_lead", "finance_manager")),
                AuthorityNode("team_lead", 0, True, ("dept_head",)),
                AuthorityNode("dept_head", 1_000_000, True, ()),
                AuthorityNode("finance_manager", 10_000, True, ()),
            )
        )
        path = resolve_escalation(graph, "clerk", 5_000)
        assert (path.approver, path.depth) == ("finance_manager", 1)

    def test_tie_at_one_depth_goes_to_first_in_escalation_order(self) -> None:
        graph = AuthorityGraph(
            (
                AuthorityNode("clerk", 0, True, ("controller", "treasurer")),
                AuthorityNode("controller", 10_000, True, ()),
                AuthorityNode("treasurer", 10_000, True, ()),
            )
        )
        assert resolve_escalation(graph, "clerk", 5_000).approver == "controller"

    def test_exhausted_chain_raises(self) -> None:
        with pytest.raises(EscalationError) as info:
            resolve_escalation(chain(), "clerk", 10_000_000)
        assert info.value.examined == ("clerk", "finance_manager", "vp_finance", "cfo")
        assert info.value.start == "clerk" and info.value.amount == 10_000_000

    def test_start_without_superiors_raises(self) -> None:
        with pytest.raises(EscalationError):
            resolve_escalation(chain(), "cfo", 2_000_000)

    def test_cycle_terminates_without_recursion_error(self) -> None:
        graph = AuthorityGraph((AuthorityNode("a", 1, True, ("b",)), AuthorityNode("b", 1, True, ("a",))))
        with pytest.raises(EscalationError) as info:
            resolve_escalation(graph, "a", 100)
        assert info.value.examined == ("a", "b")

    def test_cycle_with_an_approver_finds_it(self) -> None:
        graph = AuthorityGraph(
            (
                AuthorityNode("a", 1, True, ("b",)),
                AuthorityNode("b", 1, True, ("a", "c")),
                AuthorityNode("c", 500, True, ()),
            )
        )
        assert resolve_escalation(graph, "a", 100).path == ("a", "b", "c")

    def test_self_loop_terminates(self) -> None:
        graph = AuthorityGraph((AuthorityNode("a", 1, True, ("a",)),))
        with pytest.raises(EscalationError):
            resolve_escalation(graph, "a", 100)

    def test_recursive_calls_are_bounded_by_node_count(self, monkeypatch) -> None:
        graph = AuthorityGraph(
            tuple(AuthorityNode(f"r{i}", 0, True, (f"r{(i + 1) % 6}", f"r{(i + 2) % 6}")) for i in range(6))
        )
        calls: list[int] = []
        original = router._escalate_level
        monkeypatch.setattr(router, "_escalate_level", lambda *a: calls.append(1) or original(*a))
        with pytest.raises(EscalationError):
            resolve_escalation(graph, "r0", 1)
        assert len(calls) <= len(graph) + 1

    def test_long_chain_stays_within_the_recursion_limit(self) -> None:
        nodes = tuple(AuthorityNode(f"r{i}", i, True, (f"r{i + 1}",) if i < 299 else ()) for i in range(300))
        assert resolve_escalation(AuthorityGraph(nodes), "r0", 299).depth == 299

    def test_bad_inputs(self) -> None:
        with pytest.raises(KeyError):
            resolve_escalation(chain(), "ceo", 1)
        for amount in (-1, math.nan):
            with pytest.raises(ValueError):
                resolve_escalation(chain(), "clerk", amount)

    def test_large_txn_escalate_target_routes_to_vp_finance(self) -> None:
        rule = next(r for r in parse_policy(read_policy("audit")).policy.rules if r.name == "large_txn")
        target = next(a.target for a in rule.actions if isinstance(a, TargetedAction) and a.verb is Verb.ESCALATE)
        assert resolve_escalation(chain(), target, 75_000).path == ("finance_manager", "vp_finance")


# ================================================================ MetricDependencyGraph


class TestMetricDependencyGraph:
    def test_alias(self) -> None:
        assert DependencyGraph is MetricDependencyGraph

    def test_undeclared_drivers_become_leaves(self) -> None:
        assert MARGIN.drivers("gross_margin") == ("revenue", "unit_cost")
        assert MARGIN.drivers("freight_rate") == () and MARGIN.is_leaf("freight_rate")
        assert set(MARGIN.metrics()) == {"gross_margin", "revenue", "unit_cost", "raw_cotton_price", "freight_rate"}
        assert "revenue" in MARGIN and len(MARGIN) == 5

    def test_unknown_metric_raises_key_error(self) -> None:
        with pytest.raises(KeyError):
            MARGIN.drivers("profit")

    def test_bad_construction(self) -> None:
        with pytest.raises(ValueError):
            MetricDependencyGraph({"a": ("b", "b")})
        with pytest.raises(TypeError):
            MetricDependencyGraph({"a": ["b"]})  # type: ignore[dict-item]
        with pytest.raises(ValueError):
            MetricDependencyGraph({"": ("b",)})

    def test_caller_mapping_changes_do_not_leak_in(self) -> None:
        source = {"a": ("b",)}
        graph = MetricDependencyGraph(source)
        source["a"] = ("c",)
        assert graph.drivers("a") == ("b",)

    def test_no_rep_exposure(self) -> None:
        assert isinstance(MARGIN._drivers, MappingProxyType)  # whitebox
        with pytest.raises(TypeError):
            MARGIN._drivers["revenue"] = ("x",)  # type: ignore[index]

    def test_corrupted_rep_is_caught(self) -> None:
        graph = MetricDependencyGraph({"a": ("b",)})
        graph._drivers = MappingProxyType({"a": ("ghost",)})
        with pytest.raises(AssertionError):
            graph.metrics()


# ================================================================ trace_root_causes


class TestTraceRootCauses:
    def test_base_case_leaf_is_its_own_root_cause(self) -> None:
        trace = trace_root_causes(MARGIN, "revenue")
        assert trace.root_causes == ("revenue",) and trace.paths == (("revenue",),) and trace.depth == 0

    def test_without_anomalies_every_reachable_leaf_is_a_root_cause(self) -> None:
        trace = trace_root_causes(MARGIN, "gross_margin")
        assert trace.root_causes == ("revenue", "raw_cotton_price", "freight_rate")
        assert trace.paths == (
            ("gross_margin", "revenue"),
            ("gross_margin", "unit_cost", "raw_cotton_price"),
            ("gross_margin", "unit_cost", "freight_rate"),
        )
        assert trace.depth == 2

    def test_anomalies_lead_to_the_deepest_anomalous_driver(self) -> None:
        trace = trace_root_causes(MARGIN, "gross_margin", frozenset({"gross_margin", "unit_cost", "raw_cotton_price"}))
        assert trace.root_causes == ("raw_cotton_price",)
        assert trace.paths == (("gross_margin", "unit_cost", "raw_cotton_price"),)

    def test_normal_intermediate_node_stops_the_trace(self) -> None:
        # unit_cost looks normal, so its anomalous driver is not reached from gross_margin.
        trace = trace_root_causes(MARGIN, "gross_margin", frozenset({"raw_cotton_price"}))
        assert trace.root_causes == ("gross_margin",)

    def test_no_anomalous_driver_means_the_metric_itself(self) -> None:
        assert trace_root_causes(MARGIN, "unit_cost", frozenset()).root_causes == ("unit_cost",)

    def test_several_anomalous_roots(self) -> None:
        trace = trace_root_causes(MARGIN, "gross_margin", frozenset({"revenue", "unit_cost", "freight_rate"}))
        assert trace.root_causes == ("revenue", "freight_rate")

    def test_diamond_lists_a_shared_root_once(self) -> None:
        graph = MetricDependencyGraph({"top": ("left", "right"), "left": ("base",), "right": ("base",)})
        trace = trace_root_causes(graph, "top")
        assert trace.root_causes == ("base",)
        assert trace.paths == (("top", "left", "base"), ("top", "right", "base"))

    def test_cycle_terminates(self) -> None:
        graph = MetricDependencyGraph({"a": ("b",), "b": ("a",)})
        assert trace_root_causes(graph, "a").paths == (("a", "b"),)

    def test_self_loop_terminates(self) -> None:
        graph = MetricDependencyGraph({"a": ("a",)})
        assert trace_root_causes(graph, "a").root_causes == ("a",)

    def test_recursion_carries_an_immutable_visited_set(self) -> None:
        # whitebox: a node already visited is never entered again.
        graph = MetricDependencyGraph({"a": ("b", "c")})
        paths = router._trace_paths(graph, "a", lambda _: True, frozenset({"b"}))
        assert paths == (("a", "c"),)

    def test_bad_inputs(self) -> None:
        with pytest.raises(KeyError):
            trace_root_causes(MARGIN, "profit")
        with pytest.raises(ValueError):
            trace_root_causes(MARGIN, "gross_margin", frozenset({"profit"}))

    def test_drilldown_target_of_margin_squeeze(self) -> None:
        rule = next(r for r in parse_policy(read_policy("analyst")).policy.rules if r.name == "margin_squeeze")
        target = next(a.target for a in rule.actions if isinstance(a, TargetedAction) and a.verb is Verb.DRILLDOWN)
        trace = trace_root_causes(MARGIN, target, frozenset({"gross_margin", "unit_cost", "freight_rate"}))
        assert trace.metric == "gross_margin" and trace.root_causes == ("freight_rate",)


# ================================================================ DTOs


class TestDtos:
    def test_escalation_path_checks_itself(self) -> None:
        path = EscalationPath("clerk", 5.0, "cfo", ("clerk", "cfo"), ("clerk",))
        assert path.depth == 1
        with pytest.raises(ValueError):
            EscalationPath("clerk", 5.0, "cfo", ("clerk", "vp"), ("clerk",))  # path must end at approver
        with pytest.raises(TypeError):
            EscalationPath("clerk", 5.0, "cfo", ["clerk", "cfo"], ())  # type: ignore[arg-type]
        with pytest.raises(dataclasses.FrozenInstanceError):
            path.approver = "x"  # type: ignore[misc]

    def test_root_cause_trace_checks_itself(self) -> None:
        trace = RootCauseTrace("a", (("a", "b"),))
        assert trace.root_causes == ("b",) and trace.depth == 1
        with pytest.raises(ValueError):
            RootCauseTrace("a", (("x", "b"),))  # paths start at the metric
        with pytest.raises(ValueError):
            RootCauseTrace("a", ())
