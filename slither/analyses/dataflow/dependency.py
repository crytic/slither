"""
Context-sensitive, field-sensitive data dependency built on the dataflow framework.

Each function is summarized once, parametrically in its formals (`Formal` markers):
dependencies are a substitution domain, so instantiating a summary at a call site is
exact and callers of a shared internal function never mix (crytic/slither#1742).
Context-specific views of a callee's own variables are obtained by instantiating
its table along call strings of bounded length `k` from every root function.

Storage is tracked with access paths; reads of storage at transaction start are
`StorageRead` markers resolved over all functions of a contract, which gives the
inter-transactional dependencies (a variable read in one function depends on what
other functions wrote to the same location).
"""

from collections.abc import Iterable, Iterator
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
)
from slither.analyses.dataflow.engine import SolverStats, Strategy, solve
from slither.analyses.dataflow.interproc import CallContext, SummaryEngine
from slither.analyses.dataflow.ssa import parameter_entry_versions
from slither.analyses.dataflow.markers import Formal
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import InternalCall, LibraryCall, Return
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import Constant, LocalIRVariable, StateIRVariable, TupleVariable

DEFAULT_CALL_STRING_DEPTH = 3


@dataclass(eq=True)
class DepSummary:
    """Dependencies of each returned value and of each location the function writes."""

    returns: tuple[Deps, ...] = ()
    writes: dict[AccessPath, Deps] = field(default_factory=dict)


@dataclass(frozen=True)
class View:
    """A function's dependency table seen from a root function through a call string."""

    root: Function
    function: Function
    call_string: tuple[Operation, ...]
    table: dict[Variable, Deps]


class DependencyDriver:
    """Interprocedural driver: computes summaries on demand and applies them at calls."""

    def __init__(
        self, strategy: Strategy = Strategy.WTO, k: int = DEFAULT_CALL_STRING_DEPTH
    ) -> None:
        self.strategy = strategy
        self.k = k
        self.engine: SummaryEngine[DepSummary] = SummaryEngine(self, k=0)
        self.results: dict[Function, Replay] = {}
        self.stats = SolverStats()
        self._formals: dict[Function, frozenset[Formal]] = {}
        self._returned: dict[Function, list[Variable]] = {}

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
        self.stats.transfers += solution.stats.transfers
        self.stats.edge_transfers += solution.stats.edge_transfers
        self.stats.widenings += solution.stats.widenings
        analysis.replay = Replay()
        for node in solution.graph.nodes:
            state = solution.state_in(node)
            if state is not None:
                analysis.transfer_node(node, state)
        replay = analysis.replay
        self.results[function] = replay
        self._formals.pop(function, None)
        return DepSummary(tuple(replay.returns), dict(replay.exit_paths))

    # endregion
    # region calls

    def analyze(self, function: Function) -> Replay:
        if function not in self.results:
            self.engine.summary(function)
        return self.results[function]

    def apply_call(
        self, caller: FunctionDependency, ir: InternalCall | LibraryCall, work: Work
    ) -> None:
        callee = ir.function
        if not isinstance(callee, Function):
            return
        summary = self.engine.summary(callee)
        args: list[object] = list(ir.arguments)
        instance = _Instance(caller, callee, args, work)
        lvalue = ir.lvalue
        if lvalue is not None:
            self._bind_result(caller, ir, lvalue, summary, instance)
            if callee.contains_assembly:
                opaque = caller.read_all(args, work)
                work.variables[lvalue] = work.variables.get(lvalue, EMPTY) | opaque
        for path, deps in summary.writes.items():
            self._apply_write(caller, path, instance.subst(deps), args, work)
        if caller.replay is not None:
            self._record_call(caller, ir, callee, args, instance)

    def _bind_result(
        self,
        caller: FunctionDependency,
        ir: InternalCall | LibraryCall,
        lvalue: Variable,
        summary: DepSummary,
        instance: "_Instance",
    ) -> None:
        work = instance.work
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

    def _apply_write(
        self,
        caller: FunctionDependency,
        path: AccessPath,
        deps: Deps,
        args: list[object],
        work: Work,
    ) -> None:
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

    def _record_call(
        self,
        caller: FunctionDependency,
        ir: InternalCall | LibraryCall,
        callee: Function,
        args: list[object],
        instance: "_Instance",
    ) -> None:
        replay = caller.replay
        if replay is None:
            return
        binding = {formal: instance.subst(frozenset({formal})) for formal in self.formals(callee)}
        replay.call_sites.append(CallSite(caller.function, ir, callee, binding))
        entries = parameter_entry_versions(callee)
        for arg, param in zip(args, entries, strict=False):
            if isinstance(arg, Variable) and not isinstance(arg, Constant) and param is not None:
                replay.edges.append(FlowEdge(arg, param, ir, "call"))
        lvalue = ir.lvalue
        if lvalue is not None:
            for returned in self.returned_variables(callee):
                replay.edges.append(FlowEdge(returned, lvalue, ir, "return"))

    def formals(self, callee: Function) -> frozenset[Formal]:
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

    # endregion
    # region views

    def views(self, root: Function) -> Iterator[View]:
        """The root's own table, then each callee's table along call strings of length <= k."""
        replay = self.analyze(root)
        yield View(root, root, (), replay.table)
        pending: list[tuple[Function, tuple[Operation, ...], dict[Formal, Deps]]] = [(root, (), {})]
        while pending:
            function, call_string, subst = pending.pop()
            if len(call_string) >= self.k:
                continue
            for site in self.analyze(function).call_sites:
                binding = {f: substitute(deps, subst) for f, deps in site.binding.items()}
                callee_table = self.analyze(site.callee).table
                table = {v: substitute(deps, binding) for v, deps in callee_table.items()}
                string = (*call_string, site.ir)
                yield View(root, site.callee, string, table)
                pending.append((site.callee, string, binding))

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


def substitute(deps: Deps, binding: dict[Formal, Deps]) -> Deps:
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
