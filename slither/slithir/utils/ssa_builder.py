"""
SlithIR SSA construction with basic-block arguments, in the style of MLIR.

There are no phi operations. Every CFG node is a block:

- a node where several definitions of a variable meet declares a block parameter for it
  (Node.ssa_block_params) and each predecessor passes one argument per parameter on its
  edge (Node.ssa_jump_args);
- the parameters of the entry node are the function's parameters (always version 0) and
  the state variables live at entry. What they receive from outside the function
  (SSALinks.entry_args, the binding's) is bound by Function.link_ssa once every function has its SSA: the
  arguments of the internal call sites for a parameter, and the initial version and the
  versions at the end of every function of the contract for a state variable (the state a
  transaction starts from);
- an operation that changes a variable without naming it as its lvalue defines the new
  version as a result (Operation.ssa_results, slither.slithir.operations.ssa_result): a
  WEAK result for the variable written through a reference, ALIAS results for what a storage
  pointer written through may alias, STATE results for the state variables a call may
  change. A modifier's `_` is a Placeholder operation, whose STATE results are what the
  modified function's body may change.

Construction follows Cytron et al.: parameters are placed on the iterated dominance
frontier of the definitions of each variable where the variable is live (pruned SSA),
then variables are renamed along the dominator tree. A state variable is live where the
function may read it, and at its exit when the function writes it, directly or through its
internal calls (its value there is what the callers and the next transactions see; what a
call that may run anything writes is not followed to the exit). On structured (reducible) control flow
this places the same parameters as Braun et al. 2013 with trivial phi removal.

Definitions taken into account:
- direct writes (strong updates);
- writes through a reference (x[i] = v, s.f = v, delete x[i]): a weak update of
  the variable the reference points to, and of every state variable (or
  storage parameter) a storage pointer may alias at that point. The aliases are
  tracked flow-sensitively per root here, on top of the storage the IR's
  temporaries, tuples and callees' returns may refer to
  (slither.analyses.storage_pointer.pre_ssa, which runs before SSA); the precise
  points-to analysis for clients runs on the SSA form afterwards;
- calls that may modify state variables, and the placeholder of a modifier (STATE
  results). An internal call defines the state variables its callee may write, directly or
  through its own internal calls (state_write_summaries: a fixpoint over the internal call
  graph, which covers recursion), or every state variable if the callee may run a call that
  may run anything; the sources of each result are the callee's end versions. An
  internal call to a function without SSA in this contract (a library's internal function, a
  free function) defines every state variable. Any other call (external, low-level, through a function pointer, an assembly call or create)
  may reenter, and a placeholder runs the modified body: they define every state variable,
  with the end versions of every function of the contract as sources. A library call
  defines nothing. Results are pruned by liveness, like block parameters. A call never
  changes a constant, nor an immutable outside a constructor (base constructors) or a
  modifier (which may modify a constructor);
- declarations without initial value, which reset a local to its zero value
  (version 0).

Try/catch: the success clause (CATCH_NORMAL) reads the temporaries of the try
call, so it shares the SSA temporaries of its TRY node. The catch clauses
(CATCH_ERROR) are entered when the try call reverts: on these exceptional edges
the state variables keep the versions they had before the try call, so a catch
clause counts as a definition of the state variables the try call defines.
"""

from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import cast
from dataclasses import dataclass

from slither.core.variables.data_location import DataLocation
from slither.core.cfg.node import Node, NodeType
from slither.utils.utils import unroll
from slither.core.dominators.utils import compute_dominance, reverse_postorder
from slither.core.cfg.scope import Scope
from slither.core.declarations.binding import CallKind, call_of
from slither.core.declarations.function import Function
from slither.core.declarations.modifier import Modifier
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations import (
    Assignment,
    Delete,
    HighLevelCall,
    Index,
    InternalCall,
    InternalDynamicCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    Operation,
    OperationWithLValue,
    Placeholder,
    ResultKind,
    SSAResult,
    SolidityCall,
)
from slither.analyses.storage_pointer.pre_ssa import ANY_TARGET, Target, pre_ssa_targets
from slither.analyses.storage_pointer.propagation import is_reference_type
from slither.slithir.utils.ssa import SSAInstances, copy_ir, local_key
from slither.slithir.utils.ssa_form import (
    BlockParameter,
    IncomingValue,
    SSALinks,
    SSAStep,
    pointer_targets,
    ssa_sequence,
)
from slither.slithir.utils.try_catch import try_call
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)
from slither.slithir.variables.reference_ssa import ReferenceVariableSSA
from slither.slithir.variables.variable import SlithIRVariable

LocalKey = tuple[LocalVariable, str]
# A local variable family is keyed by (non-SSA variable, name), a state one by canonical name
Family = LocalKey | str
SSAVariable = LocalIRVariable | StateIRVariable
# What a storage pointer refers to (LocalIRVariable.refers_to)
PointerTarget = SlithIRVariable | TemporaryVariable
Temporaries = tuple[dict[int, TemporaryVariableSSA], dict[int, TupleVariableSSA]]
AliasState = dict[LocalKey, frozenset[Family]]
# (kind, family, operation index); kinds: use, kill, weak, call, decl
Event = tuple[str, Family, int]

_EMPTY: frozenset[Family] = frozenset()


def _enqueue(worklist: deque[Node], queued: set[Node], nodes: Iterable[Node]) -> None:
    for node in nodes:
        if node not in queued:
            queued.add(node)
            worklist.append(node)


def dedup(nodes: Iterable[Node]) -> list[Node]:
    return list(dict.fromkeys(nodes))


def storage_key(variable: LocalVariable) -> LocalKey:
    """Family of the placeholder for the storage a storage parameter/return points to"""
    base = variable.non_ssa_version
    return (base, f"STORAGE_{base.name}")


def declaration_resets(node: Node) -> bool:
    """Whether a declaration without value resets its local to zero where it runs.

    Before solc 0.5.0, the locals of a function are zeroed once at its start (function
    scoping), so `uint x;` in a loop keeps the value of the previous iteration; a Yul `let`
    always sets zero.
    """
    unit = node.function.compilation_unit
    scope = node.scope
    if not unit.is_solidity or (isinstance(scope, Scope) and scope.is_yul):
        return True
    return unit.solc_at_least(0, 5)


def is_store(ir: Operation) -> bool:
    """True if ir writes through a reference (x[i] = v, s.f = v, delete x[i], ...)"""
    if isinstance(ir, (Index, Member, Length)):
        return False
    lvalue = ir.lvalue
    return isinstance(lvalue, ReferenceVariable) and lvalue.points_to is not None


def deletes_through_pointer(ir: Operation) -> bool:
    """True if ir is delete p.f (or delete p[i]) with p a storage pointer: it changes p's pointee

    The IR defines a version of the pointer p, which keeps pointing to the same storage.
    """
    if not isinstance(ir, Delete):
        return False
    return ir.lvalue.is_storage_pointer


# Assembly builtins that may change storage without naming a state variable: raw writes, and
# calls and creations, which may reenter
STATE_CHANGING_BUILTINS = {
    "sstore(uint256,uint256)",
    "tstore(uint256,uint256)",
    "call(uint256,uint256,uint256,uint256,uint256,uint256,uint256)",
    "callcode(uint256,uint256,uint256,uint256,uint256,uint256,uint256)",
    "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)",
    "create(uint256,uint256,uint256)",
    "create2(uint256,uint256,uint256,uint256)",
}


def may_modify_state(ir: Operation) -> bool:
    """Operations after which state variables are given a new version (STATE results): calls,
    and assembly writing raw storage or calling (`sstore(x.slot, v)` is lowered to `x := v`)"""
    if isinstance(ir, LibraryCall):
        return False
    if isinstance(ir, SolidityCall):
        return ir.function.name in STATE_CHANGING_BUILTINS
    return isinstance(ir, (InternalCall, HighLevelCall, InternalDynamicCall, LowLevelCall))


def _call_target(binding: Function, ir: Operation) -> Function | None:
    """The declaration an internal call of binding runs; None for the other calls, which may
    reenter (a library call among them)"""
    call = call_of(binding, ir)
    if call is None or call.kind is not CallKind.INTERNAL:
        return None
    callee = call.inline_callee
    return None if callee is None else callee.function


@dataclass(frozen=True)
class WriteSummary:
    """The state variables a function writes, directly or through the internal calls of the
    contract (known), and whether it runs a call that may run anything (unknown: an external,
    low-level or dynamic call, a placeholder, an assembly builtin writing raw storage, an
    internal call to a function without SSA in the contract)."""

    known: frozenset[str]
    unknown: bool


def state_write_summaries(
    builders: Mapping[Function, "SSABuilder"],
) -> dict[Function, WriteSummary]:
    """The write summary of each function, propagated along the internal calls up to a
    fixpoint, which covers recursion."""
    summaries = {
        function: WriteSummary(builder.direct_state_writes(), False)
        for function, builder in builders.items()
    }
    changed = True
    while changed:
        changed = False
        for function, builder in builders.items():
            current = summaries[function]
            known = set(current.known)
            unknown = current.unknown
            for callee in builder.callees():
                callee_summary = None if callee is None else summaries.get(callee)
                if callee_summary is None:
                    unknown = True
                else:
                    known |= callee_summary.known
                    unknown = unknown or callee_summary.unknown
            updated = WriteSummary(frozenset(known), unknown)
            if updated != current:
                summaries[function] = updated
                changed = True
    return summaries


class _Graph:
    """CFG restricted to the nodes of a function, with dominators and frontiers.

    Nodes reachable from the entry form the live region; the remaining nodes
    form a dead region with its own roots. Edges between regions are ignored.
    """

    def __init__(self, function: Function, entry: Node) -> None:
        self.nodes = dedup([entry, *function.nodes])
        members = set(self.nodes)
        self.live = set(reverse_postorder([entry], lambda n: [s for s in n.sons if s in members]))
        self.preds: dict[Node, list[Node]] = {}
        self.succs: dict[Node, list[Node]] = {}
        for node in self.nodes:
            same = self._same_region(node, members)
            self.preds[node] = dedup(f for f in node.fathers if same(f))
            self.succs[node] = dedup(s for s in node.sons if same(s))
        self.roots = [entry, *self._dead_roots()]
        dominance = compute_dominance(self.roots, lambda n: self.succs[n])
        self.order = dominance.order
        self.idom = dominance.idom
        self.frontier = dominance.frontier
        self.children: dict[Node, list[Node]] = {node: [] for node in self.nodes}
        for node, dominator in self.idom.items():
            if dominator is not None:
                self.children[dominator].append(node)
        for children in self.children.values():
            children.sort(key=lambda n: n.node_id)

    def _same_region(self, node: Node, members: set[Node]) -> Callable[[Node], bool]:
        in_live = node in self.live
        return lambda other: other in members and (other in self.live) == in_live

    def _dead_roots(self) -> list[Node]:
        dead = [node for node in self.nodes if node not in self.live]
        roots = [node for node in dead if not self.preds[node]]
        covered = set(reverse_postorder(roots, lambda n: self.succs[n]))
        for node in sorted(dead, key=lambda n: n.node_id):
            if node not in covered:
                roots.append(node)
                covered.update(reverse_postorder([node], lambda n: self.succs[n]))
        return roots


class SSABuilder:
    """Builds node.irs_ssa, block parameters and jump arguments for one function"""

    def __init__(
        self,
        function: Function,
        all_state_variables_instances: dict[str, StateIRVariable],
        bindings: Sequence[Function] = (),
        states: Iterable[str] | None = None,
    ) -> None:
        assert function.entry_point is not None
        self._function = function
        # The bindings running the body: a call runs the callee of any of them
        self._bindings = list(bindings) or [function]
        self._entry: Node = function.entry_point
        # Latest version of each state variable, shared by all the functions (the versions of
        # a variable are numbered across them)
        self._all_state = all_state_variables_instances
        # The state variables the function sees (all of them by default), in order
        self._states = dict.fromkeys(all_state_variables_instances if states is None else states)
        self._graph = _Graph(function, self._entry)
        self._pointers = pre_ssa_targets(function)
        # Families each storage pointer definition (node, position) may refer to
        self._def_targets: dict[tuple[Node, int], frozenset[Family]] = {}
        self._initial: dict[Family, SSAVariable] = {}
        self._counters: dict[LocalKey, int] = {}
        self._order: dict[Family, int] = {}
        # Families read or written by the operations of the function
        self._seen: set[Family] = set()
        self._events: dict[Node, list[Event]] = {}
        self._store_aliases: dict[tuple[Node, int], frozenset[Family]] = {}
        self._live_in: dict[Node, set[Family]] = {}
        self._live_after_call: dict[tuple[Node, int], set[str]] = {}
        self._call_defined = self._states_calls_may_define()
        # The declarations each call (node, position) runs in the bindings, None when it may
        # run anything
        self._call_targets: dict[tuple[Node, int], list[Function | None]] = {}
        # What each function of the contract may write (state_write_summaries)
        self._summaries: Mapping[Function, WriteSummary] = {}
        self._params: dict[Node, list[Family]] = {node: [] for node in self._graph.nodes}
        # For each TRY node: the state versions before the try call, and its temporaries
        self._before_try: dict[Node, dict[str, StateIRVariable]] = {}
        self._try_temporaries: dict[Node, Temporaries] = {}

    def _states_calls_may_define(self) -> set[str]:
        function = self._function
        immutables_may_change = function.is_constructor or isinstance(function, Modifier)
        return {
            name
            for name, variable in ((n, self._all_state[n]) for n in self._states)
            if not variable.is_constant and (immutables_may_change or not variable.is_immutable)
        }

    def run(self) -> None:
        self.analyze()
        self.build({})

    def analyze(self) -> None:
        """Compute what the operations read and write (no SSA is built yet)"""
        self._register_initial_families()
        self._compute_events()

    def build(self, summaries: Mapping[Function, WriteSummary]) -> None:
        """Build the SSA, given what the functions of the contract may write"""
        self._summaries = summaries
        self._create_initial_versions()
        self._compute_liveness()
        self._place_parameters()
        self._rename()
        propagate_storage_references(self._graph.nodes, self._function.ssa_links)

    def direct_state_writes(self) -> frozenset[str]:
        """The state variables the operations of the function write (not its callees)"""
        return frozenset(
            family
            for events in self._events.values()
            for kind, family, _ in events
            if kind in ("kill", "weak") and isinstance(family, str)
        )

    def callees(self) -> list[Function | None]:
        """The declarations the calls run (None for a call that may run anything)"""
        return [callee for callees in self._call_targets.values() for callee in callees]

    def _writes(self, callees: list[Function | None]) -> set[str]:
        """The state variables a call running one of callees may change"""
        writes: set[str] = set()
        for function in callees:
            summary = None if function is None else self._summaries.get(function)
            if summary is None or summary.unknown:
                return self._call_defined
            writes |= summary.known
        return self._call_defined & writes

    def _known_writes(self) -> set[str]:
        """The state variables this function writes, directly or through internal calls: live
        at its exit (what the calls that may run anything write is not)"""
        summary = self._summaries.get(self._function)
        known = set(self._states) if summary is None else summary.known
        return self._call_defined & known

    def _register_initial_families(self) -> None:
        function = self._function
        for variable in [*function.parameters, *function.returns]:
            if variable.name is None or variable.name == "":
                continue
            self._register(local_key(variable))
            if variable.is_storage:
                self._register(storage_key(variable))
        for name in self._states:
            self._register(name)

    # region Families and versions

    def _register(self, family: Family) -> None:
        if family not in self._order:
            self._order[family] = len(self._order)

    def _family(self, variable: object) -> Family | None:
        if isinstance(variable, ReferenceVariable):
            variable = variable.points_to_origin
        if isinstance(variable, StateVariable):
            name = variable.canonical_name
            if name not in self._states:
                return None
            self._seen.add(name)
            return name
        if isinstance(variable, LocalVariable):
            key = local_key(variable)
            self._register(key)
            self._seen.add(key)
            return key
        return None

    def _create_initial_versions(self) -> None:
        function = self._function
        for variable in [*function.parameters, *function.returns]:
            if variable.name is None or variable.name == "":
                continue
            ssa = LocalIRVariable(variable)
            if variable in function.parameters:
                function.add_parameter_ssa(ssa)
            else:
                function.add_return_ssa(ssa)
            self._initial[local_key(variable)] = ssa
            self._register(local_key(variable))
            if ssa.is_storage:
                placeholder = LocalIRVariable(variable)
                placeholder.name = storage_key(variable)[1]
                placeholder.set_location(DataLocation.REFERENCE_TO_STORAGE)
                ssa.refers_to = {placeholder}
                self._initial[storage_key(variable)] = placeholder
                self._register(storage_key(variable))
        for name in self._states:
            self._register(name)

    def _initial_version(self, family: Family) -> SSAVariable:
        if family not in self._initial:
            if isinstance(family, str):
                self._initial[family] = StateIRVariable(self._all_state[family])
            else:
                self._initial[family] = LocalIRVariable(family[0])
        return self._initial[family]

    def _new_version(
        self,
        family: Family,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> SSAVariable:
        if isinstance(family, str):
            latest = self._all_state[family]
            state = StateIRVariable(latest)
            state.index = latest.index + 1
            self._all_state[family] = state
            states[family] = state
            return state
        base = self._initial_version(family)
        assert isinstance(base, LocalIRVariable)
        local = LocalIRVariable(base)
        local.index = self._counters.get(family, 0) + 1
        self._counters[family] = local.index
        locals_[family] = local
        return local

    def _current(
        self,
        family: Family,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> SSAVariable:
        if isinstance(family, str):
            if family not in states:
                initial = self._initial_version(family)
                assert isinstance(initial, StateIRVariable)
                states[family] = initial
            return states[family]
        if family not in locals_:
            initial = self._initial_version(family)
            assert isinstance(initial, LocalIRVariable)
            locals_[family] = initial
        return locals_[family]

    # endregion
    # region Effects of the operations on variables

    def _translate(self, targets: Iterable[Target]) -> frozenset[Family]:
        """Families of the roots the pre-SSA pass gives (unknown storage: every family)"""
        families: set[Family] = set()
        for target in targets:
            if target == ANY_TARGET or isinstance(target, tuple):
                families |= self._call_defined
                families |= {storage_key(v) for v in self._storage_parameters()}
            elif isinstance(target, str) and target in self._states:
                families.add(target)
            elif isinstance(target, int):
                parameter = self._function.parameters[target]
                if bool(parameter.name) and parameter.is_storage:
                    families.add(storage_key(parameter))
        return frozenset(families)

    def _storage_parameters(self) -> list[LocalVariable]:
        variables = [*self._function.parameters, *self._function.returns]
        return [v for v in variables if bool(v.name) and v.is_storage]

    def _pointer_targets(self, value: object, aliases: AliasState) -> frozenset[Family]:
        if isinstance(value, ReferenceVariable) and isinstance(
            value.points_to_origin, (StateVariable, LocalVariable)
        ):
            value = value.points_to_origin
        if isinstance(value, StateVariable) and not value.is_constant:
            family = self._family(value)
            return _EMPTY if family is None else frozenset({family})
        if isinstance(value, LocalVariable) and value.is_storage:
            return aliases.get(local_key(value), _EMPTY)
        return self._translate(self._pointers.targets(value))

    def _alias_transfer(
        self, ir: Operation, aliases: AliasState, site: tuple[Node, int] | None = None
    ) -> None:
        if is_store(ir):
            return
        lvalue = ir.lvalue
        if deletes_through_pointer(ir):
            return
        if isinstance(lvalue, LocalVariable) and lvalue.is_storage:
            if isinstance(ir, Assignment) and is_reference_type(getattr(ir.rvalue, "type", None)):
                targets = self._pointer_targets(ir.rvalue, aliases)
            else:
                targets = self._translate(self._pointers.definition(ir))
            aliases[local_key(lvalue)] = targets
            if site is not None:
                self._def_targets[site] = targets

    def _declaration_transfer(self, node: Node, aliases: AliasState) -> None:
        """A storage pointer declared without value points to slot 0 (solc < 0.5)"""
        declared = node.variable_declaration
        if (
            isinstance(declared, LocalVariable)
            and declared.is_storage
            and not any(ir.lvalue is declared for ir in node.irs)
        ):
            aliases[local_key(declared)] = self._translate(self._pointers.at_slot(0))

    def _initial_aliases(self, node: Node) -> AliasState:
        if node is not self._entry:
            return {}
        aliases: AliasState = {}
        for variable in [*self._function.parameters, *self._function.returns]:
            if variable.name is not None and variable.name != "" and variable.is_storage:
                aliases[local_key(variable)] = frozenset({storage_key(variable)})
        return aliases

    @staticmethod
    def _merge_aliases(states: list[AliasState]) -> AliasState:
        merged: dict[LocalKey, set[Family]] = {}
        for state in states:
            for key, targets in state.items():
                merged.setdefault(key, set()).update(targets)
        return {key: frozenset(targets) for key, targets in merged.items()}

    def _node_events(self, node: Node, aliases: AliasState) -> list[Event]:
        events: list[Event] = []
        declared = node.variable_declaration
        if (
            declared is not None
            and declaration_resets(node)
            and not any(ir.lvalue is declared for ir in node.irs)
        ):
            events.append(("decl", self._family(declared) or local_key(declared), -1))
        self._declaration_transfer(node, aliases)
        for position, ir in enumerate(node.irs):
            for read in unroll(ir.read):
                family = self._family(read)
                if family is not None:
                    events.append(("use", family, position))
            events += self._definition_events(node, position, ir, aliases)
            if may_modify_state(ir):
                events.append(("call", "", position))
                self._call_targets[(node, position)] = list(
                    dict.fromkeys(_call_target(binding, ir) for binding in self._bindings)
                )
            self._alias_transfer(ir, aliases, (node, position))
        if node.type is NodeType.PLACEHOLDER:
            # The body of the modified function runs here and may write any state variable
            events.append(("call", "", len(node.irs)))
            self._call_targets[(node, len(node.irs))] = [None]
        return events

    def _definition_events(
        self, node: Node, position: int, ir: Operation, aliases: AliasState
    ) -> list[Event]:
        if isinstance(ir, (Index, Member, Length)):
            return []
        lvalue = ir.lvalue
        if not is_store(ir):
            family = self._family(lvalue)
            is_variable = isinstance(lvalue, (LocalVariable, StateVariable))
            if not is_variable or family is None:
                return []
            if deletes_through_pointer(ir):
                assert isinstance(lvalue, LocalVariable)
                return [
                    ("kill", family, position),
                    *self._alias_events(node, position, lvalue, aliases),
                ]
            return [("kill", family, position)]
        assert isinstance(lvalue, ReferenceVariable)
        origin = lvalue.points_to_origin
        family = self._family(origin)
        events: list[Event] = [] if family is None else [("weak", family, position)]
        if isinstance(origin, LocalVariable) and origin.is_storage:
            events += self._alias_events(node, position, origin, aliases)
        elif family is None:
            # A write through storage a call returned (f().a = 1)
            events += self._alias_events(node, position, origin, aliases)
        return events

    def _alias_events(
        self, node: Node, position: int, pointer: object, aliases: AliasState
    ) -> list[Event]:
        """Weak updates of what a storage pointer may point to, on a write through it"""
        targets = self._pointer_targets(pointer, aliases)
        self._store_aliases[(node, position)] = targets
        return [("weak", target, position) for target in sorted(targets, key=self._rank)]

    def _rank(self, family: Family) -> int:
        self._register(family)
        return self._order[family]

    def _compute_events(self) -> None:
        graph = self._graph
        alias_in: dict[Node, AliasState] = {}
        alias_out: dict[Node, AliasState] = {}
        worklist = deque(graph.order)
        queued = set(worklist)
        while worklist:
            node = worklist.popleft()
            queued.discard(node)
            preds = [alias_out[p] for p in graph.preds[node] if p in alias_out]
            state = self._merge_aliases([self._initial_aliases(node), *preds])
            alias_in[node] = state
            out = dict(state)
            self._declaration_transfer(node, out)
            for ir in node.irs:
                self._alias_transfer(ir, out)
            if alias_out.get(node) != out:
                alias_out[node] = out
                _enqueue(worklist, queued, graph.succs[node])
        for node in graph.order:
            self._events[node] = self._node_events(node, dict(alias_in[node]))

    # endregion
    # region Liveness and placement of the block parameters

    def _local_liveness(self, node: Node) -> tuple[set[Family], set[Family]]:
        """Families read before any write in node, and families written in node"""
        upward: set[Family] = set()
        killed: set[Family] = set()
        for kind, family, _ in self._events[node]:
            if kind in ("use", "weak") and family not in killed:
                upward.add(family)
            elif kind in ("kill", "decl"):
                killed.add(family)
        return upward, killed

    def _compute_liveness(self) -> None:
        graph = self._graph
        upward: dict[Node, set[Family]] = {}
        killed: dict[Node, set[Family]] = {}
        for node in graph.order:
            upward[node], killed[node] = self._local_liveness(node)
        live_out: dict[Node, set[Family]] = {}
        # The state a function may write is its result: live where the function ends
        exit_live: set[Family] = set(self._known_writes())
        self._live_in = {node: set(upward[node]) for node in graph.order}
        worklist = deque(reversed(graph.order))
        queued = set(worklist)
        while worklist:
            node = worklist.popleft()
            queued.discard(node)
            out: set[Family] = set() if graph.succs[node] else set(exit_live)
            for son in graph.succs[node]:
                out |= self._live_in[son]
            live_out[node] = out
            live = upward[node] | (out - killed[node])
            if live != self._live_in[node]:
                self._live_in[node] = live
                _enqueue(worklist, queued, graph.preds[node])
        for node in graph.order:
            self._record_live_after_calls(node, set(live_out[node]))

    def _record_live_after_calls(self, node: Node, live: set[Family]) -> None:
        for kind, family, position in reversed(self._events[node]):
            if kind == "call":
                writes = self._writes(self._call_targets[(node, position)])
                self._live_after_call[(node, position)] = {
                    f for f in live if isinstance(f, str) and f in writes
                }
            elif kind in ("kill", "decl"):
                live.discard(family)
            elif kind in ("use", "weak"):
                live.add(family)

    def _definition_sites(self) -> dict[Family, set[Node]]:
        sites: dict[Family, set[Node]] = {}
        for node, events in self._events.items():
            for kind, family, position in events:
                if kind == "call":
                    for state in self._live_after_call[(node, position)]:
                        sites.setdefault(state, set()).add(node)
                elif kind in ("kill", "weak", "decl"):
                    sites.setdefault(family, set()).add(node)
        for node in self._graph.nodes:
            if node.type is NodeType.TRY:
                self._add_catch_definition_sites(node, sites)
        return sites

    def _add_catch_definition_sites(self, node: Node, sites: dict[Family, set[Node]]) -> None:
        """The catch clauses of a TRY node define the state its try call defines (old versions)"""
        call = try_call(node)
        position = next(i for i, ir in enumerate(node.irs) if ir is call)
        for state in self._live_after_call.get((node, position), set()):
            for catch in node.sons_try_catch:
                sites.setdefault(state, set()).add(catch)

    def _place_parameters(self) -> None:
        frontier = self._graph.frontier
        for family, sites in self._definition_sites().items():
            placed: set[Node] = set()
            worklist = list(sites)
            while worklist:
                for join in frontier[worklist.pop()]:
                    if join in placed:
                        continue
                    if family not in self._live_in[join]:
                        continue
                    placed.add(join)
                    self._params[join].append(family)
                    if join not in sites:
                        worklist.append(join)
        for families in self._params.values():
            families.sort(key=self._rank)

    # endregion
    # region Renaming

    def _rename(self) -> None:
        locals_: dict[LocalKey, LocalIRVariable] = {}
        states: dict[str, StateIRVariable] = {}
        for family in self._seen:
            self._current(family, locals_, states)
        stack: list[
            tuple[Node, dict[LocalKey, LocalIRVariable], dict[str, StateIRVariable], Temporaries]
        ]
        stack = [(root, dict(locals_), dict(states), ({}, {})) for root in self._graph.roots]
        stack.reverse()
        while stack:
            node, locals_, states, temporaries = stack.pop()
            self._rename_node(node, locals_, states, temporaries)
            for child in reversed(self._graph.children[node]):
                child_states = self._states_on_edge(node, child, states)
                child_temporaries: Temporaries = ({}, {})
                if node.type is NodeType.TRY and child is node.son_try_success:
                    child_temporaries = self._try_temporaries[node]
                stack.append((child, dict(locals_), dict(child_states), child_temporaries))

    def _states_on_edge(
        self, node: Node, son: Node, states: dict[str, StateIRVariable]
    ) -> dict[str, StateIRVariable]:
        """State versions on the edge node -> son: before the try call on exceptional edges"""
        if node.type is NodeType.TRY and son in node.sons_try_catch:
            return self._before_try[node]
        return states

    def _rename_node(
        self,
        node: Node,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
        inherited: Temporaries,
    ) -> None:
        params = [self._new_version(family, locals_, states) for family in self._params[node]]
        if node is self._entry:
            if params:
                raise SlithIRError(f"the entry of {self._function.canonical_name} is a join")
            params = self._entry_params(locals_, states)
            # The callers' values are bound once every function has its SSA (Function.link_ssa)
            self._function.ssa_links = SSALinks(node, [[] for _ in params])
        node.set_ssa_block_params(params)
        self._reset_declared(node, locals_)
        self._rename_operations(node, locals_, states, inherited)
        if node.type is NodeType.PLACEHOLDER:
            placeholder = Placeholder()
            node.add_ssa_ir(placeholder)
            self._add_state_results(node, len(node.irs), placeholder, states)
        self._pass_jump_args(node, locals_, states)

    def _reset_declared(self, node: Node, locals_: dict[LocalKey, LocalIRVariable]) -> None:
        """A declaration without initial value resets the local to its zero value (version 0)"""
        for kind, family, _ in self._events.get(node, []):
            if kind == "decl" and not isinstance(family, str):
                initial = self._initial_version(family)
                assert isinstance(initial, LocalIRVariable)
                locals_[family] = initial

    def _rename_operations(
        self,
        node: Node,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
        inherited: Temporaries,
    ) -> None:
        temporaries: dict[int, TemporaryVariableSSA] = dict(inherited[0])
        references: dict[int, ReferenceVariableSSA] = {}
        tuples: dict[int, TupleVariableSSA] = dict(inherited[1])
        tried = try_call(node) if node.type is NodeType.TRY else None
        for position, ir in enumerate(node.irs):
            if ir is tried:
                self._before_try[node] = dict(states)
            new_ir = copy_ir(ir, SSAInstances(locals_, states, temporaries, references, tuples))
            new_ir.inherit_source(ir)
            self._define(node, position, new_ir, locals_, states)
            node.add_ssa_ir(new_ir)
            if may_modify_state(ir):
                self._add_state_results(node, position, new_ir, states)
        if tried is not None:
            self._try_temporaries[node] = (temporaries, tuples)

    def _pass_jump_args(
        self,
        node: Node,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> None:
        for son in self._graph.succs[node]:
            if self._params[son]:
                edge_states = dict(self._states_on_edge(node, son, states))
                args = [self._current(f, locals_, edge_states) for f in self._params[son]]
                node.set_ssa_jump_args(son, args)

    def _entry_params(
        self, locals_: dict[LocalKey, LocalIRVariable], states: dict[str, StateIRVariable]
    ) -> list[SSAVariable]:
        """The parameters of the function (version 0) and the state variables live at entry"""
        params: list[SSAVariable] = []
        for parameter in self._function.parameters:
            if parameter.name is None or parameter.name == "":
                continue
            params.append(self._current(local_key(parameter), locals_, states))
        live = self._live_in[self._entry]
        for name in self._states:
            if name in live:
                params.append(self._new_version(name, locals_, states))
        return params

    def _add_state_results(
        self,
        node: Node,
        position: int,
        operation: Operation,
        states: dict[str, StateIRVariable],
    ) -> None:
        """New versions of the state variables live after a call or a placeholder"""
        live = self._live_after_call[(node, position)]
        for name in self._states:
            if name not in live:
                continue
            before = self._current(name, {}, states)
            assert isinstance(before, StateIRVariable)
            after = self._new_version(name, {}, states)
            operation.add_ssa_result(SSAResult(ResultKind.STATE, after, before))

    def _define(
        self,
        node: Node,
        position: int,
        new_ir: Operation,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> None:
        if isinstance(new_ir, (Index, Member)):
            return
        lvalue = new_ir.lvalue
        if is_store(new_ir):
            assert isinstance(lvalue, ReferenceVariable)
            self._define_through_reference(node, position, new_ir, locals_, states)
            return
        if isinstance(new_ir, Length) or not isinstance(lvalue, (LocalIRVariable, StateIRVariable)):
            return
        family = self._family(lvalue)
        if family is None:
            return
        version = self._new_version(family, locals_, states)
        # A version has the class of the variable it renames, which the lvalue type admits
        cast("OperationWithLValue[Variable | None]", new_ir).lvalue = version
        targets = self._def_targets.get((node, position))
        if targets is not None and isinstance(version, LocalIRVariable):
            version.refers_to = {self._current(t, locals_, states) for t in targets}
        if deletes_through_pointer(new_ir):
            self._add_alias_results(node, position, new_ir, version, locals_, states)

    def _define_through_reference(
        self,
        node: Node,
        position: int,
        store: Operation,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> None:
        reference = store.lvalue
        assert isinstance(reference, ReferenceVariable)
        last = reference
        while isinstance(last.points_to, ReferenceVariable):
            last = last.points_to
        origin = last.points_to
        family = self._family(origin)
        if family is None or not isinstance(origin, (LocalIRVariable, StateIRVariable)):
            # A write through storage a call returned: what it may point to is updated
            if origin is None or (node, position) not in self._store_aliases:
                return
            assert isinstance(origin, (SlithIRVariable, TemporaryVariable))
            self._add_alias_results(node, position, store, origin, locals_, states)
            return
        # A call between the creation of the reference and the store may have defined a version
        previous = self._current(family, locals_, states)
        version = self._new_version(family, locals_, states)
        last.points_to = version
        store.add_ssa_result(SSAResult(ResultKind.WEAK, version, previous))
        # The store reads the variable it writes through (root.children[0] = root) after the
        # weak update, which copies the value
        _replace_reads(store, previous, version)
        if origin.is_storage_pointer:
            self._add_alias_results(node, position, store, version, locals_, states)

    def _add_alias_results(
        self,
        node: Node,
        position: int,
        store: Operation,
        pointer: IncomingValue,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> None:
        """New versions of what a storage pointer may point to, after a write through it"""
        for target in sorted(self._store_aliases.get((node, position), _EMPTY), key=self._rank):
            previous = self._current(target, locals_, states)
            updated = self._new_version(target, locals_, states)
            store.add_ssa_result(SSAResult(ResultKind.ALIAS, updated, previous, [pointer]))

    # endregion


def _pointed_variables(value: object, fallback: bool) -> set[PointerTarget]:
    """Storage locations a value assigned to a storage pointer refers to

    A storage pointer refers to what its source refers to; with fallback, a
    source pointer whose targets are unknown is used itself.
    """
    if isinstance(value, ReferenceVariable):
        value = value.points_to_origin
    if isinstance(value, LocalIRVariable) and value.is_storage:
        targets = pointer_targets(value)
        if targets:
            return set(targets)
        return {value} if fallback else set()
    if isinstance(value, Constant) or not isinstance(value, SlithIRVariable):
        # Constants, top level and Solidity variables are not storage locations; what a
        # temporary refers to is set where the pointer is defined (SSABuilder._def_targets)
        return set()
    if not is_reference_type(value.type):
        # A slot number (`p.slot := v` in assembly is `p = v`), not a storage location: the
        # pointer's targets are those of the slot (SSABuilder._def_targets)
        return set()
    return {value}


def _pointer_sources(ir: SSAStep, links: SSALinks) -> list[object] | None:
    if isinstance(ir, (BlockParameter, SSAResult)):
        return list(links.read(ir))
    if isinstance(ir, Assignment):
        return [ir.rvalue]
    if deletes_through_pointer(ir):
        assert isinstance(ir, Delete)
        return [ir.variable]
    return None


def _storage_pointer_definitions(
    nodes: list[Node], links: SSALinks
) -> list[tuple[LocalIRVariable, list[object]]]:
    definitions: list[tuple[LocalIRVariable, list[object]]] = []
    for node in nodes:
        for ir in ssa_sequence(node, links):
            if not isinstance(ir, (OperationWithLValue, BlockParameter, SSAResult)):
                continue
            lvalue = ir.lvalue
            sources = _pointer_sources(ir, links)
            if isinstance(lvalue, LocalIRVariable) and lvalue.is_storage and sources is not None:
                definitions.append((lvalue, sources))
    return definitions


def own_targets(targets: Iterable[PointerTarget], function: Function) -> set[PointerTarget]:
    """The targets a storage pointer of function can refer to: the locals of another function
    are left out.

    A caller passes its storage parameter, which refers to the caller's placeholder; that
    placeholder stands for storage the caller received, as the callee's own placeholder does.
    """
    return {t for t in targets if not isinstance(t, LocalIRVariable) or t.function is function}


def _replace_reads(ir: Operation, old: object, new: object) -> None:
    """Make the operands of ir read `new` where they read `old` (its lvalue is left)."""
    for name, value in ir.attributes():
        if name == "_lvalue":
            continue
        if value is old:
            setattr(ir, name, new)
        elif isinstance(value, list) and any(item is old for item in value):
            setattr(ir, name, [new if item is old else item for item in value])


def propagate_storage_references(nodes: list[Node], links: SSALinks, bound: bool = False) -> None:
    """Compute what storage pointer versions refer to, up to a fixpoint (loops): their
    refers_to while the SSA is built, their targets in the binding (SSALinks.pointers) once the
    callers are bound (bound)."""
    definitions = _storage_pointer_definitions(nodes, links)
    for fallback in (False, True):
        changed = True
        while changed:
            changed = False
            for lvalue, sources in definitions:
                current = links.refers_to(lvalue)
                if fallback and current:
                    continue
                pointed: set[PointerTarget] = set(current)
                for source in sources:
                    pointed |= own_targets(_pointed_variables(source, fallback), lvalue.function)
                if pointed != set(current):
                    if bound:
                        links.pointers[lvalue] = pointed
                    else:
                        lvalue.refers_to = pointed
                    changed = True
