"""Find operations executed inside loops, following internal calls, for the loop detectors."""

from collections.abc import Callable

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function
from slither.core.declarations.binding import CallKind, call_of
from slither.slithir.operations import Operation

# The binding and node of each matching operation, with the functions whose internal calls
# lead to it
LoopMatches = list[tuple[Function, Node, list[str]]]


def loop_depth_change(node: Node) -> int:
    if node.type == NodeType.STARTLOOP:
        return 1
    if node.type == NodeType.ENDLOOP:
        return -1
    return 0


def operations_in_loops(
    contract: Contract, is_match: Callable[[Operation], bool], payable_only: bool = False
) -> LoopMatches:
    """The operations satisfying is_match that run inside a loop of an entry point of contract.

    Each node is walked once per entry point, so a function reached twice through internal
    calls is reported once, with the first call stack found.
    """
    matches: LoopMatches = []
    for function in contract.functions_entry_points:
        if function.is_implemented and (function.payable or not payable_only):
            _walk(function, function.entry_point, 0, ([], []), (is_match, matches))
    return matches


def _walk(
    binding: Function,
    node: Node | None,
    depth: int,
    path: tuple[list[Node], list[str]],
    search: tuple[Callable[[Operation], bool], LoopMatches],
) -> None:
    """Walk node of binding; path is the nodes visited and the call stack."""
    visited, calls_stack = path
    if node is None or node in visited:
        return
    visited.append(node)
    is_match, matches = search
    depth += loop_depth_change(node)

    for ir in node.irs:
        if depth > 0 and is_match(ir):
            matches.append((binding, ir.node, calls_stack.copy()))
        call = call_of(binding, ir)
        callee = call.target if call is not None and call.kind is CallKind.INTERNAL else None
        if isinstance(callee, Function):
            calls_stack.append(binding.canonical_name)
            _walk(callee, callee.entry_point, depth, path, search)
            calls_stack.pop()

    for son in node.sons:
        _walk(binding, son, depth, path, search)


def calls_stack_info(calls_stack: list[str]) -> list[str]:
    """The lines of a finding listing the calls that lead to the loop"""
    if not calls_stack:
        return []
    info = ["\tCalls stack containing the loop:\n"]
    for call in calls_stack:
        info.extend(["\t\t", call, "\n"])
    return info
