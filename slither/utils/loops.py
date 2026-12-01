"""Find operations executed inside loops, following internal calls, for the loop detectors."""

from collections.abc import Callable

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract
from slither.slithir.operations import InternalCall, Operation

# The node of each matching operation, with the functions whose internal calls lead to it
LoopMatches = list[tuple[Node, list[str]]]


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

    Each node is walked at most twice per entry point, once outside any loop and once inside
    one, so a function reached twice inside loops through internal calls is reported once, with
    the first call stack found.
    """
    matches: LoopMatches = []
    for function in contract.functions_entry_points:
        if function.is_implemented and (function.payable or not payable_only):
            _walk(function.entry_point, 0, set(), [], (is_match, matches))
    return matches


def _walk(
    node: Node | None,
    depth: int,
    visited: set[tuple[Node, bool]],
    calls_stack: list[str],
    search: tuple[Callable[[Operation], bool], LoopMatches],
) -> None:
    # A function called before a loop and inside it is walked again inside the loop
    if node is None or (node, depth > 0) in visited:
        return
    visited.add((node, depth > 0))
    is_match, matches = search
    depth += loop_depth_change(node)

    for ir in node.irs:
        if depth > 0 and is_match(ir):
            matches.append((ir.node, calls_stack.copy()))
        if isinstance(ir, InternalCall) and ir.function:
            calls_stack.append(node.function.canonical_name)
            _walk(ir.function.entry_point, depth, visited, calls_stack, search)
            calls_stack.pop()

    for son in node.sons:
        _walk(son, depth, visited, calls_stack, search)


def calls_stack_info(calls_stack: list[str]) -> list[str]:
    """The lines of a finding listing the calls that lead to the loop"""
    if not calls_stack:
        return []
    info = ["\tCalls stack containing the loop:\n"]
    for call in calls_stack:
        info.extend(["\t\t", call, "\n"])
    return info
