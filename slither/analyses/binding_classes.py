"""Classes of the bindings that behave alike (BINDING_CLASSES).

A binding is a function body (its declaration) running in a contract. Slither represents the
bindings of an inherited function by copies, one per inheriting contract; the IR of every copy
is its declaration's except for what its dispatch sites reach in that contract
(slither.core.declarations.dispatch, checked by slither.slithir.utils.dispatch_check).

So a binding is determined by its declaration and by what every dispatch site it can reach
resolves to: its own sites, and those of the bindings its calls and modifiers reach, which run
in the same contract. Two bindings with the same resolutions run the same code on the same
targets.

Bindings with the same key (BindingKey) behave alike, but for what their code accesses
through storage pointers: a storage parameter refers to what the contract's callers pass, and
an assembly pointer to an unknown slot may alias any state variable of the contract. The
first is not part of the code: a summary takes it from its entry
(slither.analyses.reentrancy.pointer_accesses), and the members of a class share a body.
The second is: the SSA gives a write through such a pointer an ALIAS result for each state
variable it may alias. The state variables a call may change (its STATE results) and those a
body receives at entry (its entry parameters) are, likewise, pruned from the state of the
contract by what the body and its callees read and write. The bindings of a class whose SSA
differs in any of these do not share a body (BindingClasses.body).

The key does not name the copies: it stays the same when a binding is a pair (contract,
declaration) instead of a copy. Recursion is handled by computing the keys of a recursive
cycle of the call graph together: its members reach the same sites and nodes.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from slither.analyses.manager import Analysis
from slither.analyses.storage_pointer.solver import strongly_connected_components
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.dispatch import DispatchSite
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations import HighLevelCall, InternalCall, ResultKind
from slither.slithir.variables import StateIRVariable

# A dispatch site, and the declaration it reaches in the binding's contract
Resolution = tuple[DispatchSite, Function]
# A node of a declaration, a place in it, and the state variables its SSA names there in the
# binding's contract, by name: the ALIAS results of its operations ("alias"), the STATE
# results of its operation at a position ("state", position) and its block parameters
# ("parameters")
SSAPlace = tuple[str, int]
SSAFact = tuple[Function, int, SSAPlace, frozenset[str]]


@dataclass(frozen=True)
class BindingKey:
    """What a binding runs: its declaration, and what each dispatch site it may reach
    resolves to."""

    declaration: Function
    resolutions: frozenset[Resolution]


class BindingClasses:
    """The key of each function of a compilation unit, the functions of each key, and the
    SSA facts of each function, which decide which members share a body."""

    def __init__(
        self, keys: dict[Function, BindingKey], facts: dict[Function, frozenset[SSAFact]]
    ) -> None:
        self._keys = keys
        self._facts = facts
        self._bodies: dict[Function, Function] = {}
        self._members: dict[BindingKey, list[Function]] = {}
        for function, key in keys.items():
            self._members.setdefault(key, []).append(function)

    def key(self, function: Function) -> BindingKey:
        """The key of function (of its own, for a function outside the unit's call graph)."""
        key = self._keys.get(function)
        if key is None:
            return BindingKey(_declaration(function), frozenset(_resolutions(function)))
        return key

    def members(self, key: BindingKey) -> list[Function]:
        """The functions with key, in the order of the unit's functions."""
        return self._members.get(key, [])

    def shares_body(self, function: Function, other: Function) -> bool:
        """Whether an analysis may summarize function by the body of other: the same key, and
        the same SSA where it names the state of the contract (whose variables differ between
        contracts): ALIAS and STATE results, and block parameters."""
        if self.key(function) != self.key(other):
            return False
        return self._ssa_facts(function) == self._ssa_facts(other)

    def body(self, function: Function) -> Function:
        """The function whose body an analysis summarizes for function: the first member of
        its class it shares a body with, or function itself if it is not in the unit."""
        body = self._bodies.get(function)
        if body is None:
            members = self.members(self.key(function))
            body = next((m for m in members if self.shares_body(function, m)), function)
            self._bodies[function] = body
        return body

    def _ssa_facts(self, function: Function) -> frozenset[SSAFact]:
        facts = self._facts.get(function)
        return frozenset(_own_ssa_facts(function)) if facts is None else facts


def binding_classes(compilation_unit: SlitherCompilationUnit) -> BindingClasses:
    functions = unit_functions(compilation_unit)
    callees = {f: targets(f) for f in functions}
    resolutions = _transitive(functions, callees, _resolutions)
    facts = _transitive(functions, callees, _own_ssa_facts)
    keys = {f: BindingKey(_declaration(f), resolutions[f]) for f in functions}
    return BindingClasses(keys, facts)


def _transitive[T](
    functions: list[Function],
    callees: dict[Function, list[Function]],
    own: Callable[[Function], Iterable[T]],
) -> dict[Function, frozenset[T]]:
    """own(f) of every function f and of every function it reaches."""
    result: dict[Function, frozenset[T]] = {}
    # Tarjan's components come callees first: a component's callees outside it are done
    for component in strongly_connected_components(functions, callees):
        members = set(component)
        reached: set[T] = set()
        for function in component:
            reached.update(own(function))
            for callee in callees[function]:
                if callee not in members:
                    reached.update(result[callee])
        frozen = frozenset(reached)
        for function in component:
            result[function] = frozen
    return result


def _declaration(function: Function) -> Function:
    return function.function if isinstance(function, FunctionContract) else function


def _resolutions(function: Function) -> Iterable[Resolution]:
    """The dispatch sites of function's body and the declarations they reach in function's
    contract."""
    for node in function.nodes:
        for ir in node.irs:
            if isinstance(ir, InternalCall) and isinstance(ir.function, FunctionContract):
                if ir.dispatch is not None:
                    yield ir.dispatch, ir.function.function
            elif isinstance(ir, HighLevelCall) and ir.dispatch is not None:
                target = ir.called_function
                if isinstance(target, FunctionContract):
                    yield ir.dispatch, target.function
        for value, site in node.dispatch_sites.items():
            if site is not None and isinstance(value, FunctionContract):
                yield site, value.function


def _own_ssa_facts(function: Function) -> Iterable[SSAFact]:
    """Where function's SSA names state variables of its contract, by node: the variables of
    its ALIAS results, of the STATE results of each operation, and of its block parameters."""
    declaration = _declaration(function)
    for node in function.nodes:
        node_id = node.node_id
        aliased: set[str] = set()
        for position, ir in enumerate(node.irs_ssa):
            changed: set[str] = set()
            for result in ir.ssa_results:
                if result.kind is ResultKind.ALIAS:
                    aliased.add(_state_name(result.lvalue))
                elif result.kind is ResultKind.STATE:
                    changed.add(_state_name(result.lvalue))
            if changed:
                yield declaration, node_id, ("state", position), frozenset(changed)
        if aliased:
            yield declaration, node_id, ("alias", 0), frozenset(aliased)
        parameters = frozenset(
            p.canonical_name for p in node.ssa_block_params if isinstance(p, StateIRVariable)
        )
        if parameters:
            yield declaration, node_id, ("parameters", 0), parameters


def _state_name(variable: object) -> str:
    if isinstance(variable, StateIRVariable):
        return variable.canonical_name
    return str(getattr(variable, "name", variable))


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
