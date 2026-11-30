"""
Data flow retained as a queryable graph.

Nodes are SlithIR SSA variables and access paths; an edge records that data flowed
from its source to its target through one operation: within a function (`local`),
into or out of a location (`store`, `load`), from an argument into a callee's
parameter (`call`) or from a callee's returned value into the caller (`return`).

`definitions` answers "which operations created this variable" and `explain`
returns a shortest chain of edges showing how a source reaches a sink. Paths through
calls are matched: a flow that enters a callee from one call site must return to
the same call site.
"""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.analyses.access_path import AccessPath
from slither.analyses.dataflow.dependency import DependencyDriver
from slither.analyses.dataflow.dependency_transfer import FlowEdge
from slither.core.variables.variable import Variable
from slither.slithir.utils.ssa_form import SSAStep
from slither.slithir.variables import (
    LocalIRVariable,
    ReferenceVariableSSA,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

GraphNode = Variable | AccessPath
State = tuple[GraphNode, tuple[SSAStep, ...]]
MAX_CALL_DEPTH = 8


@dataclass
class DataFlowGraph:
    edges: list[FlowEdge] = field(default_factory=list)
    _incoming: dict[GraphNode, list[FlowEdge]] = field(default_factory=dict)
    _definitions: dict[Variable, list[SSAStep]] = field(default_factory=dict)

    @staticmethod
    def from_driver(driver: DependencyDriver) -> "DataFlowGraph":
        graph = DataFlowGraph()
        for replay in driver.results.values():
            for edge in replay.edges:
                graph.add(edge)
            for var, operations in replay.definitions.items():
                graph._definitions.setdefault(var, []).extend(operations)
        return graph

    def add(self, edge: FlowEdge) -> None:
        self.edges.append(edge)
        self._incoming.setdefault(edge.target, []).append(edge)

    def incoming(self, node: GraphNode) -> list[FlowEdge]:
        return list(self._incoming.get(node, []))

    def definitions(self, variable: Variable) -> list[SSAStep]:
        """Operations (or block parameters) defining `variable` (every SSA version for a
        non-SSA variable)."""
        direct = self._definitions.get(variable)
        if direct is not None:
            return list(direct)
        return [
            operation
            for var, operations in self._definitions.items()
            if non_ssa(var) is variable
            for operation in operations
        ]

    def explain(self, sink: GraphNode, source: GraphNode) -> list[FlowEdge] | None:
        """Shortest chain of edges from `source` to `sink` with matched calls and returns.

        Either end may be a non-SSA variable; any of its SSA versions then matches.
        """
        parents: dict[State, tuple[FlowEdge, State] | None] = {}
        queue: deque[State] = deque()
        for start in self._ends(sink):
            parents[(start, ())] = None
            queue.append((start, ()))
        while queue:
            state = queue.popleft()
            if matches(state[0], source) and parents[state] is not None:
                return _chain(parents, state)
            for edge, next_stack in self._predecessors(state):
                next_state = (edge.source, next_stack)
                if next_state not in parents:
                    parents[next_state] = (edge, state)
                    queue.append(next_state)
        return None

    def _ends(self, node: GraphNode) -> list[GraphNode]:
        if node in self._incoming:
            return [node]
        return [target for target in self._incoming if matches(target, node)]

    def _predecessors(self, state: State) -> Iterable[tuple[FlowEdge, tuple[SSAStep, ...]]]:
        node, stack = state
        for edge in self._incoming.get(node, []):
            if edge.kind == "return":
                if len(stack) < MAX_CALL_DEPTH:
                    yield edge, (*stack, edge.ir)
            elif edge.kind == "call":
                if not stack:
                    yield edge, stack
                elif stack[-1] is edge.ir:
                    yield edge, stack[:-1]
            else:
                yield edge, stack


def non_ssa(var: Variable) -> Variable:
    if isinstance(
        var,
        (
            LocalIRVariable,
            StateIRVariable,
            TemporaryVariableSSA,
            ReferenceVariableSSA,
            TupleVariableSSA,
        ),
    ):
        base = var.non_ssa_version
        return base if isinstance(base, Variable) else var
    return var


def matches(node: GraphNode, target: GraphNode) -> bool:
    if node == target:
        return True
    return isinstance(node, Variable) and non_ssa(node) is target


def _chain(parents: dict[State, tuple[FlowEdge, State] | None], state: State) -> list[FlowEdge]:
    chain: list[FlowEdge] = []
    link = parents[state]
    while link is not None:
        edge, previous = link
        chain.append(edge)
        link = parents[previous]
    return chain


def _data_flow_graph(compilation_unit: "SlitherCompilationUnit") -> DataFlowGraph:
    from slither.analyses.data_dependency.context_sensitive import all_functions, driver_of

    driver = driver_of(compilation_unit)
    if driver is None:
        raise ValueError(
            "The data flow graph needs the context-sensitive data dependency: "
            "run Slither without --context-insensitive-data-dependency"
        )
    # The dependency tables do not need the flow edges: analyze again, recording them
    flow = DependencyDriver(driver.strategy, driver.k, record_flow=True)
    for function in all_functions(compilation_unit):
        flow.analyze(function)
    return DataFlowGraph.from_driver(flow)


# The data flow graph of a compilation unit (needs the default data dependency)
DATA_FLOW_GRAPH: Analysis[DataFlowGraph] = Analysis("data-flow-graph", _data_flow_graph)


def data_flow_graph(compilation_unit: "SlitherCompilationUnit") -> DataFlowGraph:
    """The data flow graph of the compilation unit (needs the default data dependency)."""
    return compilation_unit.analyses.get(DATA_FLOW_GRAPH)
