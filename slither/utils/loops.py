"""Find operations executed inside loops, following internal calls, for the loop detectors."""

from collections.abc import Callable

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract
from slither.slithir.operations import InternalCall, Operation
from slither.utils.call_path import CallPath

# The node of each matching operation, with the path from the entry point to it
LoopMatches = list[tuple[Node, CallPath]]


def loop_depth_change(node: Node) -> int:
    if node.type == NodeType.STARTLOOP:
        return 1
    if node.type == NodeType.ENDLOOP:
        return -1
    return 0


def loop_condition(start: Node) -> Node:
    """The condition of the loop starting at start (its STARTLOOP node), or start itself for
    a loop without one (for (;;)). Nested loops are skipped; the walk stops at the loop's end."""
    queue: list[tuple[Node, int]] = [(son, 0) for son in start.sons]
    seen = {start}
    while queue:
        node, depth = queue.pop(0)
        if node in seen:
            continue
        seen.add(node)
        if node.type is NodeType.IFLOOP and depth == 0:
            return node
        depth += loop_depth_change(node)
        if depth >= 0:
            queue += [(son, depth) for son in node.sons]
    return start


def step_into_loops(node: Node, depth: int, path: CallPath) -> tuple[int, CallPath]:
    """The loop depth after node, and the path with the outermost loop entered there (or
    without it, once it is left)"""
    new_depth = depth + loop_depth_change(node)
    if depth == 0 and new_depth > 0:
        return new_depth, path.loop(loop_condition(node))
    if depth > 0 and new_depth == 0 and path.steps and path.steps[-1].kind == "loop":
        return new_depth, path.without_last()
    return new_depth, path


def operations_in_loops(
    contract: Contract, is_match: Callable[[Operation], bool], payable_only: bool = False
) -> LoopMatches:
    """The operations satisfying is_match that run inside a loop of an entry point of contract.

    Each node is walked at most twice per entry point, once outside any loop and once inside
    one, so a function reached twice inside loops through internal calls is reported once, with
    the first call path found.
    """
    matches: LoopMatches = []
    for function in contract.functions_entry_points:
        if function.is_implemented and (function.payable or not payable_only):
            _walk(function.entry_point, 0, set(), CallPath(function), (is_match, matches))
    return matches


def _walk(
    node: Node | None,
    depth: int,
    visited: set[tuple[Node, bool]],
    path: CallPath,
    search: tuple[Callable[[Operation], bool], LoopMatches],
) -> None:
    # A function called before a loop and inside it is walked again inside the loop
    if node is None or (node, depth > 0) in visited:
        return
    visited.add((node, depth > 0))
    is_match, matches = search
    depth, path = step_into_loops(node, depth, path)

    for ir in node.irs:
        if depth > 0 and is_match(ir):
            matches.append((ir.node, path))
        if isinstance(ir, InternalCall) and ir.function:
            _walk(ir.function.entry_point, depth, visited, path.call(node), search)

    for son in node.sons:
        _walk(son, depth, visited, path, search)
