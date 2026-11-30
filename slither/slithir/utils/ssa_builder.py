"""
SlithIR SSA construction with basic-block arguments.

Every CFG node is a block. A node where several definitions of a variable meet
declares a block parameter for it (Node.ssa_block_params) and each predecessor
passes one argument per parameter on its edge (Node.ssa_jump_args). The Phi
operations at the start of node.irs_ssa (BlockArgumentPhi) are a derived view
of these parameters, kept for the analyses written against phi nodes.

Construction follows Cytron et al.: parameters are placed on the iterated
dominance frontier of the definitions of each variable where the variable is
live (pruned SSA), then variables are renamed along the dominator tree. A state
variable is live where the function may read it: its value at the exit of the
function is storage, not an SSA use. On structured (reducible) control flow this
places the same parameters as Braun et al. 2013 with trivial phi removal.

Definitions taken into account:
- direct writes (strong updates);
- writes through a reference (x[i] = v, s.f = v, delete x[i]): a weak update of
  the variable the reference points to, and of every state variable (or
  storage parameter) a storage pointer may alias at that point. The aliases are
  tracked flow-sensitively per root here, on top of the storage the IR's
  temporaries, tuples and callees' returns may refer to
  (slither.analyses.storage_pointer.pre_ssa, which runs before SSA); the precise
  points-to analysis for clients runs on the SSA form afterwards;
- calls that may modify state variables, and the placeholder of a modifier
  (PhiCallback, refined by fix_phi). A call never changes a constant, nor an
  immutable outside a constructor (base constructors) or a modifier (which may
  modify a constructor);
- declarations without initial value, which reset a local to its zero value
  (version 0).

Try/catch: the success clause (CATCH_NORMAL) reads the temporaries of the try
call, so it shares the SSA temporaries of its TRY node. The catch clauses
(CATCH_ERROR) are entered when the try call reverts: on these exceptional edges
the state variables keep the versions they had before the try call, so a catch
clause counts as a definition of the state variables the try call defines.
"""

from collections import deque
from collections.abc import Callable, Iterable

from slither.core.cfg.node import Node, NodeType
from slither.utils.utils import unroll
from slither.core.dominators.utils import compute_dominance, reverse_postorder
from slither.core.cfg.scope import Scope
from slither.core.declarations.function import Function
from slither.core.declarations.modifier import Modifier
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import (
    Assignment,
    BlockArgumentPhi,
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
    Phi,
    PhiCallback,
    SolidityCall,
)
from slither.slithir.operations.phi_callback import StateChange
from slither.analyses.storage_pointer.pre_ssa import ANY_TARGET, Target, pre_ssa_targets
from slither.analyses.storage_pointer.propagation import is_reference_type
from slither.slithir.operations.phi import PhiRValue
from slither.slithir.utils.ssa import SSAInstances, copy_ir, local_key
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
    base = variable.non_ssa_version if isinstance(variable, LocalIRVariable) else variable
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
    major, minor = (int(part) for part in unit.solc_version.split(".")[:2])
    return (major, minor) >= (0, 5)


def is_store(ir: Operation) -> bool:
    """True if ir writes through a reference (x[i] = v, s.f = v, delete x[i], ...)"""
    if not isinstance(ir, OperationWithLValue) or isinstance(ir, (Index, Member, Length)):
        return False
    lvalue = ir.lvalue
    return isinstance(lvalue, ReferenceVariable) and lvalue.points_to is not None


def deletes_through_pointer(ir: Operation) -> bool:
    """True if ir is delete p.f (or delete p[i]) with p a storage pointer: it changes p's pointee

    The IR defines a version of the pointer p, which keeps pointing to the same storage.
    """
    if not isinstance(ir, Delete):
        return False
    lvalue = ir.lvalue
    return isinstance(lvalue, LocalVariable) and lvalue.is_storage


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
    """Operations after which state variables are given a new version (PhiCallback): calls,
    and assembly writing raw storage or calling (`sstore(x.slot, v)` is lowered to `x := v`)"""
    if isinstance(ir, LibraryCall):
        return False
    if isinstance(ir, SolidityCall):
        return ir.function.name in STATE_CHANGING_BUILTINS
    return isinstance(ir, (InternalCall, HighLevelCall, InternalDynamicCall, LowLevelCall))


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
    ) -> None:
        assert function.entry_point is not None
        self._function = function
        self._entry: Node = function.entry_point
        # Latest version of each state variable, shared by all the functions of a contract
        self._all_state = all_state_variables_instances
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
        self._params: dict[Node, list[Family]] = {node: [] for node in self._graph.nodes}
        # For each TRY node: the state versions before the try call, and its temporaries
        self._before_try: dict[Node, dict[str, StateIRVariable]] = {}
        self._try_temporaries: dict[Node, Temporaries] = {}

    def _states_calls_may_define(self) -> set[str]:
        function = self._function
        immutables_may_change = function.is_constructor or isinstance(function, Modifier)
        return {
            name
            for name, variable in self._all_state.items()
            if not variable.is_constant and (immutables_may_change or not variable.is_immutable)
        }

    def run(self) -> None:
        self._create_initial_versions()
        self._compute_events()
        self._compute_liveness()
        self._place_parameters()
        self._rename()
        propagate_storage_references(self._graph.nodes)

    # region Families and versions

    def _register(self, family: Family) -> None:
        if family not in self._order:
            self._order[family] = len(self._order)

    def _family(self, variable: object) -> Family | None:
        if isinstance(variable, ReferenceVariable):
            variable = variable.points_to_origin
        if isinstance(variable, StateVariable):
            name = variable.canonical_name
            if name not in self._all_state:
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
                placeholder.set_location("reference_to_storage")
                ssa.refers_to = {placeholder}
                self._initial[storage_key(variable)] = placeholder
                self._register(storage_key(variable))
        for name in self._all_state:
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
            elif isinstance(target, str) and target in self._all_state:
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
        if not isinstance(ir, OperationWithLValue) or is_store(ir):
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
            and not any(
                isinstance(ir, OperationWithLValue) and ir.lvalue is declared for ir in node.irs
            )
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
            and not any(
                isinstance(ir, OperationWithLValue) and ir.lvalue is declared for ir in node.irs
            )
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
            self._alias_transfer(ir, aliases, (node, position))
        if node.type is NodeType.PLACEHOLDER:
            # The body of the modified function runs here and may write any state variable
            events.append(("call", "", len(node.irs)))
        return events

    def _definition_events(
        self, node: Node, position: int, ir: Operation, aliases: AliasState
    ) -> list[Event]:
        if not isinstance(ir, OperationWithLValue) or isinstance(ir, (Index, Member, Length)):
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
        self._live_in = {node: set(upward[node]) for node in graph.order}
        worklist = deque(reversed(graph.order))
        queued = set(worklist)
        while worklist:
            node = worklist.popleft()
            queued.discard(node)
            out: set[Family] = set()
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
                self._live_after_call[(node, position)] = {
                    f for f in live if isinstance(f, str) and f in self._call_defined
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
        if node is self._entry:
            self._add_entry_phis(locals_, states)
        params = [self._new_version(family, locals_, states) for family in self._params[node]]
        node.set_ssa_block_params(params)
        for param in params:
            node.add_ssa_ir(BlockArgumentPhi(param, node))
        self._reset_declared(node, locals_)
        self._rename_operations(node, locals_, states, inherited)
        if node.type is NodeType.PLACEHOLDER:
            self._add_call_phis(node, len(node.irs), None, states)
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
            if ir.expression is not None:
                new_ir.set_expression(ir.expression)
            before, after = self._define(node, position, new_ir, locals_, states)
            for operation in [*before, new_ir, *after]:
                node.add_ssa_ir(operation)
            if may_modify_state(ir):
                assert isinstance(
                    new_ir,
                    (InternalCall, HighLevelCall, InternalDynamicCall, LowLevelCall, SolidityCall),
                )
                self._add_call_phis(node, position, new_ir, states)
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

    def _add_entry_phis(
        self, locals_: dict[LocalKey, LocalIRVariable], states: dict[str, StateIRVariable]
    ) -> None:
        for parameter in self._function.parameters:
            if parameter.name is None or parameter.name == "":
                continue
            version = self._new_version(local_key(parameter), locals_, states)
            initial = self._initial_version(local_key(parameter))
            if isinstance(version, LocalIRVariable) and isinstance(initial, LocalIRVariable):
                version.refers_to = set(initial.refers_to)
            self._entry.add_ssa_ir(Phi(version, set()))
        live = self._live_in[self._entry]
        for name in self._all_state:
            if name in live:
                self._entry.add_ssa_ir(Phi(self._new_version(name, locals_, states), set()))

    def _add_call_phis(
        self,
        node: Node,
        position: int,
        call: StateChange | None,
        states: dict[str, StateIRVariable],
    ) -> None:
        live = self._live_after_call[(node, position)]
        for name in self._all_state:
            if name not in live:
                continue
            before = self._current(name, {}, states)
            assert isinstance(before, StateIRVariable)
            after = self._new_version(name, {}, states)
            assert isinstance(after, StateIRVariable)
            node.add_ssa_ir(PhiCallback(after, {node}, call, before))

    def _define(
        self,
        node: Node,
        position: int,
        new_ir: Operation,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> tuple[list[Operation], list[Operation]]:
        if not isinstance(new_ir, OperationWithLValue) or isinstance(new_ir, (Index, Member)):
            return [], []
        lvalue = new_ir.lvalue
        if is_store(new_ir):
            assert isinstance(lvalue, ReferenceVariable)
            return self._define_through_reference(node, position, new_ir, locals_, states)
        if isinstance(new_ir, Length) or not isinstance(lvalue, (LocalIRVariable, StateIRVariable)):
            return [], []
        family = self._family(lvalue)
        if family is None:
            return [], []
        version = self._new_version(family, locals_, states)
        new_ir.lvalue = version
        targets = self._def_targets.get((node, position))
        if targets is not None and isinstance(version, LocalIRVariable):
            version.refers_to = {self._current(t, locals_, states) for t in targets}
        if deletes_through_pointer(new_ir):
            return [], self._alias_phis(node, position, version, locals_, states)
        return [], []

    def _define_through_reference(
        self,
        node: Node,
        position: int,
        store: OperationWithLValue,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> tuple[list[Operation], list[Operation]]:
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
                return [], []
            assert isinstance(origin, (SlithIRVariable, TemporaryVariable))
            return [], self._alias_phis(node, position, origin, locals_, states)
        # A call between the creation of the reference and the store may have defined a version
        previous = self._current(family, locals_, states)
        version = self._new_version(family, locals_, states)
        last.points_to = version
        before: list[Operation] = [_phi(version, node, [previous])]
        # The store reads the variable it writes through (root.children[0] = root) after the
        # phi, which copies the value
        _replace_reads(store, previous, version)
        if isinstance(origin, LocalIRVariable) and origin.is_storage:
            return before, self._alias_phis(node, position, version, locals_, states)
        return before, []

    def _alias_phis(
        self,
        node: Node,
        position: int,
        pointer: PhiRValue,
        locals_: dict[LocalKey, LocalIRVariable],
        states: dict[str, StateIRVariable],
    ) -> list[Operation]:
        """New versions of what a storage pointer may point to, after a write through it"""
        phis: list[Operation] = []
        for target in sorted(self._store_aliases.get((node, position), _EMPTY), key=self._rank):
            previous = self._current(target, locals_, states)
            updated = self._new_version(target, locals_, states)
            phis.append(_phi(updated, node, [previous, pointer]))
        return phis

    # endregion


def _phi(lvalue: SSAVariable, node: Node, rvalues: list[PhiRValue]) -> Phi:
    phi = Phi(lvalue, {node})
    phi.rvalues = rvalues
    return phi


def _pointed_variables(value: object, fallback: bool) -> set[PointerTarget]:
    """Storage locations a value assigned to a storage pointer refers to

    A storage pointer refers to what its source refers to; with fallback, a
    source pointer whose targets are unknown is used itself.
    """
    if isinstance(value, ReferenceVariable):
        value = value.points_to_origin
    if isinstance(value, LocalIRVariable) and value.is_storage:
        if value.refers_to:
            return set(value.refers_to)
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


def _pointer_sources(ir: Operation) -> list[object] | None:
    if isinstance(ir, Phi) and not isinstance(ir, PhiCallback):
        return list(ir.rvalues)
    if isinstance(ir, Assignment):
        return [ir.rvalue]
    if deletes_through_pointer(ir):
        assert isinstance(ir, Delete)
        return [ir.variable]
    return None


def _storage_pointer_definitions(nodes: list[Node]) -> list[tuple[LocalIRVariable, list[object]]]:
    definitions: list[tuple[LocalIRVariable, list[object]]] = []
    for node in nodes:
        for ir in node.irs_ssa:
            if not isinstance(ir, OperationWithLValue):
                continue
            lvalue = ir.lvalue
            sources = _pointer_sources(ir)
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
    for name, value in vars(ir).items():
        if name == "_lvalue":
            continue
        if value is old:
            setattr(ir, name, new)
        elif isinstance(value, list) and any(item is old for item in value):
            setattr(ir, name, [new if item is old else item for item in value])


def propagate_storage_references(nodes: list[Node]) -> None:
    """Compute refers_to of storage pointer versions, up to a fixpoint (loops)"""
    definitions = _storage_pointer_definitions(nodes)
    for fallback in (False, True):
        changed = True
        while changed:
            changed = False
            for lvalue, sources in definitions:
                if fallback and lvalue.refers_to:
                    continue
                pointed: set[PointerTarget] = set(lvalue.refers_to)
                for source in sources:
                    pointed |= own_targets(_pointed_variables(source, fallback), lvalue.function)
                if pointed != set(lvalue.refers_to):
                    lvalue.refers_to = pointed
                    changed = True


def shift_versions_down(nodes: list[Node], removed: LocalIRVariable) -> None:
    """Renumber the versions of a local after its version 1 was merged into version 0"""
    shifted: set[int] = set()
    for node in nodes:
        for ir in node.irs_ssa:
            if not isinstance(ir, OperationWithLValue):
                continue
            lvalue = ir.lvalue
            if (
                isinstance(lvalue, LocalIRVariable)
                and lvalue is not removed
                and local_key(lvalue) == local_key(removed)
                and lvalue.index > 1
                and id(lvalue) not in shifted
            ):
                shifted.add(id(lvalue))
                lvalue.index -= 1
