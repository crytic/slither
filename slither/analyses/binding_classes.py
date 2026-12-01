"""Classes of the bindings that behave alike (BINDING_CLASSES).

A binding is a function body (its declaration) running in a contract. Slither represents the
bindings of an inherited function by copies, one per inheriting contract; the IR of every copy
is its declaration's except for what its dispatch sites reach in that contract
(slither.core.declarations.dispatch, checked by slither.slithir.utils.dispatch_check).

So a binding is determined by its declaration and by what every dispatch site it can reach
resolves to: its own sites, and those of the bindings its calls and modifiers reach, which run
in the same contract. Two bindings with the same resolutions run the same code on the same
targets.

What the code accesses through storage pointers still depends on the contract
(pointer_facts): a storage parameter refers to what the contract's callers pass, and an
assembly pointer to an unknown slot may alias any state variable of the contract (the SSA
gives it an alias result for each). Until the summaries take those facts as an input, they
are part of the key too. Bindings with the same key
(BindingKey) behave alike: an analysis summarizes their class once.

The key does not name the copies: it stays the same when a binding is a pair (contract,
declaration) instead of a copy. Recursion is handled by computing the keys of a recursive
cycle of the call graph together: its members reach the same sites and nodes.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from slither.analyses.manager import Analysis
from slither.analyses.storage_pointer import node_state_variables_written_through_parameters
from slither.analyses.storage_pointer.solver import strongly_connected_components
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.dispatch import DispatchSite, declaration_of
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import HighLevelCall, InternalCall, Operation

# A dispatch site, and the declaration it reaches in the binding's contract
Resolution = tuple[DispatchSite, Function]
# A node of a declaration, and the state variables it reads, writes, and writes only through
# the storage parameters, through storage pointers resolved in the binding's contract (not
# those its IR names, the same in every contract)
PointerFact = tuple[
    Function, int, frozenset[StateVariable], frozenset[StateVariable], frozenset[StateVariable]
]


@dataclass(frozen=True)
class BindingKey:
    """What a binding runs: its declaration, what each dispatch site it may reach resolves
    to, and what each node it may reach accesses through storage pointers."""

    declaration: Function
    resolutions: frozenset[Resolution]
    pointer_facts: frozenset[PointerFact]


class BindingClasses:
    """The key of each function of a compilation unit, and the functions of each key."""

    def __init__(self, keys: dict[Function, BindingKey]) -> None:
        self._keys = keys
        self._members: dict[BindingKey, list[Function]] = {}
        for function, key in keys.items():
            self._members.setdefault(key, []).append(function)

    def key(self, function: Function) -> BindingKey:
        """The key of function (of its own, for a function outside the unit's call graph)."""
        key = self._keys.get(function)
        if key is None:
            return BindingKey(
                _declaration(function),
                frozenset(_resolutions(function)),
                frozenset(_pointer_facts(function)),
            )
        return key

    def members(self, key: BindingKey) -> list[Function]:
        """The functions with key, in the order of the unit's functions."""
        return self._members.get(key, [])

    def body(self, function: Function) -> Function:
        """The function whose body an analysis summarizes for function's class: the first
        member of the class (a copy), or function itself if it is not in the unit."""
        members = self.members(self.key(function))
        return members[0] if members else function


def binding_classes(compilation_unit: SlitherCompilationUnit) -> BindingClasses:
    functions = unit_functions(compilation_unit)
    callees = {f: targets(f) for f in functions}
    resolutions: dict[Function, frozenset[Resolution]] = {}
    facts: dict[Function, frozenset[PointerFact]] = {}
    # Tarjan's components come callees first: a component's callees outside it are done
    for component in strongly_connected_components(functions, callees):
        members = set(component)
        reached: set[Resolution] = set()
        accessed: set[PointerFact] = set()
        for function in component:
            reached.update(_resolutions(function))
            accessed.update(_pointer_facts(function))
            for callee in callees[function]:
                if callee not in members:
                    reached.update(resolutions[callee])
                    accessed.update(facts[callee])
        frozen_reached, frozen_accessed = frozenset(reached), frozenset(accessed)
        for function in component:
            resolutions[function] = frozen_reached
            facts[function] = frozen_accessed
    keys = {f: BindingKey(_declaration(f), resolutions[f], facts[f]) for f in functions}
    return BindingClasses(keys)


def _declaration(function: Function) -> Function:
    return declaration_of(function) if isinstance(function, FunctionContract) else function


def _resolutions(function: Function) -> Iterable[Resolution]:
    """The dispatch sites of function's body and the declarations they reach in function's
    contract."""
    for node in function.nodes:
        for ir in node.irs:
            if isinstance(ir, InternalCall) and isinstance(ir.function, FunctionContract):
                if ir.dispatch is not None:
                    yield ir.dispatch, declaration_of(ir.function)
            elif isinstance(ir, HighLevelCall) and ir.dispatch is not None:
                target = ir.called_function
                if isinstance(target, FunctionContract):
                    yield ir.dispatch, declaration_of(target)
        for value, site in node.dispatch_sites.items():
            if site is not None and isinstance(value, FunctionContract):
                yield site, declaration_of(value)


def _pointer_facts(function: Function) -> Iterable[PointerFact]:
    """What function's nodes access through storage pointers, resolved in its contract."""
    declaration = _declaration(function)
    for node in function.nodes:
        named = {v for ir in node.irs for v in _operands(ir) if isinstance(v, StateVariable)}
        read = frozenset(node.state_variables_read) - named
        written = frozenset(node.state_variables_written) - named
        through = node_state_variables_written_through_parameters(function, node)
        if read or written or through:
            yield declaration, node.node_id, read, written, through


def _operands(ir: Operation) -> list[object]:
    return [*ir.read, ir.lvalue]


def unit_functions(compilation_unit: SlitherCompilationUnit) -> list[Function]:
    """The functions and modifiers of the unit and every function they reach."""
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


BINDING_CLASSES: Analysis[BindingClasses] = Analysis("binding-classes", binding_classes)
