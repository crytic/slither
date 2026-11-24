"""A minimal forward data-flow solver over a function's CFG.

The interface mirrors the data-flow engine of the dev-data-flow-rounding
branch (a Domain with bottom/join/copy, an analysis with a node transfer
function and branch filtering, a worklist fixpoint) so the reentrancy
analysis can move onto a shared engine without changing its domain.
"""

from abc import ABC, abstractmethod
from collections import deque
from typing import TYPE_CHECKING, Generic, TypeVar

from slither.core.cfg.node import Node

if TYPE_CHECKING:
    from typing_extensions import Self

_MAX_VISITS_PER_NODE = 200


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


def solve(analysis: ForwardAnalysis[D], entry: Node, entry_state: D) -> dict[Node, D]:
    """Run the worklist fixpoint and return the post-state of every visited node.

    The lattices used here have finite height for a given function, so the
    fixpoint terminates; the visit bound only protects against bugs in a domain.
    """
    pre: dict[Node, D] = {entry: entry_state.copy()}
    post: dict[Node, D] = {}
    visits: dict[Node, int] = {}
    worklist: deque[Node] = deque([entry])
    while worklist:
        node = worklist.popleft()
        visits[node] = visits.get(node, 0) + 1
        if visits[node] > _MAX_VISITS_PER_NODE:
            raise RuntimeError(
                f"Reentrancy analysis did not converge on node {node} of {node.function}"
            )
        state = pre[node].copy()
        analysis.transfer(node, state)
        post[node] = state
        for son, propagated in analysis.successors(node, state):
            if son not in pre:
                pre[son] = analysis.bottom()
            if pre[son].join(propagated) and son not in worklist:
                worklist.append(son)
    return post
