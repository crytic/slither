"""
Context-sensitive, field-sensitive data dependency built on the dataflow framework.

Each function is summarized once, parametrically in its formals (`Formal` markers):
dependencies are a substitution domain, so instantiating a summary at a call site is
exact and callers of a shared internal function never mix (crytic/slither#1742).
The dependencies of a callee's own variables in its callers' contexts are obtained by
instantiating its table along call strings of bounded length `k` from every root function.

Storage is tracked with access paths; reads of storage at transaction start are
`StorageRead` markers resolved over all functions of a contract, which gives the
inter-transactional dependencies (a variable read in one function depends on what
other functions wrote to the same location).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from slither.analyses.access_path import AccessPath, Const, Element, LocalRoot, ParamRoot, StateRoot
from slither.analyses.dataflow.dependency_transfer import (
    EMPTY,
    CallSite,
    Dep,
    Deps,
    FlowEdge,
    FunctionDependency,
    Replay,
    Work,
    is_storage,
)
from slither.analyses.dataflow.engine import Strategy, solve
from slither.analyses.dataflow.interproc import CallContext, SummaryEngine
from slither.analyses.dataflow.ssa import parameter_versions
from slither.analyses.dataflow.markers import Formal
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.variable import Variable
from slither.core.solidity_types import FunctionType
from slither.slithir.operations import InternalCall, InternalDynamicCall, LibraryCall, Return
from slither.slithir.variables import Constant, LocalIRVariable, StateIRVariable, TupleVariable

DEFAULT_CALL_STRING_DEPTH = 3

CallIR = InternalCall | LibraryCall | InternalDynamicCall

Binding = dict[Formal, Deps]


@dataclass(eq=True)
class DepSummary:
    """Dependencies of each returned value and of each location the function writes."""

    returns: tuple[Deps, ...] = ()
    writes: dict[AccessPath, Deps] = field(default_factory=dict)


class DependencyDriver:
    """Interprocedural driver: computes summaries on demand and applies them at calls."""

    def __init__(
        self,
        strategy: Strategy = Strategy.WTO,
        k: int = DEFAULT_CALL_STRING_DEPTH,
        record_flow: bool = False,
        opaque_calls: bool = False,
    ) -> None:
        """record_flow: record the flow edges and definitions of each function, for the data
        flow graph (they are not needed for the dependency tables).

        opaque_calls: an external call's results (return values, success flag, returndata)
        depend on nothing, not on the call's arguments. Unsound for taint, which the
        dependency tables serve; detectors judging what a comparison decides on use it."""
        self.strategy = strategy
        self.k = k
        self.record_flow = record_flow
        self.opaque_calls = opaque_calls
        self.engine: SummaryEngine[DepSummary] = SummaryEngine(self, k=0)
        self.results: dict[Function, Replay] = {}
        self._formals: dict[Function, frozenset[Formal]] = {}
        self._returned: dict[Function, list[Variable]] = {}
        self._copies: dict[Contract, dict[tuple[Contract, str], Function]] = {}
        self._taken: dict[SlitherCompilationUnit, list[Function]] = {}
        self._released = False
        self._interned: dict[Deps, Deps] = {}

    # region InterproceduralAnalysis

    def bottom_summary(self, function: Function, context: CallContext) -> DepSummary:
        return DepSummary()

    def join_summaries(self, left: DepSummary, right: DepSummary, widen: bool) -> DepSummary:
        size = max(len(left.returns), len(right.returns))
        returns = tuple(_at(left.returns, i) | _at(right.returns, i) for i in range(size))
        writes = dict(left.writes)
        for path, deps in right.writes.items():
            writes[path] = writes.get(path, EMPTY) | deps
        return DepSummary(returns, writes)

    def summarize(
        self, engine: SummaryEngine[DepSummary], function: Function, context: CallContext
    ) -> DepSummary:
        analysis = FunctionDependency(function, self)
        solution = solve(analysis, function, self.strategy)
        analysis.replay = Replay()
        for node in solution.graph.nodes:
            state = solution.state_in(node)
            if state is not None:
                analysis.transfer_node(node, state)
        replay = analysis.replay
        # Tables are kept for the whole run and many variables have the same dependencies
        interned = self._interned
        replay.table = {var: interned.setdefault(deps, deps) for var, deps in replay.table.items()}
        self.results[function] = replay
        self._formals.pop(function, None)
        return DepSummary(tuple(replay.returns), dict(replay.exit_paths))

    # endregion
    # region calls

    def analyze(self, function: Function) -> Replay:
        """The final pass over `function`'s fixpoint, computing its summary if needed."""
        if self._released:
            raise RuntimeError(
                f"{function.canonical_name}: the dependency summaries were released; "
                "analyze functions before calling release_summaries"
            )
        if function not in self.results:
            self.engine.summary(function)
        return self.results[function]

    def apply_call(
        self, caller: FunctionDependency, ir: InternalCall | LibraryCall, work: Work
    ) -> None:
        """Instantiate the callee's summary at `ir`: bind its result and apply its writes."""
        callee = ir.function
        if not isinstance(callee, Function):
            return
        self._apply_callee(caller, ir, self._dispatched(caller.function, callee), work)

    def apply_dynamic_call(
        self, caller: FunctionDependency, ir: InternalDynamicCall, work: Work
    ) -> bool:
        """Instantiate at `ir` the summary of each internal function the pointer may hold:
        those of its type whose value the compilation unit takes. False if there is none.

        The result also depends on the pointer, which picks the function.
        """
        callees = [
            self._dispatched(caller.function, f)
            for f in self._pointer_targets(caller.function)
            if _matches(f, ir.function_type)
        ]
        if not callees:
            return False
        lvalue = ir.lvalue
        result = caller.operand(ir.function, work)
        for callee in dict.fromkeys(callees):
            self._apply_callee(caller, ir, callee, work)
            if lvalue is not None:
                result |= work.variables.get(lvalue, EMPTY)
        if lvalue is not None:
            work.variables[lvalue] = result
            caller.record(ir, lvalue, work)
        return True

    def _pointer_targets(self, function: Function) -> list[Function]:
        """The internal functions with a body the compilation unit uses as values"""
        unit = function.compilation_unit
        cached = self._taken.get(unit)
        if cached is None:
            cached = _address_taken(unit)
            self._taken[unit] = cached
        return cached

    def _apply_callee(
        self, caller: FunctionDependency, ir: CallIR, callee: Function, work: Work
    ) -> None:
        summary = self.engine.summary(callee)
        args: list[object] = list(ir.arguments)
        instance = _Instance(caller, callee, args, work)
        if caller.replay is not None:
            # Recorded even when nothing was written: the callee's callees are reached through it
            written = {path: deps for path, deps in work.paths.items() if is_storage(path)}
            caller.replay.entry_paths.append((callee, written))
        lvalue = ir.lvalue
        if lvalue is not None:
            self._bind_result(ir, lvalue, summary, instance)
            if callee.contains_assembly:
                opaque = caller.read_all(args, work)
                work.variables[lvalue] = work.variables.get(lvalue, EMPTY) | opaque
        for path, deps in summary.writes.items():
            self._apply_write(path, instance.subst(deps), instance)
        if caller.replay is not None:
            self._record_call(ir, instance)

    def _dispatched(self, caller: Function, callee: Function) -> Function:
        """The copy of `callee` the caller's contract runs: a call through `super` names the
        base contract's own function, while the derived contract runs its inherited copy."""
        contract = caller.contract if isinstance(caller, FunctionContract) else None
        if contract is None or not isinstance(callee, FunctionContract):
            return callee
        if callee.contract is contract:
            return callee
        copies = self._copies.get(contract)
        if copies is None:
            members = contract.functions + list(contract.modifiers)
            copies: dict[tuple[Contract, str], Function] = {
                (f.contract_declarer, f.full_name): f for f in members
            }
            self._copies[contract] = copies
        return copies.get((callee.contract_declarer, callee.full_name), callee)

    def _bind_result(
        self,
        ir: CallIR,
        lvalue: Variable,
        summary: DepSummary,
        instance: "_Instance",
    ) -> None:
        caller, work = instance.caller, instance.work
        if not summary.returns and instance.callee.returns:
            deps = caller.read_all(instance.args, work)
        else:
            returns = [instance.subst(deps) for deps in summary.returns]
            if isinstance(lvalue, TupleVariable):
                for position, deps in enumerate(returns):
                    work.paths[AccessPath(LocalRoot(lvalue)).extend(Element(Const(position)))] = (
                        deps
                    )
            deps = frozenset().union(*returns) if returns else EMPTY
        work.variables[lvalue] = deps
        caller.record(ir, lvalue, work)

    def _apply_write(self, path: AccessPath, deps: Deps, instance: "_Instance") -> None:
        caller, args, work = instance.caller, instance.args, instance.work
        root = path.root
        if isinstance(root, StateRoot):
            caller.write((path,), deps, work, weak=True)
            return
        if not isinstance(root, ParamRoot) or root.index >= len(args):
            return
        arg = args[root.index]
        bases = caller.paths_of(arg)
        if bases:
            caller.write(tuple(path.rebase(base) for base in bases), deps, work, weak=True)
        if isinstance(arg, Variable) and not isinstance(arg, Constant):
            # Like a store through a reference: the argument (a state variable passed to a
            # storage parameter, as in "s.set(v)") depends on what the callee stored in it,
            # and so do the state variables a storage pointer argument refers to
            for target in (arg, *_pointed_state_variables(arg)):
                caller.store_through(target, deps, work)

    def _record_call(self, ir: CallIR, instance: "_Instance") -> None:
        caller, callee, args = instance.caller, instance.callee, instance.args
        replay = caller.replay
        if replay is None:
            return
        binding = {formal: instance.subst(frozenset({formal})) for formal in self.formals(callee)}
        replay.call_sites.append(CallSite(caller.function, ir, callee, binding))
        if not self.record_flow:
            return
        entries = parameter_versions(callee)
        for arg, param in zip(args, entries, strict=False):
            if isinstance(arg, Variable) and not isinstance(arg, Constant) and param is not None:
                replay.edges.append(FlowEdge(arg, param, ir, "call"))
        lvalue = ir.lvalue
        if lvalue is not None:
            for returned in self.returned_variables(callee):
                replay.edges.append(FlowEdge(returned, lvalue, ir, "return"))

    def formals(self, callee: Function) -> frozenset[Formal]:
        """The formals (with their paths) that `callee`'s results mention."""
        cached = self._formals.get(callee)
        if cached is not None:
            return cached
        replay = self.results.get(callee)
        found: set[Formal] = set()
        if replay is not None:
            for deps in _all_deps(replay):
                found.update(d for d in deps if isinstance(d, Formal) and d.function is callee)
        result = frozenset(found)
        self._formals[callee] = result
        return result

    def returned_variables(self, function: Function) -> list[Variable]:
        """The SSA variables `function` returns."""
        cached = self._returned.get(function)
        if cached is None:
            cached: list[Variable] = [
                value
                for node in function.nodes
                for ir in node.irs_ssa
                if isinstance(ir, Return)
                for value in ir.values
                if isinstance(value, Variable) and not isinstance(value, Constant)
            ]
            self._returned[function] = cached
        return cached

    def release_summaries(self) -> None:
        """Free the summaries once the dependency tables are set up.

        Each function's table and exit paths are kept for the dependency tables, which
        compute their entries when first read, and its flow edges and definitions for the
        data flow graph.
        """
        self._released = True
        self.engine = SummaryEngine(self, k=0)
        self._formals.clear()
        self._returned.clear()
        self._interned.clear()
        for replay in self.results.values():
            replay.returns = []
            replay.call_sites = []

    # endregion
    # region contexts

    def context_bindings(self, roots: Iterable[Function]) -> dict[Function, Binding]:
        """For each function, a binding that substitutes its table into every context at once.

        A context is a call string of length <= k from a root (length 0: the root itself).
        Substituting a table with the returned binding gives the union of the table's
        instances in all the function's contexts. Substitution distributes over unions, so
        the bindings of all the call strings reaching a function are joined level by level
        over the call graph instead of instantiating the table once per call string.
        """
        frontier: dict[Function, Binding] = {root: {} for root in roots}
        result: dict[Function, Binding] = {root: {} for root in frontier}
        for _ in range(self.k):
            following: dict[Function, Binding] = {}
            for function, binding in frontier.items():
                for site in self.analyze(function).call_sites:
                    instance = {f: substitute(deps, binding) for f, deps in site.binding.items()}
                    _join_binding(following, site.callee, instance)
            for function, binding in following.items():
                _join_binding(result, function, binding)
            frontier = following
        return result

    # endregion


@dataclass
class _Instance:
    """Instantiation of a callee's formals with the caller's arguments at one call site."""

    caller: FunctionDependency
    callee: Function
    args: list[object]
    work: Work

    def subst(self, deps: Deps) -> Deps:
        if not any(isinstance(d, Formal) and d.function is self.callee for d in deps):
            return deps
        result: set[Dep] = set()
        for dep in deps:
            if isinstance(dep, Formal) and dep.function is self.callee:
                result |= self._formal(dep)
            else:
                result.add(dep)
        return frozenset(result)

    def _formal(self, formal: Formal) -> Deps:
        if formal.index >= len(self.args):
            return EMPTY
        arg = self.args[formal.index]
        if not formal.steps:
            return self.caller.operand(arg, self.work)
        bases = self.caller.paths_of(arg)
        if not bases:
            return self.caller.operand(arg, self.work)
        paths = tuple(base.extend_all(formal.steps) for base in bases)
        extra: Deps = frozenset({arg}) if isinstance(arg, Variable) else EMPTY
        return self.caller.read_paths(paths, self.work) | extra


def _join_binding(bindings: dict[Function, Binding], function: Function, binding: Binding) -> None:
    """Join `binding` into `function`'s: substituting with the join gives the union of both.

    A formal that one of the two leaves unbound keeps itself in that substitution.
    """
    current = bindings.get(function)
    if current is None:
        bindings[function] = dict(binding)
        return
    for formal in current.keys() - binding.keys():
        current[formal] = current[formal] | {formal}
    for formal, deps in binding.items():
        current[formal] = current.get(formal, frozenset({formal})) | deps


def substitute(deps: Deps, binding: dict[Formal, Deps]) -> Deps:
    """Replace the formals of `binding` in `deps` by what they are bound to."""
    if not binding:
        return deps
    result: set[Dep] = set()
    for dep in deps:
        if isinstance(dep, Formal) and dep in binding:
            result |= binding[dep]
        else:
            result.add(dep)
    return frozenset(result)


def _pointed_state_variables(var: Variable) -> list[StateIRVariable]:
    if not isinstance(var, LocalIRVariable) or not var.is_storage:
        return []
    return [target for target in var.refers_to if isinstance(target, StateIRVariable)]


def _at(values: tuple[Deps, ...], index: int) -> Deps:
    return values[index] if index < len(values) else EMPTY


def _all_deps(replay: Replay) -> Iterable[Deps]:
    yield from replay.table.values()
    yield from replay.returns
    yield from replay.exit_paths.values()


def _address_taken(unit: SlitherCompilationUnit) -> list[Function]:
    """The functions with a body read as a value (`g = f`, `h(f)`, `[f, g]`) in the unit"""
    functions: list[Function] = [*unit.functions_and_modifiers, *unit.functions_top_level]
    for contract in unit.contracts:
        functions += [f for f in contract.functions_declared if f.is_constructor_variables]
    taken: dict[Function, None] = {}
    for function in functions:
        for node in function.nodes:
            for ir in node.irs:
                for value in ir.read:
                    if isinstance(value, Function) and value.is_implemented and value.nodes:
                        taken[value] = None
    return list(taken)


def _matches(function: Function, pointer: FunctionType) -> bool:
    """Whether an internal function has the parameter and return types of a pointer type"""
    if pointer.is_external:
        return False
    params = [str(p.type) for p in function.parameters]
    returns = [str(r.type) for r in function.returns]
    return params == [str(p.type) for p in pointer.params] and returns == [
        str(r.type) for r in pointer.return_values
    ]
