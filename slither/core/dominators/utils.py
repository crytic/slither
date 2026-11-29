"""
Dominator trees and dominance frontiers.

Immediate dominators follow Cooper, Harvey and Kennedy, "A Simple, Fast Dominance
Algorithm" (2001): nodes are numbered in reverse postorder and the idom array is refined
by walking two fingers up the current tree (intersect) until a fixpoint, which a reducible
CFG reaches in two passes. Dominance frontiers use the runner algorithm of the same paper.

Several roots are supported: they hang below a virtual root, so the nodes of distinct
roots only share the virtual root as a dominator (idom None).
"""

from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

N = TypeVar("N", bound=Hashable)

# idom index of a root (the virtual root above all roots), and of a node not yet reached
_VIRTUAL_ROOT = -1
_UNDEFINED = -2


@dataclass
class Dominance(Generic[N]):
    """Dominator tree and frontiers of the nodes reachable from the roots"""

    # Reverse postorder: a node comes after its immediate dominator
    order: list[N]
    # Immediate dominator of each node; None for the roots
    idom: dict[N, N | None]
    frontier: dict[N, set[N]]


def reverse_postorder(roots: Sequence[N], successors: Callable[[N], Iterable[N]]) -> list[N]:
    """Nodes reachable from the roots, in reverse postorder of a depth-first search"""
    postorder: list[N] = []
    visited: set[N] = set()
    for root in roots:
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(successors(root)))]
        while stack:
            node, sons = stack[-1]
            for son in sons:
                if son not in visited:
                    visited.add(son)
                    stack.append((son, iter(successors(son))))
                    break
            else:
                postorder.append(node)
                stack.pop()
    postorder.reverse()
    return postorder


def _intersect(left: int, right: int, idom: list[int]) -> int:
    """Nearest common dominator, walking up the tree from the later node in reverse postorder"""
    fingers = [left, right]
    while fingers[0] != fingers[1]:
        later = 0 if fingers[0] > fingers[1] else 1
        fingers[later] = idom[fingers[later]]
    return fingers[0]


def _immediate_dominators(preds: list[list[int]], is_root: list[bool]) -> list[int]:
    idom = [_VIRTUAL_ROOT if root else _UNDEFINED for root in is_root]
    changed = True
    while changed:
        changed = False
        for node, node_preds in enumerate(preds):
            if is_root[node]:
                continue
            new = _UNDEFINED
            for pred in node_preds:
                if idom[pred] == _UNDEFINED:
                    continue
                new = pred if new == _UNDEFINED else _intersect(pred, new, idom)
            if idom[node] != new:
                idom[node] = new
                changed = True
    return idom


def _frontiers(preds: list[list[int]], idom: list[int]) -> list[set[int]]:
    frontier: list[set[int]] = [set() for _ in preds]
    for node, node_preds in enumerate(preds):
        # A node with one predecessor is a join only if it is a root (below the virtual root)
        for pred in node_preds:
            runner = pred
            while runner != idom[node]:
                frontier[runner].add(node)
                runner = idom[runner]
    return frontier


def compute_dominance(roots: Sequence[N], successors: Callable[[N], Iterable[N]]) -> Dominance[N]:
    """Dominator tree and frontiers of the graph reachable from roots

    Repeated edges count once. A node is a join if it has two distinct predecessors, or is a
    root with a predecessor (the virtual root is the other one).
    """
    distinct: dict[N, list[N]] = {}

    def distinct_successors(node: N) -> list[N]:
        distinct[node] = list(dict.fromkeys(successors(node)))
        return distinct[node]

    order = reverse_postorder(roots, distinct_successors)
    number = {node: i for i, node in enumerate(order)}
    preds: list[list[int]] = [[] for _ in order]
    for i, node in enumerate(order):
        for son in distinct[node]:
            preds[number[son]].append(i)
    root_set = set(roots)
    idom = _immediate_dominators(preds, [node in root_set for node in order])
    frontier = _frontiers(preds, idom)
    return Dominance(
        order=order,
        idom={node: None if idom[i] < 0 else order[idom[i]] for i, node in enumerate(order)},
        frontier={node: {order[j] for j in frontier[i]} for i, node in enumerate(order)},
    )


def _entry(nodes: list["Node"]) -> "Node":
    """The entry point of the function of the nodes (the first node without one)"""
    function = nodes[0].function
    entry = function.entry_point
    return entry if entry is not None and entry in nodes else nodes[0]


def compute_dominators(nodes: list["Node"]) -> None:
    """Set the immediate dominator and dominator tree successors of nodes

    Only the nodes reachable from the entry point have an immediate dominator; the
    others are dominated by themselves only.
    """
    for node in nodes:
        node.immediate_dominator = None
        node.dominator_successors.clear()
    if not nodes:
        return
    members = set(nodes)
    dominance = compute_dominance(
        [_entry(nodes)], lambda node: [son for son in node.sons if son in members]
    )
    for node, idom in dominance.idom.items():
        node.immediate_dominator = idom
        if idom is not None:
            idom.dominator_successors.add(node)


def compute_dominance_frontier(nodes: list["Node"]) -> None:
    """Set the dominance frontier of nodes, from the immediate dominators

    Runner algorithm of Cooper, Harvey and Kennedy. A node is in the dominator tree if it
    has an immediate dominator or dominates a node; nodes out of the tree are ignored.
    """
    for node in nodes:
        node.dominance_frontier = set()
    in_tree = {
        node for node in nodes if node.immediate_dominator is not None or node.dominator_successors
    }
    for node in nodes:
        if node not in in_tree:
            continue
        for pred in dict.fromkeys(node.fathers):
            if pred not in in_tree:
                continue
            runner: Node | None = pred
            while runner is not None and runner is not node.immediate_dominator:
                runner.dominance_frontier.add(node)
                runner = runner.immediate_dominator
