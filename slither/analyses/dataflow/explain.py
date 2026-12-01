"""Explain a dependency: the operations a source flowed through to reach a value.

A detector that reports a value because it depends on a source (`block.timestamp`,
`msg.sender`, a parameter of an entry point) can show the path that made the dependency.
The path is a witness built from the same dependency tables the detector decided with,
under the same rules (`FlowRules`): from the value, follow its definition to an operand,
a storage write, a callee's returned value or a caller's argument whose dependencies
contain the source, until an operation reads the source. A path is found only for a
dependency the tables hold, and every step it takes is one they took.

Steps are CFG nodes: straight-line steps inside one function are collapsed to the first
and the last, and a step entering or leaving a function names the call site. Among the
operands and writes that carry the source, the first in source order is followed, so
the path is deterministic.
"""

from collections.abc import Collection, Iterator
from dataclasses import dataclass, field

from slither.analyses.access_path import TOP, AccessPath, Const, SlotRoot, state_path
from slither.analyses.data_dependency.context_sensitive import (
    ContractTable,
    replay_of,
)
from slither.analyses.data_dependency.data_dependency import (
    KEY_SSA,
    KEY_SSA_UNPROTECTED,
    calls_to,
    taint_sources,
)
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow import def_use
from slither.analyses.dataflow.ssa import parameter_versions
from slither.analyses.storage_pointer import points_to_paths
from slither.analyses.storage_pointer.domain import map_keys
from slither.core.source_mapping.source_mapping import Source
from slither.core.cfg.node import Node
from slither.core.declarations import Function, FunctionContract
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable, non_ssa
from slither.slithir.operations import (
    HighLevelCall,
    Index,
    InternalCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    Operation,
    Return,
    SolidityCall,
)
from slither.slithir.utils.ssa_form import BlockParameter
from slither.slithir.variables import (
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)
from slither.core.declarations.binding import inline_callee

_MAX_DEPTH = 64
_NO_CYCLE = 1 << 30
_SSA_VERSIONS = (
    LocalIRVariable,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)


@dataclass(frozen=True)
class FlowRules:
    """How the dependency being explained was decided.

    expand_parameters: callers' arguments flow into parameters (a contract-level query);
    otherwise a parameter is where the function's own explanation stops.
    through_external_calls: an external call's results carry its arguments.
    only_unprotected: only unprotected functions write storage and call (taint from users).
    resolve_storage: storage reads resolve through the contract's writes (a contract or
    detector query); otherwise a read depends only on the state variable read.
    """

    expand_parameters: bool = False
    through_external_calls: bool = True
    only_unprotected: bool = False
    resolve_storage: bool = True


@dataclass(frozen=True)
class FlowStep:
    """A node the value passed through: `source` reads the source, `call` passes it to a
    callee at a call site, `return` returns it to the call site, `store` writes it to the
    storage a later step reads, `flow` is any other step."""

    kind: str
    node: Node


@dataclass(frozen=True)
class Flow:
    """How sink came to depend on source; origin is the node reading the source, when the
    source is a value an operation produces (a balance read, for example)."""

    source: object
    steps: tuple[FlowStep, ...]
    origin: Node | None = None


def explain(
    sink: Variable | SolidityVariable,
    sources: Collection[object],
    function: Function,
    rules: FlowRules,
    call_sites: Collection[Node] = (),
    at: Node | None = None,
) -> Flow | None:
    """The path from one of sources to sink (SSA or not) of function, or None if the
    dependency tables do not make sink depend on any of them under rules.

    With call_sites (the call sites a detector reported), the path enters function through
    one of them, and parameters are followed up to it. With at, a non-SSA sink is the
    version node at reads.
    """
    if not isinstance(sink, Variable):
        return Flow(sink, ()) if sink in sources else None
    witness = _Witness(frozenset(sources), rules, frozenset(call_sites))
    versions = _versions(function, sink)
    if at is not None:
        # The versions written or read there first; the others still count for a non-SSA
        # decision
        written = [getattr(ir, "lvalue", None) for ir in at.irs_ssa]
        read = [v for ir in at.irs_ssa for v in ir.read]
        here = [v for v in [*written, *read] if v is not None and non_ssa(v) is sink]
        versions = list(dict.fromkeys([*here, *versions]))
    for version in [sink, *versions]:
        found = witness.walk(function, version, 0)
        if found is not None:
            path, source = found
            if call_sites and not witness.entered_through_site:
                return None
            return _flow(non_ssa(source), _collapse(path), at)
    return None


def _flow(source: object, steps: list[FlowStep], at: Node | None) -> Flow:
    """The flow, without the steps at the end that are the node a finding reports."""
    origin = steps[0].node if steps and steps[0].kind == "source" else None
    while steps and at is not None and _same_statement(steps[-1].node, at):
        steps = steps[:-1]
    return Flow(source, tuple(steps), origin)


def chain(first: Flow, second: Flow) -> Flow:
    """The flow from first's source through first's sink, which second starts from, to
    second's sink."""
    return Flow(first.source, tuple(_collapse([*first.steps, *second.steps])), first.origin)


def explain_tainted(
    variable: Variable,
    node: Node,
    only_unprotected: bool = False,
    ignore_generic_taint: bool = False,
    ignore_constructor_parameters: bool = False,
) -> Flow | None:
    """explain for is_tainted(variable, node, ...): how variable, read at node, came to
    depend on user input in the contract-level tables."""
    function = node.function
    sources = taint_sources(
        function.compilation_unit, ignore_generic_taint, ignore_constructor_parameters
    )
    rules = FlowRules(expand_parameters=True, only_unprotected=only_unprotected)
    return explain(variable, sources, function, rules, at=node)


def explain_written(variable: StateVariable, function: "Function", node: Node) -> Flow | None:
    """explain for is_tainted(variable, function): how the value node writes to variable
    depends on user input within function (the binding the detector walks)."""
    sources = taint_sources(function.compilation_unit)
    rules = FlowRules(expand_parameters=True, resolve_storage=False)
    return explain(variable, sources, function, rules, at=node)


@dataclass
class _Witness:
    sources: frozenset[object]
    rules: FlowRules
    call_sites: frozenset[Node]
    entered_through_site: bool = False
    _contains: dict[tuple[Function, object], bool] = field(default_factory=dict)
    # The values being walked, with their depth in the walk
    _walking: dict[tuple[Function, object], int] = field(default_factory=dict)
    # Each value walked: the path found (or None) and whether it entered through a reported
    # call site. A value is walked once: failing again on every path reaching it is
    # exponential in the number of merges and storage writers
    _walked: dict[tuple[Function, object], tuple[tuple[list[FlowStep], object] | None, bool]] = (
        field(default_factory=dict)
    )
    # The lowest depth of a value being walked that the current walk reached (a cycle)
    _low: int = _NO_CYCLE
    # Failures that reached a value still being walked, with the lowest depth reached: they
    # hold only once that value fails too (Tarjan's strongly connected components)
    _provisional: dict[tuple[Function, object], int] = field(default_factory=dict)

    # region dependencies

    def _raw(self, function: Function, value: object) -> set[object]:
        # The tables with external call results: a superset of the opaque ones, which the
        # walk narrows by not passing through an external call (computing the opaque tables
        # of every function walked doubled the timestamp detector's time on Aave)
        replay = replay_of(function)
        deps: set[object] = {value}
        if replay is not None and isinstance(value, Variable):
            deps.update(replay.table.get(value, ()))
        entries = parameter_versions(function)
        for index, parameter in enumerate(function.parameters):
            if value is parameter or (index < len(entries) and value is entries[index]):
                deps.add(Formal(function, index))
        return deps

    def _is_source(self, value: object) -> bool:
        return value in self.sources or non_ssa(value) in self.sources

    def contains(self, function: Function, value: object) -> bool:
        """Whether value of function depends on a source under the rules.

        A search over the values reachable from value through the tables and the call sites
        of the parameters it depends on. It caches only answers it proved: True for value,
        False for every value it reached (none reaches a source), never an answer assumed on
        a cycle, so the answers do not depend on the order of the queries."""
        start = (function, value)
        cached = self._contains.get(start)
        if cached is not None:
            return cached
        seen = {start}
        pending = [start]
        while pending:
            current_function, current = pending.pop()
            for dep in sorted(self._raw(current_function, current), key=_dependency_key):
                if self._dep_is_source(current_function, dep):
                    self._contains[start] = True
                    return True
                for argument in self._arguments(current_function, dep):
                    known = self._contains.get(argument)
                    if known is True:
                        self._contains[start] = True
                        return True
                    if known is None and argument not in seen:
                        seen.add(argument)
                        pending.append(argument)
        for reached in seen:
            self._contains[reached] = False
        return False

    def _dep_is_source(self, function: Function, dep: object) -> bool:
        if self._is_source(dep):
            return True
        if isinstance(dep, StorageRead):
            storage = self._storage(function)
            return storage is not None and not self.sources.isdisjoint(
                _with_non_ssa(storage.storage.resolved(dep, function))
            )
        return False

    def _arguments(self, function: Function, dep: object) -> list[tuple[Function, object]]:
        """The (caller, argument) a parameter dependency of function stands for."""
        if not isinstance(dep, Formal) or dep.function is not function:
            return []
        found: list[tuple[Function, object]] = []
        for node, ir in self._callers(dep):
            arguments = getattr(ir, "arguments", [])
            if dep.index < len(arguments):
                found.append((node.function, arguments[dep.index]))
        return found

    def _callers(self, formal: Formal) -> list[tuple[Node, Operation]]:
        if not self.rules.expand_parameters and not self.call_sites:
            return []
        sites = [
            (node, ir)
            for node, ir in calls_to(formal.function)
            if not self.rules.only_unprotected or not node.function.is_protected()
        ]
        if not self.rules.expand_parameters:
            # Reported call sites first; the callers between them and function follow
            sites = [s for s in sites if s[0] in self.call_sites] or sites
        # The copies of one call site, one per contract inheriting the caller, share its
        # location: the contract orders them
        return sorted(sites, key=lambda s: (_location(s[0]), _contract_key(s[0].function)))

    def _storage(self, function: Function) -> ContractTable | None:
        if not self.rules.resolve_storage or not isinstance(function, FunctionContract):
            return None
        contract = function.contract
        key = KEY_SSA_UNPROTECTED if self.rules.only_unprotected else KEY_SSA
        table = contract.context.get(key)
        return table if isinstance(table, ContractTable) else None

    # endregion
    # region walk

    def walk(
        self, function: Function, value: object, depth: int
    ) -> tuple[list[FlowStep], object] | None:
        """The steps from a source to value (in flow order) and the source, if value depends
        on one."""
        key = (function, value)
        if key in self._walked:
            found, entered = self._walked[key]
            self.entered_through_site = self.entered_through_site or entered
            return found
        if key in self._walking:
            self._low = min(self._low, self._walking[key])
            return None
        if key in self._provisional:
            # Failed while a value it reached was being walked, which is still the case: it
            # fails again (as Tarjan's algorithm visits each value of a component once)
            self._low = min(self._low, self._provisional[key])
            return None
        if depth > _MAX_DEPTH:
            # A failure of the depth bound holds for no value of the walk
            self._low = -1
            return None
        if not self.contains(function, value):
            return None
        position = len(self._walking)
        self._walking[key] = position
        entered_before, low_before = self.entered_through_site, self._low
        self.entered_through_site, self._low = False, _NO_CYCLE
        try:
            found = self._walk_definition(function, value, depth)
        finally:
            del self._walking[key]
        entered, low = self.entered_through_site, self._low
        self.entered_through_site = entered_before or entered
        self._low = min(low_before, low)
        self._settle(key, position, found, entered, low)
        return found

    def _settle(
        self,
        key: tuple[Function, object],
        position: int,
        found: tuple[list[FlowStep], object] | None,
        entered: bool,
        low: int,
    ) -> None:
        """Cache what the walk of key proved: a path, or a failure that reached no value still
        being walked below key (with the failures that only reached key or values above it)."""
        inner = [k for k, at in self._provisional.items() if at >= position]
        for k in inner:
            del self._provisional[k]
        if found is not None:
            self._walked[key] = (found, entered)
        elif low >= position:
            for failed in [*inner, key]:
                self._walked[failed] = (None, False)
        else:
            self._provisional[key] = low

    def _walk_definition(
        self, function: Function, value: object, depth: int
    ) -> tuple[list[FlowStep], object] | None:
        definition = def_use.definition(function, value) if isinstance(value, Variable) else None
        if definition is None or (isinstance(definition, BlockParameter) and definition.is_entry):
            return self._walk_entry(function, value, depth)
        if self._is_source(value):
            # A source defined in function (a balance read): where it is read
            return [FlowStep("source", definition.node)], value
        if isinstance(definition, Operation):
            return self._walk_operation(function, definition, depth)
        # A merge or another version of a variable: follow its incoming values
        for incoming in function.ssa_links.read(definition):
            if self._is_source(incoming):
                return [FlowStep("source", definition.node)], incoming
            found = self.walk(function, incoming, depth + 1)
            if found is not None:
                return found
        return None

    def _walk_entry(
        self, function: Function, value: object, depth: int
    ) -> tuple[list[FlowStep], object] | None:
        """value is defined by no operation of function: a parameter, or storage at entry."""
        if self._is_source(value):
            return [], value
        for index, parameter in enumerate(function.parameters):
            if non_ssa(value) is parameter:
                return self._walk_caller(Formal(function, index), depth)
        return self._walk_storage(function, value, depth)

    def _walk_caller(self, formal: Formal, depth: int) -> tuple[list[FlowStep], object] | None:
        for node, ir in self._callers(formal):
            arguments = getattr(ir, "arguments", [])
            caller = node.function
            if formal.index >= len(arguments):
                continue
            argument = arguments[formal.index]
            if self._is_source(argument):
                found: tuple[list[FlowStep], object] | None = ([], argument)
            else:
                found = self.walk(caller, argument, depth + 1)
            if found is not None:
                if node in self.call_sites:
                    self.entered_through_site = True
                path, source = found
                return [*path, FlowStep("call", node)], source
        return None

    def _walk_operation(
        self, function: Function, ir: Operation, depth: int
    ) -> tuple[list[FlowStep], object] | None:
        if not self.rules.through_external_calls and _is_external_call(ir):
            # Its results depend on nothing under the rules
            return None
        lvalue = ir.lvalue
        if isinstance(ir, (Index, Member, Length)):
            stored = self._walk_storage(function, lvalue, depth)
            if stored is not None:
                path, source = stored
                return [*path, FlowStep("flow", ir.node)], source
            operands = [ir.variable_right] if isinstance(ir, Index) else []
        elif isinstance(ir, SolidityCall) and ir.function.name.startswith("sload("):
            stored = self._walk_storage(function, lvalue, depth, ir)
            if stored is not None:
                path, source = stored
                return [*path, FlowStep("flow", ir.node)], source
            operands = list(ir.read)
        else:
            operands = list(ir.read)
        for operand in operands:
            if self._is_source(operand):
                return [FlowStep("source", ir.node)], operand
            found = self.walk(function, operand, depth + 1)
            if found is not None:
                path, source = found
                return [*path, FlowStep("flow", ir.node)], source
        callee = inline_callee(function, ir)
        if callee is not None:
            returned = self._walk_return(callee, depth)
            if returned is not None:
                path, source = returned
                return [*path, FlowStep("return", ir.node)], source
        return None

    def _walk_return(self, callee: Function, depth: int) -> tuple[list[FlowStep], object] | None:
        for value, node in _returned(callee):
            if self._is_source(value):
                return [FlowStep("source", node)], value
            found = self.walk(callee, value, depth + 1)
            if found is not None:
                path, source = found
                return [*path, FlowStep("flow", node)], source
        return None

    def _walk_storage(
        self, function: Function, value: object, depth: int, sload: SolidityCall | None = None
    ) -> tuple[list[FlowStep], object] | None:
        """value reads storage: the write that stored the source there, in any function
        whose writes the read resolves against."""
        storage = self._storage(function)
        if storage is None or value is None:
            return None
        raw = sorted(self._raw(function, value), key=_dependency_key)
        reads = [d for d in raw if isinstance(d, StorageRead)]
        paths = _read_paths(function, value, sload) or [m.path for m in reads]
        for writer in sorted(storage.storage.writers, key=_function_key):
            for stored, node in _writes(writer, paths):
                if self._is_source(stored):
                    return [FlowStep("source", node), FlowStep("store", node)], stored
                found = self.walk(writer, stored, depth + 1)
                if found is not None:
                    path, source = found
                    return [*path, FlowStep("store", node)], source
        return None

    # endregion


def _is_external_call(ir: Operation) -> bool:
    if isinstance(ir, LibraryCall):
        return False
    return isinstance(ir, (HighLevelCall, LowLevelCall))


def _versions(function: Function, variable: Variable) -> list[Variable]:
    if isinstance(variable, _SSA_VERSIONS + (ReferenceVariable,)):
        return []
    return sorted(def_use.versions(function, variable), key=str)


def _returned(function: Function) -> Iterator[tuple[object, Node]]:
    """The values function returns, with their return nodes, in source order."""
    for node in sorted(function.nodes, key=_location):
        for ir in node.irs_ssa_of(Return):
            for value in ir.values:
                yield value, node


def _read_paths(function: Function, value: object, sload: SolidityCall | None) -> list[AccessPath]:
    if sload is not None:
        return []
    if isinstance(value, StateIRVariable):
        return [state_path(value.non_ssa_version)]
    if isinstance(value, Variable):
        return [_coarse(p) for p in points_to_paths(function, value)]
    return []


def _writes(writer: Function, paths: list[AccessPath]) -> Iterator[tuple[object, Node]]:
    """The values writer stores in a location that may alias one of paths, in order."""
    for node in sorted(writer.nodes, key=_location):
        for ir in node.irs_ssa:
            if isinstance(ir, SolidityCall) and ir.function.name.startswith("sstore("):
                if len(ir.arguments) == 2 and any(isinstance(p.root, SlotRoot) for p in paths):
                    yield ir.arguments[1], node
                continue
            lvalue = getattr(ir, "lvalue", None)
            if isinstance(lvalue, StateIRVariable):
                written = [state_path(lvalue.non_ssa_version)]
            elif isinstance(lvalue, ReferenceVariable) and not isinstance(
                ir, (Index, Member, Length)
            ):
                written = [_coarse(p) for p in points_to_paths(writer, lvalue)]
            else:
                continue
            if any(w.may_alias(p) for w in written for p in paths):
                yield lvalue, node


def _coarse(path: AccessPath) -> AccessPath:
    return map_keys(path, lambda key: key if isinstance(key, Const) else TOP)


def _with_non_ssa(values: Collection[object]) -> set[object]:
    return {*values, *(non_ssa(v) for v in values)}


def _location(node: Node) -> tuple[str, int, int]:
    source = node.source_mapping
    if source is None:
        return ("", 0, node.node_id)
    return (source.filename.relative, source.start, node.node_id)


def _same_statement(left: Node, right: Node) -> bool:
    """The same node, or nodes of one statement (a return of an expression has an
    expression node and a return node with the same source)."""
    if left is right:
        return True
    a, b = left.source_mapping, right.source_mapping
    return (
        a is not None
        and b is not None
        and (a.filename.absolute, a.start, a.length) == (b.filename.absolute, b.start, b.length)
    )


def _function_location(function: Function) -> tuple[str, int, str]:
    source = function.source_mapping
    if source is None:
        return ("", 0, function.canonical_name)
    return (source.filename.relative, source.start, function.canonical_name)


def _contract_key(function: Function) -> tuple[str, str]:
    """The contract a copy of a function belongs to, then the contract declaring it."""
    if isinstance(function, FunctionContract):
        return (function.contract.name, function.contract_declarer.name)
    return ("", "")


def _function_key(function: Function) -> "_FunctionKey":
    """Orders functions by their declaration, then their copies by contract."""
    return (_function_location(function), _contract_key(function))


_FunctionKey = tuple[tuple[str, int, str], tuple[str, str]]
_NO_FUNCTION: _FunctionKey = (("", 0, ""), ("", ""))


def _dependency_key(value: object) -> tuple[str, str, _FunctionKey, int]:
    """Orders dependencies by what they denote (kind, name, owning function, position), not by
    their address: the walk follows the first one leading to a source."""
    # A function's own `function` is its declaration, not an owner
    owner = None if isinstance(value, Function) else getattr(value, "function", None)
    owner_key = _function_key(owner) if isinstance(owner, Function) else _NO_FUNCTION
    source = getattr(value, "source_mapping", None)
    start = source.start if isinstance(source, Source) else -1
    return (type(value).__name__, str(value), owner_key, start)


def _collapse(path: list[FlowStep]) -> list[FlowStep]:
    """Straight-line steps inside one function become the first and the last; the steps
    entering or leaving a function, and repeated nodes, are kept once."""
    collapsed: list[FlowStep] = []
    for step in path:
        if collapsed and _same_statement(collapsed[-1].node, step.node):
            if step.kind != "flow":
                collapsed[-1] = step
            continue
        collapsed.append(step)
    result: list[FlowStep] = []
    for index, step in enumerate(collapsed):
        previous = collapsed[index - 1] if index else None
        following = collapsed[index + 1] if index + 1 < len(collapsed) else None
        inner = (
            step.kind == "flow"
            and previous is not None
            and following is not None
            and previous.kind == "flow"
            and following.kind == "flow"
            and previous.node.function is step.node.function is following.node.function
        )
        if not inner:
            result.append(step)
    return result
