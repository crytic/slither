"""
Control-flow view of a Slither function for the solvers.

The view hides the direction of the analysis: a backward analysis walks the
reversed graph, whose roots are the function's exit nodes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function


class Direction(Enum):
    FORWARD = "forward"
    BACKWARD = "backward"


@dataclass(frozen=True)
class FlowGraph:
    """Nodes reachable from the roots, with successors and predecessors in flow order."""

    roots: tuple[Node, ...]
    nodes: tuple[Node, ...]
    successors: dict[Node, tuple[Node, ...]]
    predecessors: dict[Node, tuple[Node, ...]]
    direction: Direction


def _reachable(roots: Sequence[Node], step: dict[Node, tuple[Node, ...]]) -> tuple[Node, ...]:
    seen: dict[Node, None] = {}
    stack = list(reversed(roots))
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen[node] = None
        stack.extend(reversed(step.get(node, ())))
    return tuple(seen)


def function_graph(function: Function, direction: Direction = Direction.FORWARD) -> FlowGraph:
    """Build the flow graph of `function`, restricted to nodes reachable from its entry."""
    entry = function.entry_point
    if entry is None:
        return FlowGraph((), (), {}, {}, direction)
    sons = {node: tuple(node.sons) for node in function.nodes}
    forward_nodes = _reachable([entry], sons)
    reachable = set(forward_nodes)
    succ = {n: tuple(s for s in sons.get(n, ()) if s in reachable) for n in forward_nodes}
    pred: dict[Node, list[Node]] = {n: [] for n in forward_nodes}
    for node in forward_nodes:
        for son in succ[node]:
            pred[son].append(node)
    preds = {n: tuple(p) for n, p in pred.items()}
    if direction is Direction.FORWARD:
        return FlowGraph((entry,), forward_nodes, succ, preds, direction)
    exits = tuple(n for n in forward_nodes if not succ[n])
    roots = exits if exits else (forward_nodes[-1],)
    backward_nodes = _reachable(roots, preds)
    return FlowGraph(roots, backward_nodes, preds, succ, direction)
