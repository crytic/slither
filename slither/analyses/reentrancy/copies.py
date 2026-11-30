"""Copies of a function that the effect analysis cannot tell apart.

Slither gives every contract its own copy of the functions it inherits, so that internal
calls and modifiers resolve to the contract's overrides. Two copies of one declaration
whose calls resolve to equivalent functions, and whose nodes access the same state
variables, have the same effect summary up to which copy's nodes and operations it names:
one copy can be summarized for all of them.

Equivalence is the coarsest partition of the functions that separates declarations and
node accesses and is stable under call targets, computed by refinement as in DFA
minimization: a class splits while its members call functions of different classes.
"""

from collections.abc import Hashable, Iterable

from slither.analyses.storage_pointer import (
    node_state_variables_written_through_parameters,
)
from slither.analyses.storage_pointer.solver import strongly_connected_components
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations import HighLevelCall


def representatives(compilation_unit: SlitherCompilationUnit) -> dict[Function, Function]:
    """Map each function of the unit to the copy summarized for its equivalence class.

    The copy in the contract declaring the function is preferred, as it is the one the
    declaration's own contract uses.
    """
    functions = _unit_functions(compilation_unit)
    edges = {f: targets(f) for f in functions}
    classes = _number({f: _local_key(f) for f in functions})
    while True:
        refined = _number({f: (classes[f], tuple(classes[t] for t in edges[f])) for f in functions})
        if len(set(refined.values())) == len(set(classes.values())):
            break
        classes = refined
    chosen: dict[int, Function] = {}
    for function in functions:
        current = chosen.get(classes[function])
        if current is None or (_in_declarer(function) and not _in_declarer(current)):
            chosen[classes[function]] = function
    return {f: chosen[classes[f]] for f in functions}


def call_graph_components(
    compilation_unit: SlitherCompilationUnit,
) -> dict[Function, frozenset[Function]]:
    """The recursive cycle of each function in the graph of what the effect analysis looks
    into (calls and modifiers): its strongly connected component if the function can call
    itself, else the empty set (shared)."""
    functions = _unit_functions(compilation_unit)
    callees = {f: targets(f) for f in functions}
    result: dict[Function, frozenset[Function]] = {}
    for component in strongly_connected_components(functions, callees):
        recursive = len(component) > 1 or component[0] in callees[component[0]]
        members = frozenset(component) if recursive else _NOT_RECURSIVE
        for function in component:
            result[function] = members
    return result


_NOT_RECURSIVE: frozenset[Function] = frozenset()


def _unit_functions(compilation_unit: SlitherCompilationUnit) -> list[Function]:
    return _closure(
        [
            *compilation_unit.functions,
            *compilation_unit.modifiers,
            *compilation_unit.functions_top_level,
        ]
    )


def _closure(roots: Iterable[Function]) -> list[Function]:
    seen: dict[Function, None] = {}
    pending = list(roots)
    while pending:
        function = pending.pop()
        if function in seen:
            continue
        seen[function] = None
        pending.extend(targets(function))
    return list(seen)


def targets(function: Function) -> list[Function]:
    """Functions the analysis of function looks into, in order: modifiers, then calls."""
    result: list[Function] = [m.modifier for m in function.modifiers_statements]
    for node in function.nodes:
        for ir in node.irs:
            if isinstance(ir, HighLevelCall):
                target = ir.called_function
            else:
                target = getattr(ir, "function", None)
            if isinstance(target, Function):
                result.append(target)
    return result


def _local_key(function: Function) -> Hashable:
    """What the analysis reads from the function itself, besides its call targets."""
    declarer = function.contract_declarer if isinstance(function, FunctionContract) else None
    start = function.source_mapping.start if function.source_mapping else None
    nodes = tuple(
        (
            node.node_id,
            node.type,
            tuple(type(ir).__name__ for ir in node.irs),
            frozenset(id(v) for v in node.state_variables_read),
            frozenset(id(v) for v in node.state_variables_written),
            frozenset(id(v) for v in node_state_variables_written_through_parameters(node)),
        )
        for node in function.nodes
    )
    return (type(function).__name__, id(declarer), function.canonical_name, start, nodes)


def _number(keys: dict[Function, Hashable]) -> dict[Function, int]:
    numbers: dict[Hashable, int] = {}
    return {f: numbers.setdefault(key, len(numbers)) for f, key in keys.items()}


def _in_declarer(function: Function) -> bool:
    return (
        isinstance(function, FunctionContract) and function.contract is function.contract_declarer
    )
