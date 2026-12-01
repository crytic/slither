"""Find operations executed inside loops, following internal calls, for the loop detectors."""

from collections.abc import Callable

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function
from slither.core.declarations.binding import CallKind, call_of
from slither.slithir.operations import Operation
from slither.utils.call_path import CallPath

# The binding and node of each matching operation, with the path from the entry point to it
LoopMatches = list[tuple[Function, Node, CallPath]]
# What a walk from one entry point looks for, where it puts the matches, and the nodes it has
# visited (a body is shared by its bindings)
_Search = tuple[
    Callable[[Function, Operation], bool], LoopMatches, set[tuple[Function, Node, bool]]
]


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
    contract: Contract,
    is_match: Callable[[Function, Operation], bool],
    payable_only: bool = False,
) -> LoopMatches:
    """The operations satisfying is_match that run inside a loop of an entry point of contract.

    Each node is walked at most twice per entry point, once outside any loop and once inside
    one, so a function reached twice inside loops through internal calls is reported once, with
    the first call path found.
    """
    matches: LoopMatches = []
    for function in contract.functions_entry_points:
        if function.is_implemented and (function.payable or not payable_only):
            search = (is_match, matches, set())
            _walk(function, function.entry_point, 0, CallPath(function), search)
    return matches


def _walk(
    binding: Function, node: Node | None, depth: int, path: CallPath, search: _Search
) -> None:
    """Walk node of binding"""
    is_match, matches, visited = search
    # A function called before a loop and inside it is walked again inside the loop
    if node is None or (binding, node, depth > 0) in visited:
        return
    visited.add((binding, node, depth > 0))
    depth, path = step_into_loops(node, depth, path)

    for ir in node.irs:
        if depth > 0 and is_match(binding, ir):
            matches.append((binding, ir.node, path))
        call = call_of(binding, ir)
        callee = call.inline_callee if call is not None and call.kind is CallKind.INTERNAL else None
        if callee is not None:
            _walk(callee, callee.entry_point, depth, path.call(node), search)

    for son in node.sons:
        _walk(binding, son, depth, path, search)
