"""The recursive cycles of the graph of what the effect analysis looks into."""

from slither.analyses.binding_classes import targets, unit_functions
from slither.analyses.storage_pointer.solver import strongly_connected_components
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.function import Function


def call_graph_components(
    compilation_unit: SlitherCompilationUnit,
) -> dict[Function, frozenset[Function]]:
    """The recursive cycle of each function in the graph of what the effect analysis looks
    into (calls and modifiers): its strongly connected component if the function can call
    itself, else the empty set (shared)."""
    functions = unit_functions(compilation_unit)
    callees = {f: targets(f) for f in functions}
    result: dict[Function, frozenset[Function]] = {}
    for component in strongly_connected_components(functions, callees):
        recursive = len(component) > 1 or component[0] in callees[component[0]]
        members = frozenset(component) if recursive else _NOT_RECURSIVE
        for function in component:
            result[function] = members
    return result


_NOT_RECURSIVE: frozenset[Function] = frozenset()
