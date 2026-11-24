"""
Intraprocedural solvers.

`solve` computes the least fixpoint of an `Analysis` over a function's flow graph,
either with Bourdoncle's recursive iteration strategy over a weak topological
ordering (`Strategy.WTO`, the default) or with a FIFO worklist (`Strategy.WORKLIST`).
Both widen at loop heads after `widening_delay` joins and return the same fixpoint
for finite-height domains; `SolverStats` records the work each one did.
"""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, Protocol, TypeVar

from slither.analyses.dataflow.graph import Direction, FlowGraph, function_graph
from slither.analyses.dataflow.lattice import Lattice, join_optional, leq_optional
from slither.analyses.dataflow.wto import Component, WtoElement, build_wto, heads
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function

D = TypeVar("D", bound=Lattice)


class Strategy(Enum):
    WTO = "wto"
    WORKLIST = "worklist"


class Analysis(Protocol[D]):
    """Transfer functions of a dataflow problem. `None` is the unreachable state."""

    @property
    def direction(self) -> Direction: ...

    def boundary(self, root: Node) -> D:
        """State flowing into a root (entry for forward, exit for backward)."""
        ...

    def transfer_node(self, node: Node, state: D) -> D | None:
        """Effect of the node's operations on the state."""
        ...

    def transfer_edge(self, source: Node, target: Node, state: D) -> D | None:
        """Effect of following the edge (branch refinement); return `state` if it has none."""
        ...


@dataclass
class SolverStats:
    transfers: int = 0
    edge_transfers: int = 0
    widenings: int = 0


@dataclass
class Solution(Generic[D]):
    graph: FlowGraph
    states_in: dict[Node, D | None] = field(default_factory=dict)
    states_out: dict[Node, D | None] = field(default_factory=dict)
    stats: SolverStats = field(default_factory=SolverStats)

    def state_in(self, node: Node) -> D | None:
        """State before the node in flow order (after it, for a backward analysis)."""
        return self.states_in.get(node)

    def state_out(self, node: Node) -> D | None:
        return self.states_out.get(node)


class _Solver(Generic[D]):
    def __init__(self, analysis: Analysis[D], graph: FlowGraph, widening_delay: int) -> None:
        self.analysis = analysis
        self.graph = graph
        self.widening_delay = widening_delay
        self.solution: Solution[D] = Solution(graph)
        self.roots = set(graph.roots)

    def incoming(self, node: Node) -> D | None:
        acc: D | None = self.analysis.boundary(node) if node in self.roots else None
        stats = self.solution.stats
        for pred in self.graph.predecessors.get(node, ()):
            out = self.solution.states_out.get(pred)
            if out is None:
                continue
            stats.edge_transfers += 1
            acc = join_optional(acc, self.analysis.transfer_edge(pred, node, out))
        return acc

    def apply(self, node: Node, state: D | None) -> None:
        self.solution.states_in[node] = state
        self.solution.stats.transfers += 1
        out = None if state is None else self.analysis.transfer_node(node, state)
        self.solution.states_out[node] = out

    def accumulate(self, node: Node, new: D | None, iteration: int) -> D | None:
        old = self.solution.states_in.get(node)
        if old is None or new is None:
            return join_optional(old, new)
        if iteration >= self.widening_delay:
            self.solution.stats.widenings += 1
            return old.widen(new)
        return old.join(new)


class _WtoSolver(_Solver[D]):
    def run(self) -> Solution[D]:
        order = build_wto(self.graph.roots, lambda n: self.graph.successors.get(n, ()))
        self.stabilize(order)
        return self.solution

    def stabilize(self, elements: Iterable[WtoElement]) -> None:
        for element in elements:
            if isinstance(element, Component):
                self.stabilize_component(element)
            else:
                self.apply(element, self.incoming(element))

    def stabilize_component(self, component: Component) -> None:
        head = component.head
        iteration = 0
        while True:
            new = self.incoming(head)
            if iteration > 0 and leq_optional(new, self.solution.states_in.get(head)):
                return
            self.apply(head, self.accumulate(head, new, iteration))
            self.stabilize(component.body)
            iteration += 1


class _WorklistSolver(_Solver[D]):
    def run(self) -> Solution[D]:
        widen_at = heads(build_wto(self.graph.roots, lambda n: self.graph.successors.get(n, ())))
        visits: dict[Node, int] = {}
        queue = deque(self.graph.roots)
        queued = set(queue)
        while queue:
            node = queue.popleft()
            queued.discard(node)
            new = self.incoming(node)
            count = visits.get(node, 0)
            if count > 0 and leq_optional(new, self.solution.states_in.get(node)):
                continue
            iteration = count if node in widen_at else 0
            self.apply(node, self.accumulate(node, new, iteration))
            visits[node] = count + 1
            for succ in self.graph.successors.get(node, ()):
                if succ not in queued:
                    queued.add(succ)
                    queue.append(succ)
        return self.solution


def solve(
    analysis: Analysis[D],
    function: Function,
    strategy: Strategy = Strategy.WTO,
    widening_delay: int = 3,
) -> Solution[D]:
    """Compute the fixpoint of `analysis` over `function`."""
    graph = function_graph(function, analysis.direction)
    if strategy is Strategy.WTO:
        return _WtoSolver(analysis, graph, widening_delay).run()
    return _WorklistSolver(analysis, graph, widening_delay).run()
