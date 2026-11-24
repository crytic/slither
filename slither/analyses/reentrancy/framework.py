"""The reentrancy analysis' interface to the shared data-flow engine.

The storage-effect domain is mutable (join grows the state in place and says whether
it grew), while slither.analyses.dataflow works on immutable lattice values. _Lifted
wraps a domain element as such a value, and _EngineAnalysis exposes a ForwardAnalysis
(node transfer, branch filtering through successors) as an engine Analysis, so the
fixpoint is computed by dataflow.engine.solve (weak topological ordering).
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Generic, TypeVar

from slither.analyses.dataflow.engine import Strategy
from slither.analyses.dataflow.engine import solve as solve_dataflow
from slither.analyses.dataflow.graph import Direction
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function

if TYPE_CHECKING:
    from typing_extensions import Self


class Domain(ABC):
    """A lattice element. join returns True when self grew."""

    @abstractmethod
    def join(self, other: "Self") -> bool: ...

    @abstractmethod
    def copy(self) -> "Self": ...


D = TypeVar("D", bound=Domain)


class ForwardAnalysis(ABC, Generic[D]):
    @abstractmethod
    def bottom(self) -> D:
        """The unreachable state, neutral for join."""

    @abstractmethod
    def transfer(self, node: Node, state: D) -> None:
        """Apply the node's operations to state, in place."""

    def successors(self, node: Node, post: D) -> list[tuple[Node, D]]:
        """Return the states to propagate to each son; override to prune branches."""
        return [(son, post) for son in node.sons]


class _Lifted(Generic[D]):
    """An immutable view of a domain element: operations copy before joining."""

    def __init__(self, state: D) -> None:
        self.state = state

    def join(self, other: "_Lifted[D]") -> "_Lifted[D]":
        joined = self.state.copy()
        joined.join(other.state)
        return _Lifted(joined)

    def leq(self, other: "_Lifted[D]") -> bool:
        # self is below other if joining self into other does not make it grow
        return not other.state.copy().join(self.state)

    def widen(self, other: "_Lifted[D]") -> "_Lifted[D]":
        # The domains have finite height for a given function
        return self.join(other)


class _EngineAnalysis(Generic[D]):
    def __init__(self, analysis: ForwardAnalysis[D], entry_state: D) -> None:
        self.analysis = analysis
        self.entry_state = entry_state

    @property
    def direction(self) -> Direction:
        return Direction.FORWARD

    def boundary(self, root: Node) -> _Lifted[D]:
        return _Lifted(self.entry_state.copy())

    def transfer_node(self, node: Node, state: _Lifted[D]) -> _Lifted[D] | None:
        post = state.state.copy()
        self.analysis.transfer(node, post)
        return _Lifted(post)

    def transfer_edge(self, source: Node, target: Node, state: _Lifted[D]) -> _Lifted[D] | None:
        propagated = [
            s for son, s in self.analysis.successors(source, state.state) if son is target
        ]
        if not propagated:
            return None
        joined = self.analysis.bottom()
        for s in propagated:
            joined.join(s)
        return _Lifted(joined)


def solve(analysis: ForwardAnalysis[D], function: Function, entry_state: D) -> dict[Node, D]:
    """Run the fixpoint over the CFG of function and return the post-state of every node
    reached from its entry point."""
    solution = solve_dataflow(_EngineAnalysis(analysis, entry_state), function, Strategy.WTO)
    return {node: state.state for node, state in solution.states_out.items() if state is not None}
