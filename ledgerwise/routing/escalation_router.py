"""Recursive search over the two graphs behind ESCALATE and DRILLDOWN.

* ``resolve_escalation`` answers ESCALATE <role>: starting at a role in an
  ``AuthorityGraph`` (clerk -> finance_manager -> vp_finance -> cfo), it
  finds the nearest role that is available and whose approval limit covers
  the amount.
* ``trace_root_causes`` answers DRILLDOWN <metric>: starting at a metric in
  a ``MetricDependencyGraph`` (gross_margin -> unit_cost ->
  raw_cotton_price), it follows the drivers down to the leaf or deepest
  anomalous inputs that explain the movement.

Both searches are written recursively and carry an immutable
``visited: frozenset[str]`` so that cycles (A -> B -> A) and self-loops end
in a base case instead of a RecursionError. Each recursive function states
its base cases and a termination proof in its docstring.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType


def _require(condition: bool, owner: str, clause: str) -> None:
    if not condition:
        raise AssertionError(f"{owner} rep invariant violated: {clause}")


def _check_name(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str, got {type(value).__name__}")
    if not value:
        raise ValueError(f"{what} must not be empty")
    return value


def _check_names(values: object, what: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise TypeError(f"{what} must be a tuple, got {type(values).__name__}")
    for value in values:
        _check_name(value, f"each of {what}")
    if len(set(values)) != len(values):
        raise ValueError(f"{what} has duplicates: {values!r}")
    return values


def _check_amount(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{what} must be a number, got {type(value).__name__}")
    if math.isnan(value) or value < 0:
        raise ValueError(f"{what} must be >= 0 and not NaN, got {value!r}")
    return value


# ============================================================ authority graph


@dataclass(frozen=True, slots=True)
class AuthorityNode:
    """One role in the approval hierarchy.

    ``limit`` is the largest amount the role may approve on its own
    (``math.inf`` for unlimited); ``escalates_to`` lists the roles a case
    goes to next, in order of preference.

    Requires: role is a non-empty str; limit is a number >= 0 and not NaN;
        escalates_to is a tuple of distinct non-empty strs.
    Effects: creates an immutable node.
    Returns: a new AuthorityNode.
    Raises: TypeError if a field has the wrong type; ValueError if role is
        empty, limit is negative or NaN, or escalates_to has duplicates.
    """

    role: str
    limit: float
    is_available: bool = True
    escalates_to: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_name(self.role, "role")
        _check_amount(self.limit, "limit")
        if not isinstance(self.is_available, bool):
            raise TypeError("is_available must be a bool")
        _check_names(self.escalates_to, "escalates_to")

    def approves(self, amount: float) -> bool:
        """Says whether this role can sign off ``amount`` right now.

        Requires: amount is a number >= 0 and not NaN.
        Returns: True iff the role is available and amount <= limit (the
            boundary amount == limit is approved).
        Raises: nothing.
        """
        return self.is_available and amount <= self.limit


class AuthorityGraph:
    """An immutable directed graph of roles and their escalation edges.

    Abstraction Function (AF):
        AF(_nodes) = the approval hierarchy whose roles are the keys of
        ``_nodes``; role r has approval limit ``_nodes[r].limit``, is
        available iff ``_nodes[r].is_available``, and escalates to the roles
        ``_nodes[r].escalates_to`` in that order of preference.

    Representation Invariant (RI):
        1. ``_nodes`` is a MappingProxyType over a dict str -> AuthorityNode.
        2. For every key r, ``_nodes[r].role == r``.
        3. Every escalation target of every node is a key of ``_nodes``.
        Cycles and self-loops are allowed; the searches handle them.

    Safety from rep exposure: ``_nodes`` is a read-only proxy over a dict
    built inside the constructor and never handed out; nodes are frozen
    dataclasses; observers return tuples. ``with_availability`` builds a new
    graph instead of changing this one, so a graph is safe to share across
    threads without a lock.

    Requires: nodes is a tuple of AuthorityNode with distinct roles, and
        every escalation target is one of those roles.
    Effects: creates the graph.
    Returns: a new AuthorityGraph.
    Raises: TypeError if nodes is not a tuple of AuthorityNode; ValueError
        on a duplicate role or an escalation target that is not a role.
    """

    __slots__ = ("_nodes",)

    def __init__(self, nodes: tuple[AuthorityNode, ...]) -> None:
        if not isinstance(nodes, tuple):
            raise TypeError(f"nodes must be a tuple, got {type(nodes).__name__}")
        table: dict[str, AuthorityNode] = {}
        for node in nodes:
            if not isinstance(node, AuthorityNode):
                raise TypeError(f"expected AuthorityNode, got {type(node).__name__}")
            if node.role in table:
                raise ValueError(f"duplicate role {node.role!r}")
            table[node.role] = node
        for node in nodes:
            unknown = [t for t in node.escalates_to if t not in table]
            if unknown:
                raise ValueError(f"{node.role!r} escalates to unknown roles {unknown!r}")
        self._nodes: Mapping[str, AuthorityNode] = MappingProxyType(table)
        self._check_rep()

    def _check_rep(self) -> None:
        owner = "AuthorityGraph"
        _require(isinstance(self._nodes, MappingProxyType), owner, "1: _nodes is a MappingProxyType")
        for role, node in self._nodes.items():
            _require(isinstance(node, AuthorityNode), owner, f"1: {role!r} maps to an AuthorityNode")
            _require(node.role == role, owner, f"2: key {role!r} holds node {node.role!r}")
            for target in node.escalates_to:
                _require(target in self._nodes, owner, f"3: {role!r} -> {target!r} is dangling")

    def node(self, role: str) -> AuthorityNode:
        """Looks up one role.

        Requires: nothing.
        Returns: the AuthorityNode for role.
        Raises: KeyError if role is not in the graph; AssertionError if the
            rep invariant is broken.
        """
        self._check_rep()
        try:
            if role not in self._nodes:
                raise KeyError(role)
            return self._nodes[role]
        finally:
            self._check_rep()

    def roles(self) -> tuple[str, ...]:
        """Lists the roles in the order they were given.

        Requires: nothing.
        Returns: a tuple of every role.
        Raises: AssertionError if the rep invariant is broken.
        """
        self._check_rep()
        try:
            return tuple(self._nodes)
        finally:
            self._check_rep()

    def escalates_to(self, role: str) -> tuple[str, ...]:
        """Lists the roles a case at ``role`` escalates to.

        Requires: nothing.
        Returns: the escalation targets of role, in order of preference.
        Raises: KeyError if role is not in the graph; AssertionError if the
            rep invariant is broken.
        """
        return self.node(role).escalates_to

    def with_availability(self, role: str, available: bool) -> AuthorityGraph:
        """Marks one role present or away, as a new graph.

        Requires: available is a bool.
        Effects: none on this graph.
        Returns: a new AuthorityGraph equal to this one except that role's
            is_available is ``available``.
        Raises: KeyError if role is not in the graph; AssertionError if the
            rep invariant is broken.
        """
        self._check_rep()
        try:
            if role not in self._nodes:
                raise KeyError(role)
            return AuthorityGraph(
                tuple(
                    replace(node, is_available=available) if name == role else node
                    for name, node in self._nodes.items()
                )
            )
        finally:
            self._check_rep()

    def __contains__(self, role: object) -> bool:
        """Requires: nothing. Returns: True iff role is in the graph.
        Raises: AssertionError if the rep invariant is broken."""
        self._check_rep()
        try:
            return role in self._nodes
        finally:
            self._check_rep()

    def __len__(self) -> int:
        """Requires: nothing. Returns: the number of roles.
        Raises: AssertionError if the rep invariant is broken."""
        self._check_rep()
        try:
            return len(self._nodes)
        finally:
            self._check_rep()

    def __repr__(self) -> str:
        return f"AuthorityGraph({tuple(self._nodes.values())!r})"


@dataclass(frozen=True, slots=True)
class EscalationPath:
    """The outcome of a successful escalation.

    ``path`` is the chain of roles from ``start`` to ``approver``;
    ``skipped`` lists every role examined and passed over (unavailable or
    limit too low) before the approver was found, in the order examined.

    Requires: start, approver non-empty strs; amount >= 0 and not NaN; path
        a non-empty tuple of distinct roles from start to approver; skipped
        a tuple of distinct roles not containing approver.
    Effects: creates an immutable result.
    Returns: a new EscalationPath.
    Raises: TypeError if path or skipped is not a tuple; ValueError if any
        other part of the precondition fails.
    """

    start: str
    amount: float
    approver: str
    path: tuple[str, ...]
    skipped: tuple[str, ...]

    def __post_init__(self) -> None:
        _check_name(self.start, "start")
        _check_name(self.approver, "approver")
        _check_amount(self.amount, "amount")
        _check_names(self.path, "path")
        _check_names(self.skipped, "skipped")
        if not self.path or self.path[0] != self.start or self.path[-1] != self.approver:
            raise ValueError(f"path {self.path!r} must run from {self.start!r} to {self.approver!r}")
        if self.approver in self.skipped:
            raise ValueError("the approver cannot also be skipped")

    @property
    def depth(self) -> int:
        """Requires: nothing.
        Returns: the number of hops from start to approver (0 if the start
            role approved).
        Raises: nothing.
        """
        return len(self.path) - 1


class EscalationError(Exception):
    """No reachable role can approve the amount.

    Requires: start is a role; examined lists the roles searched in order.
    Effects: creates the exception; ``start``, ``amount`` and ``examined``
        are kept as attributes for the audit trail.
    Returns: a new EscalationError.
    Raises: nothing.
    """

    def __init__(self, start: str, amount: float, examined: tuple[str, ...]) -> None:
        super().__init__(
            f"no available role reachable from {start!r} can approve {amount}; "
            f"examined {', '.join(examined)}"
        )
        self.start = start
        self.amount = amount
        self.examined = examined


def resolve_escalation(graph: AuthorityGraph, start: str, amount: float) -> EscalationPath:
    """Finds the nearest role that can approve ``amount``, starting at ``start``.

    "Nearest" means fewest escalation hops from start; among roles at the
    same distance the first in escalation order wins. A role approves when
    it is available and amount <= its limit.

    Requires: nothing beyond the parameter types.
    Effects: none.
    Returns: an EscalationPath whose path is a shortest chain of escalation
        edges from start to the approver.
    Raises: KeyError if start is not a role in graph; TypeError if amount
        is not a number; ValueError if amount is negative or NaN;
        EscalationError if no role reachable from start approves.
    """
    _check_amount(amount, "amount")
    if start not in graph:
        raise KeyError(start)
    return _escalate_level(graph, ((start,),), amount, frozenset(), ())


def _escalate_level(
    graph: AuthorityGraph,
    frontier: tuple[tuple[str, ...], ...],
    amount: float,
    visited: frozenset[str],
    examined: tuple[str, ...],
) -> EscalationPath:
    """Searches one level of the hierarchy, then recurses on the next.

    Requires: frontier holds paths of equal length that each start at the
        same role and end at distinct roles not in visited; every role in
        visited has already been examined and rejected (in ``examined``).
    Returns: the first path in frontier order whose last role approves,
        or else the result of searching the next level.
    Raises: EscalationError if no role reachable from the frontier approves.

    Base cases:
        1. Some path in frontier ends at a role that approves: return it.
        2. frontier is empty: every reachable role was rejected, raise
           EscalationError.

    Recursive case: let L be the roles at the ends of frontier. Recurse with
    visited' = visited | L and a frontier of one-hop extensions to roles not
    in visited' (each role kept once, first in order).

    Termination proof: let V be the roles of graph and m = |V \\ visited|.
    m >= 0. In the recursive case frontier is non-empty and its ends are
    disjoint from visited, so |visited'| > |visited| and m strictly
    decreases. A strictly decreasing non-negative integer reaches a base
    case after at most |V| + 1 calls, cycles included, because a role in
    visited is never put on a frontier again.
    """
    if not frontier:  # base case 2
        start = examined[0] if examined else ""
        raise EscalationError(start, amount, examined)
    level = tuple(path[-1] for path in frontier)
    for index, path in enumerate(frontier):  # base case 1
        if graph.node(path[-1]).approves(amount):
            return EscalationPath(path[0], amount, path[-1], path, examined + level[:index])
    seen = visited | frozenset(level)
    next_frontier: list[tuple[str, ...]] = []
    queued: set[str] = set()
    for path in frontier:
        for target in graph.escalates_to(path[-1]):
            if target not in seen and target not in queued:
                queued.add(target)
                next_frontier.append(path + (target,))
    return _escalate_level(graph, tuple(next_frontier), amount, seen, examined + level)


# ============================================================ metric dependency graph


class MetricDependencyGraph:
    """An immutable graph from each metric to the metrics that drive it.

    Abstraction Function (AF):
        AF(_drivers) = the dependency graph whose metrics are the keys of
        ``_drivers``; metric m is computed from (driven by) the metrics
        ``_drivers[m]``, in that order. A metric with no drivers is a leaf:
        a raw input such as raw_cotton_price.

    Representation Invariant (RI):
        1. ``_drivers`` is a MappingProxyType over a dict str -> tuple[str].
        2. Every key is a non-empty str; every tuple has distinct entries.
        3. Every driver named in any tuple is itself a key.
        Cycles and self-loops are allowed; the trace handles them.

    Safety from rep exposure: the constructor copies the caller's mapping
    into a new dict and wraps it in a read-only proxy; driver lists are
    tuples of strs, which are immutable, so returning them is safe.

    Requires: drivers maps non-empty strs to tuples of distinct non-empty
        strs. Drivers that are not keys are added as leaves.
    Effects: creates the graph.
    Returns: a new MetricDependencyGraph.
    Raises: TypeError if a key is not a str or a value is not a tuple;
        ValueError if a name is empty or a driver tuple has duplicates.
    """

    __slots__ = ("_drivers",)

    def __init__(self, drivers: Mapping[str, tuple[str, ...]]) -> None:
        table: dict[str, tuple[str, ...]] = {}
        for metric, inputs in drivers.items():
            table[_check_name(metric, "metric")] = _check_names(inputs, f"drivers of {metric!r}")
        for inputs in list(table.values()):
            for name in inputs:
                table.setdefault(name, ())
        self._drivers: Mapping[str, tuple[str, ...]] = MappingProxyType(table)
        self._check_rep()

    def _check_rep(self) -> None:
        owner = "MetricDependencyGraph"
        _require(isinstance(self._drivers, MappingProxyType), owner, "1: _drivers is a MappingProxyType")
        for metric, inputs in self._drivers.items():
            _require(isinstance(metric, str) and metric != "", owner, "2: metric names are non-empty strs")
            _require(isinstance(inputs, tuple), owner, f"1: drivers of {metric!r} are a tuple")
            _require(len(set(inputs)) == len(inputs), owner, f"2: drivers of {metric!r} are distinct")
            for name in inputs:
                _require(name in self._drivers, owner, f"3: driver {name!r} of {metric!r} is a metric")

    def drivers(self, metric: str) -> tuple[str, ...]:
        """Lists the direct drivers of one metric.

        Requires: nothing.
        Returns: the drivers of metric in declared order; () for a leaf.
        Raises: KeyError if metric is not in the graph; AssertionError if
            the rep invariant is broken.
        """
        self._check_rep()
        try:
            if metric not in self._drivers:
                raise KeyError(metric)
            return self._drivers[metric]
        finally:
            self._check_rep()

    def metrics(self) -> tuple[str, ...]:
        """Requires: nothing.
        Returns: every metric, declared ones first, then added leaves.
        Raises: AssertionError if the rep invariant is broken.
        """
        self._check_rep()
        try:
            return tuple(self._drivers)
        finally:
            self._check_rep()

    def is_leaf(self, metric: str) -> bool:
        """Requires: nothing.
        Returns: True iff metric has no drivers.
        Raises: KeyError if metric is not in the graph; AssertionError if
            the rep invariant is broken.
        """
        return self.drivers(metric) == ()

    def __contains__(self, metric: object) -> bool:
        """Requires: nothing. Returns: True iff metric is in the graph.
        Raises: AssertionError if the rep invariant is broken."""
        self._check_rep()
        try:
            return metric in self._drivers
        finally:
            self._check_rep()

    def __len__(self) -> int:
        """Requires: nothing. Returns: the number of metrics.
        Raises: AssertionError if the rep invariant is broken."""
        self._check_rep()
        try:
            return len(self._drivers)
        finally:
            self._check_rep()

    def __repr__(self) -> str:
        return f"MetricDependencyGraph({dict(self._drivers)!r})"


DependencyGraph = MetricDependencyGraph


@dataclass(frozen=True, slots=True)
class RootCauseTrace:
    """The outcome of a drilldown: every path from a metric to a root cause.

    Requires: metric is a non-empty str; paths is a non-empty tuple of
        non-empty tuples of strs, each starting at metric.
    Effects: creates an immutable result.
    Returns: a new RootCauseTrace.
    Raises: TypeError if paths or a path is not a tuple; ValueError if
        paths is empty or a path does not start at metric.
    """

    metric: str
    paths: tuple[tuple[str, ...], ...]

    def __post_init__(self) -> None:
        _check_name(self.metric, "metric")
        if not isinstance(self.paths, tuple):
            raise TypeError("paths must be a tuple")
        if not self.paths:
            raise ValueError("a trace has at least one path")
        for path in self.paths:
            _check_names(path, "path")
            if not path or path[0] != self.metric:
                raise ValueError(f"path {path!r} must start at {self.metric!r}")

    @property
    def root_causes(self) -> tuple[str, ...]:
        """Requires: nothing.
        Returns: the last metric of each path, each listed once, in path
            order.
        Raises: nothing.
        """
        return tuple(dict.fromkeys(path[-1] for path in self.paths))

    @property
    def depth(self) -> int:
        """Requires: nothing.
        Returns: the number of hops on the longest path (0 if the metric is
            its own root cause).
        Raises: nothing.
        """
        return max(len(path) for path in self.paths) - 1


def trace_root_causes(
    graph: MetricDependencyGraph,
    metric: str,
    anomalous: Iterable[str] | None = None,
) -> RootCauseTrace:
    """Drills down from ``metric`` to the drivers that explain it.

    With ``anomalous`` None every driver is followed and the root causes are
    the leaves reachable from metric. With a set of anomalous metrics only
    anomalous drivers are followed, so the root causes are the deepest
    anomalous metrics; a driver that looks normal stops the trace there.

    Requires: nothing beyond the parameter types.
    Effects: none.
    Returns: a RootCauseTrace holding every simple path explored from
        metric, in depth-first driver order.
    Raises: KeyError if metric is not in graph; ValueError if anomalous
        names a metric that is not in graph.
    """
    if metric not in graph:
        raise KeyError(metric)
    if anomalous is None:
        suspect: Callable[[str], bool] = lambda _name: True
    else:
        flagged = frozenset(anomalous)
        unknown = sorted(name for name in flagged if name not in graph)
        if unknown:
            raise ValueError(f"anomalous metrics not in the graph: {unknown}")
        suspect = flagged.__contains__
    return RootCauseTrace(metric, _trace_paths(graph, metric, suspect, frozenset()))


def _trace_paths(
    graph: MetricDependencyGraph,
    metric: str,
    suspect: Callable[[str], bool],
    visited: frozenset[str],
) -> tuple[tuple[str, ...], ...]:
    """Lists the paths from ``metric`` down to its root causes.

    Requires: metric is in graph and not in visited; visited holds the
        metrics on the path from the trace's start to metric (exclusive).
    Returns: a non-empty tuple of paths, each starting at metric, following
        only unvisited suspect drivers, and ending at a metric with none.
    Raises: nothing.

    Base case: metric has no driver that is suspect and outside
    visited | {metric} (a leaf, a normal-looking subtree, or a cycle back
    onto the path): return ((metric,),).

    Recursive case: for each such driver d in order, recurse on d with
    visited' = visited | {metric}, and prefix metric to every path returned.

    Termination proof: let V be the metrics of graph and m = |V \\ visited|.
    m >= 0. Because metric is not in visited, visited' = visited | {metric}
    is strictly larger, and each recursive call is on a driver not in
    visited', which keeps the precondition. So m strictly decreases on every
    call and the recursion depth is at most |V|; a cycle A -> B -> A stops
    at B because A is already in visited'.
    """
    seen = visited | {metric}
    next_drivers = [d for d in graph.drivers(metric) if d not in seen and suspect(d)]
    if not next_drivers:  # base case
        return ((metric,),)
    return tuple((metric,) + path for d in next_drivers for path in _trace_paths(graph, d, suspect, seen))
