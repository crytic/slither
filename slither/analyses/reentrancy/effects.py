"""Compositional storage-effect analysis of functions.

Every function is analyzed from an empty EffectState with its arguments bound
to symbolic values; its exit state is its summary. Summaries are computed and
memoized by the shared interprocedural engine (slither.analyses.dataflow.interproc),
whose calling context carries an EffectEntry: who runs the function (Frame), the
argument values, the storage pointers, the constant storage facts that hold at
entry, and what the binding's nodes access through the storage its callers pass
(slither.analyses.reentrancy.pointer_accesses). Internal calls, library calls,
calls to this and modifier bodies are appended to the caller's state, so the order
of storage accesses and external calls inside callees is kept. Branches whose
condition is constant under the storage facts are pruned, so a function reentered
while a lock is held is seen to revert.
"""

from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.analyses.access_path import (
    ANY_PATH,
    FRESH,
    LENGTH,
    TOP,
    AccessPath,
    Const,
    Element,
    Field,
    GhostRoot,
    Hashed,
    Root,
    SlotRoot,
    StateRoot,
    Step,
    Sym,
    Top,
    CALLER,
    OTHER_CALLER,
    state_path,
)
from slither.analyses.dataflow.interproc import CallContext, SummaryEngine
from slither.analyses.binding_classes import BINDING_CLASSES, targets
from slither.analyses.reentrancy.call_graph import call_graph_components
from slither.analyses.reentrancy.framework import ForwardAnalysis, solve
from slither.analyses.reentrancy.origins import Origins
from slither.analyses.reentrancy.pointer_accesses import (
    NO_POINTER_ACCESSES,
    NodeAccesses,
    NodeKey,
    PointerAccesses,
    node_key,
    pointer_accesses,
    run_nodes,
)
from slither.analyses.reentrancy.relative import RelativeUpdates, relative_kind, relative_updates
from slither.analyses.reentrancy.state import (
    Access,
    BranchFact,
    AccessKind,
    CallFlags,
    EffectState,
    EventAccess,
    Fact,
    Facts,
    kill_facts,
    remote_path,
)
from slither.analyses.reentrancy.values import (
    BALANCE,
    STORED_LENGTH,
    THIS,
    CallSuccess,
    Derived,
    Stored,
    SymValue,
    TokenMove,
    PASSED,
    CallSiteId,
    Unchanged,
    constant_value,
    fixed_address,
    fold_binary,
    inverse_dependencies,
    is_fixed,
    key_of,
    literal_value,
    loads,
    negate,
    passed,
    solidity_variable_value,
    storage_dependencies,
    token_balance,
)
from slither.analyses.storage_pointer.propagation import is_storage_pointer
from slither.core.cfg.node import Node, NodeType
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.binding import Call as BoundCall, call_of
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function, FunctionLanguage
from slither.core.declarations.modifier import Modifier
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.utils.function import get_function_id
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Call,
    Condition,
    Delete,
    EventCall,
    HighLevelCall,
    Index,
    InternalCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    NewContract,
    Operation,
    OperationWithLValue,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    UnaryType,
    Unpack,
)
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.reference import ReferenceVariable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

_GAS_STIPEND = 2300
# Summaries computed at once (calls and modifier bodies nested in each other); deeper
# calls get the conservative summary
_MAX_SUMMARY_DEPTH = 32

Placeholder = Callable[[EffectState], None]
# The cut set of a function outside any recursive cycle
_NO_CUT: frozenset[Function] = frozenset()


def _is_gas_capped(ir: Call) -> bool:
    gas = ir.call_gas if isinstance(ir, (LowLevelCall, HighLevelCall)) else None
    return isinstance(gas, Constant) and isinstance(gas.value, int) and gas.value <= _GAS_STIPEND


# Yul calls that can run another contract's code and change state, with the position of
# their value argument (None: delegatecall sends none). staticcall cannot change state, as
# the view calls of Solidity
_YUL_CALLS: dict[str, int | None] = {
    "call(uint256,uint256,uint256,uint256,uint256,uint256,uint256)": 2,
    "callcode(uint256,uint256,uint256,uint256,uint256,uint256,uint256)": 2,
    "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)": None,
}


def is_yul_call(ir: Operation) -> bool:
    return isinstance(ir, SolidityCall) and ir.function.name in _YUL_CALLS


def yul_call_value(ir: SolidityCall) -> object | None:
    """The value argument of a Yul call, None for a delegatecall."""
    position = _YUL_CALLS.get(ir.function.name)
    return None if position is None else ir.arguments[position]


def _yul_call_flags(ir: SolidityCall) -> CallFlags | None:
    if ir.function.name not in _YUL_CALLS:
        return None
    value = yul_call_value(ir)
    sends_eth = value is not None and not (isinstance(value, Constant) and value.value == 0)
    gas = ir.arguments[0]
    if isinstance(gas, Constant) and isinstance(gas.value, int) and gas.value <= _GAS_STIPEND:
        return CallFlags(callback=False, limited_gas=True, sends_eth=sends_eth)
    return CallFlags(callback=True, limited_gas=False, sends_eth=sends_eth)


def classify_call(ir: Operation) -> CallFlags | None:
    """Flags of an external call, or None if the operation cannot leave the contract."""
    if isinstance(ir, SolidityCall):
        return _yul_call_flags(ir)
    if isinstance(ir, (InternalCall, LibraryCall, EventCall)):
        return None
    if not isinstance(ir, (HighLevelCall, LowLevelCall, NewContract, Transfer, Send)):
        return None
    sends_eth = ir.can_send_eth()
    if isinstance(ir, (Transfer, Send)):
        return CallFlags(callback=False, limited_gas=True, sends_eth=sends_eth)
    reenter = ir.can_reenter()
    if reenter and _is_gas_capped(ir):
        return CallFlags(callback=False, limited_gas=True, sends_eth=sends_eth)
    if reenter or sends_eth:
        return CallFlags(callback=reenter, limited_gas=False, sends_eth=sends_eth)
    return None


@dataclass(frozen=True)
class Frame:
    """Who runs the analyzed code.

    principal is the symbol standing for msg.sender; prefix names the symbols of the
    entry point's parameters, so two frames never share them, and is empty only for the
    analyzed transaction (other frames are an attacker's or another user's).
    """

    principal: Sym
    prefix: str = ""

    @property
    def is_attacker(self) -> bool:
        return self.prefix != ""


OUTER = Frame(CALLER)
# Any account but a privileged one
_ANYONE = Frame(OTHER_CALLER, "anyone:")
# The code of another contract called by this one: msg.sender is this contract
REMOTE = Frame(THIS, "remote:")


@dataclass(frozen=True)
class EffectEntry:
    """The entry abstraction of a summary (CallContext.entry of the shared engine).

    stage is the number of modifiers of the function already entered; values and refs
    give, per parameter, its symbolic value or, for a storage pointer, the paths it may
    refer to; facts are the constant storage facts that hold at entry. cut are the
    functions of the function's recursive cycle whose summaries are being computed when it
    is called: its calls to them get the conservative summary, so the summary is a function
    of the entry alone, whichever caller asked for it first. pointers are what the nodes the
    binding runs access through storage pointers in its contract: the bindings sharing a
    body differ there (slither.analyses.reentrancy.pointer_accesses).
    """

    frame: Frame
    values: tuple[SymValue | None, ...]
    refs: tuple[frozenset[AccessPath] | None, ...]
    facts: frozenset[tuple[AccessPath, Fact]]
    stage: int = 0
    cut: frozenset[Function] = frozenset()
    pointers: PointerAccesses = NO_POINTER_ACCESSES

    def context(self) -> CallContext:
        return CallContext(entry=self)


@dataclass
class _CodeFacts:
    """What the summaries derive from the code alone, whichever variables they assume
    trusted: the instances deciding trust (see EffectSummaries.is_trusted) share it."""

    relative: dict[tuple[Function, Node], RelativeUpdates] = field(default_factory=dict)
    components: dict["SlitherCompilationUnit", dict[Function, frozenset[Function]]] = field(
        default_factory=dict
    )
    origins: dict["SlitherCompilationUnit", Origins] = field(default_factory=dict)
    restored: dict[StateVariable, bool] = field(default_factory=dict)
    fixed: dict[StateVariable, Hashable | None] = field(default_factory=dict)
    applied: dict["SlitherCompilationUnit", frozenset[str]] = field(default_factory=dict)
    constants: dict[StateVariable, SymValue] = field(default_factory=dict)
    pointers: dict[Function, PointerAccesses] = field(default_factory=dict)
    node_accesses: dict[tuple[Function, Node], NodeAccesses] = field(default_factory=dict)
    run_keys: dict[Function, frozenset[NodeKey]] = field(default_factory=dict)
    restricted: dict[tuple[PointerAccesses, Function], PointerAccesses] = field(
        default_factory=dict
    )
    # One object per table: entries holding the same table then compare by identity
    interned: dict[frozenset[tuple[NodeKey, NodeAccesses]], PointerAccesses] = field(
        default_factory=dict
    )


class EffectSummaries:
    """Effect summaries of functions, computed by the shared interprocedural engine.

    The engine's fixpoint iteration of recursive cycles is not used: the effect domain
    has no finite height under recursion, since each unrolling prefixes the callee's
    call-site ids and access chains with the recursive call once more, so the iterates
    never become equal, and joining with the conservative summary is no fixpoint either
    (appending it to the caller prefixes it again). A call to a function whose summary
    the engine is computing, in any context, therefore gets conservative_summary, an
    over-approximation of every execution of the function, and the engine never re-enters
    an active context (bottom_summary, which the engine would use for such a re-entry,
    returns the same conservative summary).

    Contexts carry no call string: the entry abstraction is the whole calling context, so
    two call sites with the same entry share one summary, and their number is not bounded
    by the engine's max_contexts (a bound would fall back to the general context, which
    this analysis has no meaning for: it needs the frame and the entry facts).
    """

    def __init__(self, code: "_CodeFacts | None" = None) -> None:
        self.engine: SummaryEngine[EffectState] = SummaryEngine(self, k=0)
        self._trusted: dict[StateVariable, bool] = {}
        self._code = code if code is not None else _CodeFacts()
        self._relative = self._code.relative
        self._components = self._code.components
        self._origins = self._code.origins
        self._restored = self._code.restored
        self._fixed = self._code.fixed
        self._applied = self._code.applied

    # region InterproceduralAnalysis

    def bottom_summary(self, function: Function, context: CallContext) -> EffectState:
        entry = context.entry
        if not isinstance(entry, EffectEntry):
            return conservative_summary(function, {}, NO_POINTER_ACCESSES)
        return conservative_summary(function, dict(entry.facts), entry.pointers)

    def join_summaries(self, left: EffectState, right: EffectState, widen: bool) -> EffectState:
        joined = left.copy()
        joined.join(right)
        return joined

    def summarize(
        self, engine: SummaryEngine[EffectState], function: Function, context: CallContext
    ) -> EffectState:
        entry = context.entry
        if not isinstance(entry, EffectEntry):
            raise ValueError(f"{function.canonical_name}: effect summaries need an EffectEntry")
        return self._compute(function, entry).as_summary()

    # endregion
    # region Summaries

    def entry_summary(self, function: Function, facts: Facts, frame: Frame = OUTER) -> EffectState:
        """Effects of function called as an entry point, its parameters unknown symbols."""
        values: list[SymValue | None] = []
        refs: list[frozenset[AccessPath] | None] = []
        for parameter in function.parameters:
            storage = is_storage_pointer(parameter)
            symbol = Sym(f"{frame.prefix}{function.name}.{parameter.name}")
            values.append(None if storage else symbol)
            refs.append(frozenset({ANY_PATH}) if storage else None)
        pointers = self.pointer_accesses(function)
        function = self.representative(function)
        entry = EffectEntry(
            frame,
            tuple(values),
            tuple(refs),
            frozenset(facts.items()),
            cut=self._active_in_cycle(function),
            pointers=pointers,
        )
        return self.engine.summary(function, entry.context())

    def call_summary(self, function: Function, entry: EffectEntry) -> EffectState:
        """The summary of a call to function from a binding whose accesses through storage
        pointers are entry.pointers."""
        function = self.representative(function)
        pointers = self._callee_accesses(entry.pointers, function)
        if self._cut(function):
            return conservative_summary(function, dict(entry.facts), pointers)
        entry = replace(entry, cut=self._active_in_cycle(function), pointers=pointers)
        return self.engine.summary(function, entry.context())

    def remote_summary(self, function: Function) -> EffectState:
        """Effects of a function of another contract, called by this one."""
        if self._cut(self.representative(function)):
            return conservative_summary(
                self.representative(function), {}, self.pointer_accesses(function)
            )
        return self.entry_summary(function, {}, REMOTE)

    def release(self) -> None:
        """Free the summaries. The engine refers back to this object: dropping the engine
        itself, not only this object, frees them without waiting for a cycle collection."""
        self.engine = SummaryEngine(self, k=0)
        self._relative.clear()

    def representative(self, function: Function) -> Function:
        """The function summarized for function's class of bindings: every binding with the
        same declaration and dispatch resolutions has the same summary
        (slither.analyses.binding_classes)."""
        return function.compilation_unit.analyses.get(BINDING_CLASSES).body(function)

    def pointer_accesses(self, function: Function) -> PointerAccesses:
        """What the nodes binding function runs (itself and the code it runs through calls
        to this) access through storage pointers in its contract."""
        accesses = self._code.pointers.get(function)
        if accesses is None:
            accesses = pointer_accesses(_self_call_closure(function), self._code.node_accesses)
            accesses = self._code.interned.setdefault(accesses.accesses, accesses)
            self._code.pointers[function] = accesses
        return accesses

    def _callee_accesses(self, caller: PointerAccesses, callee: Function) -> PointerAccesses:
        """The caller's accesses at the nodes callee runs."""
        restricted = self._code.restricted.get((caller, callee))
        if restricted is None:
            keys = self._code.run_keys.get(callee)
            if keys is None:
                keys = frozenset(node_key(n) for _, n in run_nodes(_self_call_closure(callee)))
                self._code.run_keys[callee] = keys
            restricted = caller.restricted(keys)
            restricted = self._code.interned.setdefault(restricted.accesses, restricted)
            self._code.restricted[(caller, callee)] = restricted
        return restricted

    def _cut(self, function: Function) -> bool:
        """Whether a call to function gets the conservative summary: a recursive call (the
        entry's cut set keys the caller's summary on it), or one past the depth limit. A
        depth-limited summary depends on the root of the computation, and is not published
        beyond it (see SummaryEngine.depend_on)."""
        engine = self.engine
        if engine.active_depth(function) is not None:
            return True
        if engine.depth >= _MAX_SUMMARY_DEPTH:
            engine.depend_on(0)
            return True
        return False

    def _active_in_cycle(self, function: Function) -> frozenset[Function]:
        """The functions of function's recursive cycle whose summaries are being computed."""
        cycle = self._cycle(function)
        if not cycle:
            return _NO_CUT
        return frozenset(f for f in self.engine.active_functions() if f in cycle)

    def _cycle(self, function: Function) -> frozenset[Function]:
        unit = function.compilation_unit
        components = self._components.get(unit)
        if components is None:
            components = call_graph_components(unit)
            self._components[unit] = components
        cycle = components.get(function)
        if cycle is None:
            # Not a function of the unit's call graph: recursive only if it calls itself
            return frozenset({function}) if function in targets(function) else _NO_CUT
        return cycle

    # endregion

    def relative_updates(self, binding: Function, node: Node) -> RelativeUpdates:
        key = (binding, node)
        if key not in self._relative:
            self._relative[key] = relative_updates(binding, node)
        return self._relative[key]

    def is_trusted(self, variable: StateVariable) -> bool:
        """A variable no attacker can set: immutable, written only by constructors, or by
        entry points that only a privileged account (msg.sender == owner) completes.

        Deciding it evaluates the writers in a separate instance that assumes the variable
        trusted while it does (a greatest fixpoint: a table of owners only owners extend),
        so the summaries of this instance never depend on the assumption."""
        trusted = self._trusted.get(variable)
        if trusted is None:
            trusted = variable.is_immutable or variable.is_constant
            trusted = trusted or self.is_deployment_fixed(variable)
            if not trusted:
                assuming = EffectSummaries(self._code)
                assuming._trusted = {**self._trusted, variable: True}
                trusted = not assuming._set_by_anyone(variable)
            self._trusted[variable] = trusted
        return trusted

    def _set_by_anyone(self, variable: StateVariable) -> bool:
        path = state_path(variable)
        for contract in variable.contract.compilation_unit.contracts:
            if variable not in contract.state_variables:
                continue
            for function in contract.functions_entry_points:
                if (
                    function.is_constructor
                    or variable not in function.all_state_variables_written()
                ):
                    continue
                state = self.entry_summary(function, {}, _ANYONE)
                if state.reachable and any(
                    k.path.may_alias(path) for k in state.writes.access_keys
                ):
                    return True
        return False

    def constant_value(self, variable: StateVariable) -> SymValue:
        """The value of a constant (see literal_value), folded once."""
        constants = self._code.constants
        if variable not in constants:
            constants[variable] = literal_value(variable)
        return constants[variable]

    def is_deployment_fixed(self, variable: StateVariable) -> bool:
        return self.fixed_value(variable) is not None

    def fixed_value(self, variable: StateVariable) -> Hashable | None:
        """The value every write of the variable stores: the same constant, or what the
        same argument-free call to such a variable returns (Oraclize's resolver: `OAR =
        ...(0x1d3B..)`, then `oraclize = OraclizeI(OAR.getAddress())`). Whoever writes it,
        and in whatever order, it then holds that value.

        That a resolver at a fixed address returns the same address every time is assumed."""
        if variable not in self._fixed:
            self._fixed[variable] = None
            applied = self._applied_modifiers(variable.contract.compilation_unit)
            self._fixed[variable] = _deployment_value(variable, self.is_deployment_fixed, applied)
        return self._fixed[variable]

    def _applied_modifiers(self, unit: "SlitherCompilationUnit") -> frozenset[str]:
        """The modifiers the most derived contracts apply: an overridden one never runs."""
        applied = self._applied.get(unit)
        if applied is None:
            applied = frozenset(
                m.canonical_name
                for c in unit.contracts_derived
                for f in c.functions
                for m in f.modifiers
            )
            self._applied[unit] = applied
        return applied

    def is_restored_lock(self, variable: StateVariable) -> bool:
        """Only modifiers write the variable, and each restores the value it loaded first
        (`_locks = bitlocks; ...; _; bitlocks = _locks`): a bitmask lock, released after
        the body by every function holding it."""
        if variable not in self._restored:
            self._restored[variable] = _is_restored_lock(variable)
        return self._restored[variable]

    def created_instance(self, function: Function, value: object) -> Contract | None:
        """The contract value is an instance the codebase created, in function (see
        origins): a call to it runs that contract's code."""
        unit = function.compilation_unit
        origins = self._origins.get(unit)
        if origins is None:
            origins = Origins()
            self._origins[unit] = origins
        return origins.of_value(function, value)

    def is_storage_backed(self, variable: StateVariable) -> bool:
        """Constants are not storage, unless inline assembly stores to them (slot names)."""
        if variable.is_immutable:
            return False
        if not variable.is_constant:
            return True
        return variable in _written_constants(variable.contract.compilation_unit)

    def _compute(self, function: Function, entry: EffectEntry) -> EffectState:
        facts = dict(entry.facts)
        locks = compiler_locks(function) if entry.stage == 0 else []
        if not locks:
            return self._compute_modifiers(function, entry, facts)
        if any(facts.get(lock) == Const(True) for lock in locks):
            return EffectState()
        held = facts | {lock: Const(True) for lock in locks}
        result = self._compute_modifiers(function, entry, held).copy()
        result.facts.update({lock: Const(False) for lock in locks})
        return result

    def _compute_modifiers(
        self, function: Function, entry: EffectEntry, facts: Facts
    ) -> EffectState:
        modifiers = [
            m
            for m in function.modifiers_statements
            if function.modifier_of(m).entry_point is not None
        ]
        params = function.parameters
        env: dict[Variable, SymValue] = {
            p: v for p, v in zip(params, entry.values, strict=False) if v is not None
        }
        pointers: dict[Variable, frozenset[AccessPath]] = {
            p: r for p, r in zip(params, entry.refs, strict=False) if r is not None
        }
        if entry.stage >= len(modifiers):
            start = EffectState(reachable=True, facts=facts, env=env, refs=pointers)
            return self._run(function, function, entry.frame, start, None, entry.pointers)
        statement = modifiers[entry.stage]
        modifier = function.modifier_of(statement)
        modifier_env = self._modifier_bindings(modifier, statement.nodes, env, entry.frame)

        def placeholder(state: EffectState) -> None:
            body_entry = replace(entry, stage=entry.stage + 1, facts=frozenset(state.facts.items()))
            state.append(self.engine.summary(function, body_entry.context()), None)

        start = EffectState(reachable=True, facts=facts, env=modifier_env)
        return self._run(modifier, function, entry.frame, start, placeholder, entry.pointers)

    @staticmethod
    def _modifier_bindings(
        modifier: Function, nodes: list[Node], env: dict[Variable, SymValue], frame: Frame
    ) -> dict[Variable, SymValue]:
        calls = [ir for node in nodes for ir in node.irs_of(InternalCall)]
        if not calls:
            return {}
        bindings: dict[Variable, SymValue] = {}
        for parameter, argument in zip(modifier.parameters, calls[-1].arguments, strict=False):
            if isinstance(argument, Constant):
                bindings[parameter] = constant_value(argument)
            elif isinstance(argument, SolidityVariable):
                # ownerExists(msg.sender): the caller
                bindings[parameter] = solidity_variable_value(argument, frame.principal)
            else:
                bindings[parameter] = env.get(argument, TOP)
        return bindings

    def _run(
        self,
        cfg: Function,
        owner: Function,
        frame: Frame,
        start: EffectState,
        placeholder: Placeholder | None,
        pointers: PointerAccesses,
    ) -> EffectState:
        if cfg.entry_point is None:
            return EffectState(reachable=True, facts=dict(start.facts))
        analysis = EffectAnalysis(self, cfg, owner, frame, placeholder, pointers=pointers)
        post = solve(analysis, cfg, start)
        exit_state = EffectState()
        for node, state in post.items():
            if not node.sons and node.type is not NodeType.THROW:
                exit_state.join(state)
        return exit_state


def compiler_locks(function: Function) -> list[AccessPath]:
    """Locks the compiler adds: Vyper's @nonreentrant, a modifier without a body."""
    if function.function_language is not FunctionLanguage.Vyper:
        return []
    return [
        AccessPath(GhostRoot(f"<vyper {m.name}>"))
        for m in function.modifiers
        if m.name.startswith("nonreentrant") and m.entry_point is None
    ]


def _self_call_target(call: BoundCall) -> Function | None:
    """The function of a call to this contract's own code (`this.f()`), which runs no other
    contract's code; None for other calls."""
    ir = call.operation
    if not isinstance(ir, HighLevelCall):
        return None
    destination, target = ir.destination, call.target
    if not (isinstance(destination, SolidityVariable) and destination.name == "this"):
        return None
    if isinstance(target, Function) and target.entry_point is not None:
        return target
    return None


def _is_self_call(binding: Function, ir: Operation) -> bool:
    """Whether ir, run in binding, calls this contract's own code (`this.f()`)."""
    call = call_of(binding, ir)
    return call is not None and _self_call_target(call) is not None


def _self_call_closure(function: Function) -> list[Function]:
    """function and the functions it runs through calls to this, transitively."""
    functions: list[Function] = [function]
    for current in functions:
        for call in current.all_calls():
            target = _self_call_target(call)
            if target is not None and target not in functions:
                functions.append(target)
    return functions


def _written_constants(unit: "SlitherCompilationUnit") -> frozenset[StateVariable]:
    """Constants that inline assembly stores to (slot names), computed once per unit."""
    return unit.analyses.get(WRITTEN_CONSTANTS)


def _compute_written_constants(unit: "SlitherCompilationUnit") -> frozenset[StateVariable]:
    return frozenset(
        variable
        for function in unit.functions_and_modifiers
        for node in function.nodes
        for variable in node.state_variables_written
        if variable.is_constant
    )


# Constants that inline assembly stores to (slot names)
WRITTEN_CONSTANTS: Analysis[frozenset[StateVariable]] = Analysis(
    "written-constants", _compute_written_constants
)


def conservative_summary(
    function: Function, facts: Facts, pointers: PointerAccesses
) -> EffectState:
    """Summary of a recursive callee: every access may happen before and after every call.

    The code run through calls to this is part of the callee: those calls are not external.
    pointers are the accesses through storage pointers of the binding function stands for.
    """
    functions = _self_call_closure(function)
    nodes = [n for f in functions for n in f.all_nodes()]
    operations = [ir for f in functions for ir in f.all_slithir_operations()]
    self_calls = {
        id(call.operation)
        for f in functions
        for call in f.all_calls()
        if _self_call_target(call) is not None
    }
    reads = frozenset(
        Access(state_path(v), (n,), AccessKind.READ) for n in nodes for v in pointers.read(n)
    )
    writes = frozenset(
        Access(state_path(v), (n,), AccessKind.WRITE) for n in nodes for v in pointers.written(n)
    )
    state = EffectState(reachable=True, facts=dict(facts))
    for access in writes:
        state.facts = kill_facts(state.facts, access.path)
    events = frozenset(
        EventAccess(ir, (ir.node,)) for ir in operations if isinstance(ir, EventCall)
    )
    state.add_accesses(reads, frozenset())
    for ir in operations:
        if id(ir) in self_calls:
            continue
        flags = classify_call(ir)
        if flags is not None:
            state.add_call((ir,), flags, frozenset())
    state.add_accesses(reads | writes, events)
    state.returned = TOP
    return state


class EffectAnalysis(ForwardAnalysis[EffectState]):
    """The effects of the CFG of body (a binding: the function, or one of its modifiers) for
    owner, the function whose summary is computed."""

    def __init__(
        self,
        summaries: EffectSummaries,
        body: Function,
        owner: Function,
        frame: Frame,
        placeholder: Placeholder | None,
        *,
        pointers: PointerAccesses,
    ) -> None:
        self.summaries = summaries
        self.body = body
        self.owner = owner
        self.frame = frame
        self.placeholder = placeholder
        self.pointers = pointers

    def _transfer(self, node: Node, state: EffectState) -> "NodeTransfer":
        return NodeTransfer(
            self.summaries, self.frame, self.body, node, state, pointers=self.pointers
        )

    def bottom(self) -> EffectState:
        return EffectState()

    def transfer(self, node: Node, state: EffectState) -> None:
        if not state.reachable:
            return
        if node.type is NodeType.THROW:
            state.reachable = False
            return
        if node.type is NodeType.PLACEHOLDER and self.placeholder is not None:
            self.placeholder(state)
            return
        self._transfer(node, state).run()

    def successors(self, node: Node, post: EffectState) -> list[tuple[Node, EffectState]]:
        if not post.reachable:
            return []
        if node.type is NodeType.TRY:
            return _try_successors(node, post)
        son_true, son_false = node.son_true, node.son_false
        conditions = node.irs_of(Condition)
        if son_true is None or son_false is None or not conditions:
            return [(son, post) for son in node.sons]
        transfer = self._transfer(node, post)
        value = transfer.value(conditions[-1].value)
        successors = _branch_successors(son_true, son_false, value, post)
        compared = transfer.compared_slot(conditions[-1].value)
        if compared is None or len(successors) != 2:
            return successors
        return [(son, _with_branch(state, compared, son is son_true)) for son, state in successors]


def _with_branch(state: EffectState, compared: BranchFact, taken: bool) -> EffectState:
    """The state of a branch on `slot == constant` (or !=): it holds, or its negation."""
    path, constant, equal = compared
    branched = state.copy()
    branched.branch = state.branch | {(path, constant, equal is taken)}
    return branched


def _try_successors(node: Node, post: EffectState) -> list[tuple[Node, EffectState]]:
    success = node.son_try_success
    caught = [(son, _after_catch(node, post)) for son in node.sons_try_catch]
    return ([(success, post)] if success is not None else []) + caught


def _branch_successors(
    son_true: Node, son_false: Node, condition: SymValue, post: EffectState
) -> list[tuple[Node, EffectState]]:
    """Prune the branch a constant condition excludes; a failed call cannot reenter."""
    if condition == Const(True):
        return [(son_true, post)]
    if condition == Const(False):
        return [(son_false, post)]
    if isinstance(condition, CallSuccess):
        failed = post.copy()
        failed.active = frozenset(c for c in post.active if c[-1] is not condition.call)
        if condition.positive:
            return [(son_true, post), (son_false, failed)]
        return [(son_true, failed), (son_false, post)]
    return [(son_true, post), (son_false, post)]


class NodeTransfer:
    """Applies the operations of one node of binding to a state."""

    def __init__(
        self,
        summaries: EffectSummaries,
        frame: Frame,
        binding: Function,
        node: Node,
        state: EffectState,
        *,
        pointers: PointerAccesses,
    ) -> None:
        self.summaries = summaries
        self.frame = frame
        self.binding = binding
        self.node = node
        self.state = state
        self.pointers = pointers
        self.feeds_call = any(classify_call(ir) is not None for ir in node.irs)
        self.written_roots: set[Root] = set()

    def run(self) -> None:
        reads_before = self.state.reads
        for ir in self.node.irs:
            if not self.state.reachable:
                return
            self.operation(ir)
        self._missed_writes()
        if self.node.type not in (NodeType.IF, NodeType.IFLOOP):
            return
        for ir in self.node.irs_of(Condition):
            self.state.recheck(loads(self.value(ir.value)))
        if not _guards_revert(self.node):
            # A slot the transaction wrote since the last call holds what it wrote
            read = self.state.reads.paths_from(self.node, reads_before)
            self.state.conditions |= frozenset(read) - self.state.stores.keys()

    def _dependencies(self, ir: Operation) -> frozenset[AccessPath]:
        dependencies: frozenset[AccessPath] = frozenset()
        for variable in ir.read:
            dependencies |= storage_dependencies(self.value(variable))
            dependencies |= self.paths(variable) - self.state.stores.keys()
        return dependencies

    def compared_slot(self, condition: object) -> BranchFact | None:
        """(slot, constant, True) if condition is `slot == constant` with the slot loaded
        from storage (False for !=)."""
        binary = next(
            (ir for ir in self.node.irs_of(Binary) if ir.lvalue is condition),
            None,
        )
        if binary is None or binary.type not in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
            return None
        left, right = self.value(binary.variable_left), self.value(binary.variable_right)
        for loaded, constant in ((left, right), (right, left)):
            if isinstance(loaded, Stored) and isinstance(constant, Const):
                if loaded.path.is_precise:
                    return (loaded.path, constant, binary.type is BinaryType.EQUAL)
        return None

    def _load_ghost(self, path: AccessPath) -> Stored:
        access = Access(path, (self.node,), AccessKind.READ, self.feeds_call)
        self.state.add_accesses(frozenset({access}), frozenset())
        return Stored(path, frozenset(self.state.active))

    def _call_result(self, ir: Operation) -> SymValue:
        """What an argument-free call to an address no attacker sets returns is fixed by
        that contract (Oraclize's `oraclize.cbAddress()`): an attacker calling is not it."""
        if not isinstance(ir, HighLevelCall) or ir.arguments or isinstance(ir, LibraryCall):
            return TOP
        variable = _destination_variable(self.node, ir.destination)
        if variable is None or not self.summaries.is_trusted(variable):
            return TOP
        return fixed_address(f"{variable.canonical_name}.{ir.function_name}")

    def _pointer_paths(self, value: object) -> frozenset[AccessPath]:
        """What a storage pointer assigned value refers to: the storage value refers to, or
        the slot a number names (`assembly { $.slot := LOCATION }`, ERC-7201 namespaces)."""
        paths = self.paths(value)
        if paths:
            return paths
        slot = self.value(value)
        if isinstance(slot, Const) and type(slot.value) is int:
            return frozenset({AccessPath(SlotRoot(slot))})
        return frozenset({ANY_PATH})

    def _trusted_callee(self, ir: Operation) -> bool:
        """A call to an address no attacker sets (immutable, set in the constructor, or only
        by privileged accounts) does not call back: its views always, its state-changing
        functions unless the reentrancy_untrusted_fixed_callees option is set. Code the
        codebase created is analyzed instead (see _known_code_reenters), and a delegatecall
        runs its target's code here."""
        if self._trusted_view(ir):
            return True
        if self.node.function.compilation_unit.core.reentrancy_untrusted_fixed_callees:
            return False
        if isinstance(ir, SolidityCall):
            if not is_yul_call(ir) or yul_call_value(ir) is None:
                return False
        elif not isinstance(ir, (HighLevelCall, LowLevelCall)) or isinstance(ir, LibraryCall):
            return False
        elif isinstance(ir, LowLevelCall) and ir.function_name != "call":
            return False
        destination = _call_destination(ir)
        if self.summaries.created_instance(self.binding, destination) is not None:
            return False
        variable = _destination_variable(self.node, destination)
        if variable is not None:
            return self.summaries.is_trusted(variable)
        return self._fixed_destination(self.value(destination))

    def _fixed_destination(self, address: SymValue) -> bool:
        """An address passed down from a fixed one (a library's `token` parameter holding an
        immutable, or a load of a variable no attacker sets). A literal address is not, as a
        call to one is not trusted either."""
        if isinstance(address, Sym) and is_fixed(address):
            return True
        if not isinstance(address, Stored) or address.path.steps:
            return False
        root = address.path.root
        return isinstance(root, StateRoot) and self.summaries.is_trusted(root.variable)

    def _trusted_view(self, ir: Operation) -> bool:
        """A view function (constant before solc 0.5, compiled as a CALL) of an address no
        attacker sets: it does not call back (SAILFISH's owner-set targets)."""
        if not isinstance(ir, HighLevelCall) or ir.call_value is not None:
            return False
        target = ir.called_function
        getter = ir.called_getter is not None
        if not getter and not (target is not None and (target.view or target.pure)):
            return False
        variable = _destination_variable(self.node, ir.destination)
        return variable is not None and self.summaries.is_trusted(variable)

    def _known_code_reenters(self, ir: HighLevelCall) -> bool:
        """Whether the callee can reenter, if the destination is an instance this codebase
        created (it runs that contract's function): only through the calls it makes."""
        created = self.summaries.created_instance(self.binding, ir.destination)
        target = ir.called_function
        if created is None or isinstance(ir, LibraryCall):
            return True
        if ir.called_getter is not None:
            return False
        if not isinstance(target, Function):
            return True
        implementation = created.get_function_from_signature(target.solidity_signature)
        if implementation is None or implementation.entry_point is None:
            return True
        summary = self.summaries.remote_summary(implementation)
        return any(i.flags.callback or i.flags.limited_gas for i in summary.calls.values())

    def _consider(self, value: SymValue, written: frozenset[AccessPath] = frozenset()) -> None:
        """value decides what the caller receives (see EffectState.consideration)."""
        dependencies = storage_dependencies(value) - written
        if dependencies:
            self.state.consideration |= dependencies

    def _pays_fixed_recipient(self, ir: Operation) -> bool:
        """The recipient is a parameter or a constant: whoever sends the transaction, the
        same address is paid."""
        destination = _call_destination(ir)
        value = self.value(destination)
        if isinstance(value, Const):
            return True
        principal = self.frame.principal
        return isinstance(value, Sym) and value != principal and value not in (CALLER, THIS)

    def _delegates_to_this(self, ir: LowLevelCall) -> bool:
        return ir.function_name == "delegatecall" and self.value(ir.destination) == THIS

    def _feeding_loads(self, ir: Operation) -> None:
        """The loads made after earlier calls that the call's target, value or arguments
        are computed from are reads feeding the call, after those calls only, wherever the
        load was (a read in an earlier node feeds the call through a local variable)."""
        for variable in ir.read:
            for load in loads(self.value(variable)):
                after = self.state.active & load.epoch
                if after and PASSED not in load.epoch:
                    access = Access(load.path, (self.node,), AccessKind.READ, True)
                    self.state.add_read_after(access, after)

    def _missed_writes(self) -> None:
        """Writes the IR does not expose precisely (e.g. through assembly) hit the whole variable.

        Variables written through a storage parameter are those bound at any call site of the
        function; once the write through the parameter resolved to this call's argument, the
        other call sites' variables are not written here. What the node writes through storage
        pointers is the binding's (EffectEntry.pointers), not that of the body it runs.
        """
        accesses = self.pointers.of(self.node)
        through_parameters = accesses.through_parameters if self.written_roots else frozenset()
        for variable in self.pointers.written(self.node):
            if not self.summaries.is_storage_backed(variable) or variable in through_parameters:
                continue
            path = state_path(variable)
            if path.root not in self.written_roots:
                self.write(frozenset({path}), TOP, AccessKind.WRITE)

    # Values and locations

    def value(self, variable: object) -> SymValue:
        if isinstance(variable, Constant):
            return constant_value(variable)
        if isinstance(variable, SolidityVariable):
            if variable.name == "self.balance":
                return self._load_ghost(BALANCE)
            return solidity_variable_value(variable, self.frame.principal)
        if isinstance(variable, StateVariable) and not self.summaries.is_storage_backed(variable):
            value = self.summaries.constant_value(variable) if variable.is_constant else TOP
            if isinstance(value, Top) and (variable.is_constant or variable.is_immutable):
                return fixed_address(variable.canonical_name)
            return value
        paths = self.paths(variable)
        if paths:
            return self._load(paths)
        if isinstance(variable, Variable):
            return self.state.env.get(variable, TOP)
        return TOP

    def _load(self, paths: frozenset[AccessPath]) -> SymValue:
        """The value stored at paths: a known fact, or a load at the current calls."""
        if len(paths) != 1:
            return TOP
        path = next(iter(paths))
        if path.steps and path.steps[-1] is LENGTH:
            return self.state.facts.get(path, STORED_LENGTH)
        if path in self.state.facts:
            return self.state.facts[path]
        if path in self.state.stores:
            return self.state.stores[path]
        default = self._unprivileged_entry(path)
        if default is not None:
            return default
        return Stored(path, frozenset(self.state.active))

    def _unprivileged_entry(self, path: AccessPath) -> Const | None:
        """roles[msg.sender] in an attacker's frame, for a table that only privileged
        accounts or constructors write (owners, owner indexes): the attacker is in no such
        table, its entry holds the default value (false, zero)."""
        frame = self.frame
        if not frame.is_attacker or frame.principal == THIS or len(path.steps) != 1:
            return None
        step, root = path.steps[0], path.root
        if not isinstance(step, Element) or step.key != frame.principal:
            return None
        if not isinstance(root, StateRoot):
            return None
        default = _table_default(root.variable)
        if default is None or not self.summaries.is_trusted(root.variable):
            return None
        return default

    def paths(self, variable: object) -> frozenset[AccessPath]:
        if isinstance(variable, StateVariable):
            if self.summaries.is_storage_backed(variable):
                return frozenset({state_path(variable)})
            return frozenset()
        if isinstance(variable, Variable):
            return self.state.refs.get(variable, frozenset())
        return frozenset()

    # Accesses

    def read_kind(self, ir: Operation, variable: object) -> AccessKind:
        if (id(ir), id(variable)) in self.summaries.relative_updates(
            self.binding, self.node
        ).update_reads:
            return AccessKind.READ_UPDATE
        if not isinstance(ir, Binary):
            return AccessKind.READ
        if ir.lvalue is variable:
            return AccessKind.READ_UPDATE
        greater = (BinaryType.GREATER, BinaryType.GREATER_EQUAL)
        lower = (BinaryType.LESS, BinaryType.LESS_EQUAL)
        if (ir.type in greater and ir.variable_left is variable) or (
            ir.type in lower and ir.variable_right is variable
        ):
            return AccessKind.READ_LOWER_BOUND
        return AccessKind.READ

    def reads(self, ir: Operation, excluded: tuple[object, ...] = ()) -> None:
        accesses = set()
        for variable in ir.read:
            if any(variable is e for e in excluded):
                continue
            kind = self.read_kind(ir, variable)
            for path in self.paths(variable):
                own = kind is AccessKind.READ and path in self.state.own
                access_kind = AccessKind.READ_OWN if own else kind
                accesses.add(Access(path, (self.node,), access_kind, self.feeds_call))
        self.state.add_accesses(frozenset(accesses), frozenset())

    def write(self, paths: frozenset[AccessPath], value: SymValue, kind: AccessKind) -> None:
        if not paths:
            return
        if kind is AccessKind.WRITE and len(paths) == 1:
            # `if (x == 0) x = v; else x += v`: writing v where x is zero adds v
            (path,) = paths
            if (path, Const(0), True) in self.state.branch:
                kind = AccessKind.WRITE_INCREMENT
        for path in paths:
            self.state.facts = kill_facts(self.state.facts, path)
            self.state.kill_store(path)
            self.written_roots.add(path.root)
        self.state.kill_own(paths)
        if len(paths) == 1 and next(iter(paths)).is_precise:
            self.state.own |= paths
        if len(paths) == 1:
            path = next(iter(paths))
            if path.is_precise and isinstance(value, (Const, Sym)):
                self.state.facts[path] = value
            elif path.is_precise and not _reads_storage(value):
                self.state.stores[path] = value
        accesses = frozenset(Access(p, (self.node,), kind, self.feeds_call) for p in paths)
        self.state.add_accesses(accesses, frozenset(), loads(value))
        # The write happens under the comparisons of the slot before it, not after
        self.state.kill_branch(paths)
        if any(_keyed_by(p, self.frame.principal) for p in paths):
            # x += a reads x only to update it
            self._consider(value, paths)

    def define(self, lvalue: object, value: SymValue, kind: AccessKind = AccessKind.WRITE) -> None:
        """Assign value to lvalue: a storage write, or a local variable update."""
        paths = self.paths(lvalue)
        if paths:
            self.write(paths, value, kind)
        elif isinstance(lvalue, StateVariable):
            return
        elif isinstance(lvalue, Variable):
            self.state.env[lvalue] = value

    # Operations

    def _callee(self, ir: Operation) -> Function | None:
        """The function a call of the binding runs (slither.core.declarations.binding)"""
        call = call_of(self.binding, ir)
        target = None if call is None else call.target
        return target if isinstance(target, Function) else None

    def operation(self, ir: Operation) -> None:
        if isinstance(ir, (Index, Member, Length)):
            self.reference(ir)
        elif isinstance(ir, InternalCall) and ir.is_modifier_call:
            return
        elif isinstance(ir, (InternalCall, LibraryCall)):
            self.internal_call(ir, self._callee(ir), self.frame)
        elif isinstance(ir, HighLevelCall) and _is_self_call(self.binding, ir):
            self.internal_call(ir, self._callee(ir), replace(self.frame, principal=THIS))
        elif isinstance(ir, SolidityCall) and not is_yul_call(ir):
            self.solidity_call(ir)
        elif isinstance(ir, EventCall):
            self.reads(ir)
            self.state.add_accesses(frozenset(), frozenset({EventAccess(ir, (self.node,))}))
        else:
            self.simple(ir)

    def reference(self, ir: Index | Member | Length) -> None:
        if isinstance(ir, Index):
            self.reads(ir, (ir.variable_left,))
            index = self.value(ir.variable_right)
            step: Step = Element(FRESH if index == STORED_LENGTH else key_of(index))
            base: object = ir.variable_left
        elif isinstance(ir, Member):
            step = Field(str(ir.variable_right))
            base = ir.variable_left
        else:
            step = LENGTH
            base = ir.value
        paths = self.paths(base)
        if paths:
            self.state.refs[ir.lvalue] = frozenset(p.extend(step) for p in paths)

    def simple(self, ir: Operation) -> None:
        flags = classify_call(ir)
        during: frozenset[AccessPath] = frozenset()
        result: SymValue = TOP
        if isinstance(ir, HighLevelCall) and not isinstance(ir, LibraryCall):
            during, result = self.remote_accesses(ir)
        elif isinstance(ir, LowLevelCall):
            during = self._encoded_move(ir)
        elif is_yul_call(ir) and isinstance(ir, SolidityCall):
            during = self._yul_encoded_move(ir)
        if flags is not None and self._trusted_callee(ir):
            flags = replace(flags, callback=False) if flags.sends_eth else None
        if (
            flags is not None
            and isinstance(ir, HighLevelCall)
            and not self._known_code_reenters(ir)
        ):
            flags = replace(flags, callback=False) if flags.sends_eth else None
        if flags is not None and flags.sends_eth and self._sends_nothing(ir):
            flags = replace(flags, sends_eth=False) if flags.callback else None
        if flags is not None:
            if isinstance(ir, LowLevelCall) and self._delegates_to_this(ir):
                flags = replace(flags, self_delegate=True)
            if flags.sends_eth and self._pays_fixed_recipient(ir):
                flags = replace(flags, fixed_recipient=True)
            self.reads(ir)
            self._feeding_loads(ir)
            inverse = frozenset().union(*(inverse_dependencies(self.value(v)) for v in ir.read))
            if any(self.value(a) == self.frame.principal for a in getattr(ir, "arguments", [])):
                for variable in ir.read:
                    self._consider(self.value(variable))
            self.state.add_call((ir,), flags, self._dependencies(ir), inverse, during)
            if isinstance(ir, OperationWithLValue):
                success = isinstance(ir, (LowLevelCall, Send)) or is_yul_call(ir)
                # What the call returns it read during the call (a balanceOf compiled as
                # CALL before solc 0.5), after the calls back it made
                returned = _read_now(result, frozenset(self.state.active))
                self.define(ir.lvalue, CallSuccess(ir) if success else returned)
            return
        if isinstance(ir, Assignment):
            lvalue = ir.lvalue
            if is_storage_pointer(lvalue):
                self.state.refs[lvalue] = self._pointer_paths(ir.rvalue)
                return
        if isinstance(ir, Delete):
            self.write(self.paths(ir.variable), TOP, AccessKind.WRITE)
            return
        self.reads(ir)
        if isinstance(ir, HighLevelCall):
            self.define(ir.lvalue, result)
            return
        self.assign(ir)

    def assign(self, ir: Operation) -> None:
        if isinstance(ir, Return):
            values = ir.values
            self.state.returned = self.value(values[0]) if len(values) == 1 else TOP
            if len(values) == 1:
                self.state.returned_refs = self.paths(values[0])
            return
        if not isinstance(ir, OperationWithLValue):
            return
        kind = self.summaries.relative_updates(self.binding, self.node).writes.get(
            ir, AccessKind.WRITE
        )
        if isinstance(ir, Assignment):
            self.define(ir.lvalue, self.value(ir.rvalue), kind)
        elif isinstance(ir, Binary):
            left, right = self.value(ir.variable_left), self.value(ir.variable_right)
            value = fold_binary(ir.type, left, right, self.frame.is_attacker)
            self.define(ir.lvalue, value, _compound_kind(ir))
        elif isinstance(ir, Unary):
            value = self.value(ir.rvalue)
            self.define(ir.lvalue, negate(value) if ir.type is UnaryType.BANG else TOP)
        elif isinstance(ir, TypeConversion):
            self.define(ir.lvalue, self.value(ir.variable))
        elif isinstance(ir, Unpack):
            value = self.value(ir.tuple)
            first = ir.index == 0 and isinstance(value, CallSuccess)
            self.define(ir.lvalue, value if first else TOP)
        else:
            self.define(ir.lvalue, TOP)

    def solidity_call(self, ir: SolidityCall) -> None:
        self.reads(ir)
        name = ir.function.name
        arguments = ir.arguments
        if name.startswith(("require(", "assert(")):
            condition = self.value(arguments[0]) if arguments else TOP
            if condition == Const(False):
                self.state.reachable = False
            elif isinstance(condition, Unchanged):
                self.state.verify(condition)
            else:
                self.state.recheck(loads(condition))
        elif name.startswith("revert"):
            self.state.reachable = False
        elif name in ("tstore(uint256,uint256)", "sstore(uint256,uint256)"):
            path = _raw_slot(name, self.value(arguments[0]))
            self.write(frozenset({path}), self.value(arguments[1]), AccessKind.WRITE)
        elif name in ("tload(uint256)", "sload(uint256)"):
            path = _raw_slot(name, self.value(arguments[0]))
            access = Access(path, (self.node,), AccessKind.READ, self.feeds_call)
            self.state.add_accesses(frozenset({access}), frozenset())
            self.define(ir.lvalue, self.state.facts.get(path, TOP))
        elif name.startswith("keccak256("):
            self.define(ir.lvalue, Hashed(ir))
        elif name.startswith(("abi.encodeCall(", "abi.encodeWith")):
            self.define(ir.lvalue, self._encoded_call(ir))
        elif name == "balance(address)" and self.value(arguments[0]) == THIS:
            self.define(ir.lvalue, self._load_ghost(BALANCE))
        else:
            self.define(ir.lvalue, TOP)

    def remote_accesses(self, ir: HighLevelCall) -> tuple[frozenset[AccessPath], SymValue]:
        """Storage of another contract read or written by the call, when the destination
        runs that contract's code: a getter, or a function analyzed from scratch. Otherwise,
        the balances of a token (see token_balance). Return the paths the call writes and
        what it returns.

        Only the reads of getters and views are the caller's: they return the stored value."""
        instance = self.value(ir.destination)
        variable = ir.called_getter
        if variable is not None:
            path = remote_path(state_path(variable), instance)
            getter = Access(path, (self.node,), AccessKind.READ, self.feeds_call)
            self.state.add_accesses(frozenset({getter}), frozenset())
            returned = (
                self._loaded(frozenset({path})) if _is_balance_of(ir) else self._call_result(ir)
            )
            return frozenset(), returned
        target = ir.called_function
        if target is None or target.entry_point is None:
            return self._token_accesses(ir, instance)
        summary = self.summaries.remote_summary(target)
        # A state-changing function's reads are checks of its own consistency; the caller
        # observes the storage it reads through views and getters
        observed = target.view or target.pure
        remote = self.state.add_remote(self.node, summary, observed, instance, self.feeds_call)
        written = frozenset(k.path for k in remote if not k.kind.is_read)
        for path in written:
            self.state.facts = kill_facts(self.state.facts, path)
        read = frozenset(k.path for k in remote if k.kind.is_read)
        returned = self._loaded(read) if _is_balance_of(ir) and read else self._call_result(ir)
        return written, returned

    def _token_accesses(
        self, ir: HighLevelCall, token: SymValue
    ) -> tuple[frozenset[AccessPath], SymValue]:
        """A call to code the codebase does not have, as an ERC20 token: balanceOf(holder)
        loads the holder's balance, the calls moving tokens write the balances they move."""
        if _is_balance_of(ir):
            path = token_balance(token, self.value(ir.arguments[0]))
            return frozenset(), self._load_ghost(path)
        holders = _moved_holders(ir.function_name, ir.arguments)
        if holders is None:
            return frozenset(), self._call_result(ir)
        return self._move(token, self._holder_values(holders)), self._call_result(ir)

    def _holder_values(self, holders: tuple[object, ...]) -> tuple[SymValue, ...]:
        return tuple(THIS if h is None else self.value(h) for h in holders)

    def _move(self, token: SymValue, holders: tuple[SymValue, ...]) -> frozenset[AccessPath]:
        written = frozenset(token_balance(token, h) for h in holders)
        self.write(written, TOP, AccessKind.WRITE)
        return written

    def _sends_nothing(self, ir: Operation) -> bool:
        """`target.call{value: value}(data)` with value zero (Address.functionCall)."""
        if isinstance(ir, SolidityCall):
            value = yul_call_value(ir)
        else:
            value = getattr(ir, "call_value", None)
        return value is not None and self.value(value) == Const(0)

    def _encoded_move(self, ir: LowLevelCall) -> frozenset[AccessPath]:
        """`token.call(data)` with data encoding a transfer (SafeERC20 before OpenZeppelin
        5.1): the transfer itself."""
        if ir.function_name != "call" or not ir.arguments:
            return frozenset()
        data = self.value(ir.arguments[0])
        if not isinstance(data, TokenMove):
            return frozenset()
        return self._move(self.value(ir.destination), data.holders)

    def _yul_encoded_move(self, ir: SolidityCall) -> frozenset[AccessPath]:
        """`call(gas(), token, 0, add(data, 0x20), mload(data), ..)` with data encoding a
        transfer (SafeERC20 from OpenZeppelin 5.1): the transfer itself."""
        if yul_call_value(ir) is None:
            return frozenset()
        data = _bytes_body_of(self.node, ir.arguments[3])
        moved = TOP if data is None else self.value(data)
        if not isinstance(moved, TokenMove):
            return frozenset()
        return self._move(self.value(ir.arguments[1]), moved.holders)

    def _encoded_call(self, ir: SolidityCall) -> SymValue:
        """abi.encodeCall, encodeWithSelector or encodeWithSignature of a call moving
        tokens, with a constant selector: the holders it moves (see TokenMove)."""
        name = ir.function.name
        arguments = ir.arguments
        if not arguments:
            return TOP
        if name.startswith("abi.encodeCall("):
            called = _encoded_function(self.node, arguments[0])
            rest = arguments[1] if len(arguments) > 1 and isinstance(arguments[1], list) else []
            moved = None if called is None else _moved_holders(called, rest)
        else:
            head = self.value(arguments[0])
            signature = _MOVING_SELECTORS.get(_selector(head, name), None)
            moved = None if signature is None else _moved_holders(signature, arguments[1:])
        return TOP if moved is None else TokenMove(self._holder_values(moved))

    def _loaded(self, paths: frozenset[AccessPath]) -> SymValue:
        """The value of a call returning what it read at paths, read now."""
        epoch = frozenset(self.state.active)
        if len(paths) == 1:
            return Stored(next(iter(paths)), epoch)
        return Derived(frozenset(Stored(p, epoch) for p in paths))

    def internal_call(self, ir: InternalCall | HighLevelCall, callee: object, frame: Frame) -> None:
        """Append the callee's summary; frame runs it (a call to this has this as msg.sender)."""
        if not isinstance(callee, Function) or callee.entry_point is None:
            self.simple(ir)
            return
        values: list[SymValue | None] = []
        refs: list[frozenset[AccessPath] | None] = []
        pointers: list[object] = []
        for parameter, argument in zip(callee.parameters, ir.arguments, strict=False):
            if is_storage_pointer(parameter):
                values.append(None)
                refs.append(self.paths(argument) or frozenset({ANY_PATH}))
                pointers.append(argument)
            else:
                values.append(passed(self.value(argument)))
                refs.append(None)
        self.reads(ir, tuple(pointers))
        facts = frozenset(self.state.facts.items())
        entry = EffectEntry(frame, tuple(values), tuple(refs), facts, pointers=self.pointers)
        summary = self.summaries.call_summary(callee, entry)
        returned = self.state.append(summary, ir)
        if not self.state.reachable or ir.lvalue is None:
            return
        returns = callee.returns
        if len(returns) == 1 and is_storage_pointer(returns[0]):
            # A storage pointer returned: the result refers to what it refers to. It is
            # re-pointed, not written through (in a loop it still refers to what the previous
            # iteration's call returned)
            self.state.refs[ir.lvalue] = summary.returned_refs or frozenset({ANY_PATH})
            return
        self.define(ir.lvalue, returned if returned is not None else TOP)


_MAX_BRANCH_WALK = 6


def _reverts(node: Node) -> bool:
    if node.type is NodeType.THROW:
        return True
    return any(
        isinstance(ir, SolidityCall) and ir.function.name.startswith("revert") for ir in node.irs
    )


def _guards_revert(node: Node) -> bool:
    """The condition only decides whether to revert, as require does."""
    for son in node.sons:
        current = son
        for _ in range(_MAX_BRANCH_WALK):
            if _reverts(current):
                return True
            if len(current.sons) != 1 or current.type is NodeType.ENDIF:
                break
            current = current.sons[0]
    return False


def _after_catch(node: Node, post: EffectState) -> EffectState:
    """A catch block runs when the tried call reverted, undoing what reentrancy did.

    Only the last call of the TRY node is tried: calls computing its arguments or gas
    completed before it and are not reverted."""
    tried = [ir for ir in node.irs if classify_call(ir) is not None][-1:]
    failed = post.copy()
    failed.active = frozenset(c for c in post.active if not any(c[-1] is ir for ir in tried))
    return failed


def _deployment_value(
    variable: StateVariable, fixed: Callable[[StateVariable], bool], applied: frozenset[str]
) -> Hashable | None:
    """The value every write stores, if the same constant or the same argument-free call
    result of a fixed variable."""
    values: set[Hashable] = set()
    unit = variable.contract.compilation_unit
    for contract in unit.contracts:
        for function in contract.functions_and_modifiers_declared:
            if (
                variable not in function.state_variables_written
                or function.is_constructor_variables
            ):
                continue
            if isinstance(function, Modifier) and function.canonical_name not in applied:
                continue
            for node in function.nodes:
                for ir in node.irs:
                    if ir.lvalue is variable:
                        values.add(_fixed_value(node, ir, fixed))
    return next(iter(values)) if len(values) == 1 else None


def _fixed_value(
    node: Node, ir: Operation, fixed: Callable[[StateVariable], bool]
) -> Hashable | None:
    """The constant ir assigns, or the (destination, function) of the argument-free call
    to a fixed variable whose result it assigns, possibly converted; None otherwise."""
    value = ir.rvalue if isinstance(ir, Assignment) else None
    for _ in range(_MAX_BRANCH_WALK):
        if isinstance(value, Constant):
            if _selected_by_code(node.function, value):
                return ("network", node.function.canonical_name)
            return ("constant", str(value.value))
        producer = next(
            (o for o in node.irs_of(OperationWithLValue) if o.lvalue is value),
            None,
        )
        if isinstance(producer, TypeConversion):
            value = producer.variable
        elif isinstance(producer, HighLevelCall) and not producer.arguments:
            destination = _destination_variable(node, producer.destination)
            if destination is None or not fixed(destination):
                return None
            return ("call", destination.canonical_name, str(producer.function_name))
        else:
            return None
    return None


def _selected_by_code(function: Function, constant: Constant) -> bool:
    """The function picks the constant address by the code deployed there (Oraclize's
    `if (getCodeSize(0x1d3B..) > 0) OAR = ...(0x1d3B..)`): on a chain, it always picks
    the same one."""
    for node in function.nodes:
        if node.type is not NodeType.IF:
            continue
        for ir in node.irs:
            arguments = getattr(ir, "arguments", None) or []
            if any(isinstance(a, Constant) and a.value == constant.value for a in arguments):
                return True
    return False


def _is_restored_lock(variable: StateVariable) -> bool:
    writers = [
        function
        for contract in variable.contract.compilation_unit.contracts
        for function in contract.functions_and_modifiers_declared
        if variable in function.state_variables_written
        and not (function.is_constructor or function.is_constructor_variables)
    ]
    return bool(writers) and all(
        isinstance(w, Modifier) and _restores(w, variable) for w in writers
    )


def _restores(modifier: Modifier, variable: StateVariable) -> bool:
    """modifier saves variable to a local and writes it back, after its placeholder."""
    saved: set[int] = set()
    placeholder = False
    for node in modifier.nodes:
        placeholder = placeholder or node.type is NodeType.PLACEHOLDER
        for ir in node.irs:
            if isinstance(ir, Assignment) and ir.rvalue is variable:
                saved.add(id(ir.lvalue))
            elif isinstance(ir, Assignment) and ir.lvalue is variable:
                if placeholder and id(ir.rvalue) in saved:
                    return True
    return False


def _read_now(value: SymValue, epoch: frozenset[CallSiteId]) -> SymValue:
    if isinstance(value, Stored):
        return Stored(value.path, epoch)
    if isinstance(value, Derived):
        return Derived(frozenset(Stored(s.path, epoch) for s in value.sources), value.inverse)
    return value


def _bytes_body_of(node: Node, pointer: object) -> object | None:
    """The bytes array whose content pointer is `add(array, 0x20)` in the node."""
    for ir in node.irs_of(Binary):
        if ir.lvalue is not pointer or ir.type is not BinaryType.ADDITION:
            continue
        operands = (ir.variable_left, ir.variable_right)
        for array, offset in (operands, operands[::-1]):
            if isinstance(offset, Constant) and offset.value == 32:
                return array
    return None


def _call_destination(ir: Operation) -> object:
    """The address a call goes to (the second argument of a Yul call)."""
    if isinstance(ir, SolidityCall):
        return ir.arguments[1] if is_yul_call(ir) else None
    return getattr(ir, "destination", None)


def _is_balance_of(ir: HighLevelCall) -> bool:
    return ir.function_name == "balanceOf" and len(ir.arguments) == 1


# The holders whose token balances a call moves, by argument position (None: the caller)
_MOVES: dict[tuple[str, int], tuple[int | None, ...]] = {
    ("transfer", 2): (None, 0),
    ("transferFrom", 3): (0, 1),
    ("mint", 1): (None,),
    ("mint", 2): (0,),
    ("burn", 1): (None,),
    ("burn", 2): (0,),
    ("burnFrom", 2): (0,),
}


def _moved_holders(function_name: object, arguments: Sequence[object]) -> tuple[object, ...] | None:
    """The arguments naming the holders a call of function_name moves tokens of (None for
    this contract)."""
    positions = _MOVES.get((str(function_name), len(arguments)))
    if positions is None:
        return None
    return tuple(None if p is None else arguments[p] for p in positions)


_MOVING_SIGNATURES = (
    "transfer(address,uint256)",
    "transferFrom(address,address,uint256)",
    "mint(uint256)",
    "mint(address,uint256)",
    "burn(uint256)",
    "burn(address,uint256)",
    "burnFrom(address,uint256)",
)
# The selectors of the calls moving tokens, and the functions they name
_MOVING_SELECTORS: dict[int, str] = {
    get_function_id(s): s.split("(")[0] for s in _MOVING_SIGNATURES
}


def _selector(head: SymValue, encoder: str) -> int | None:
    """The selector the first argument of abi.encodeWithSelector or encodeWithSignature
    names, if constant."""
    if not isinstance(head, Const):
        return None
    value = head.value
    if encoder.startswith("abi.encodeWithSignature("):
        return get_function_id(value) if isinstance(value, str) else None
    if isinstance(value, str):
        try:
            return int(value, 16)
        except ValueError:
            return None
    return value if type(value) is int else None


def _encoded_function(node: Node, function: object) -> str | None:
    """The name of the function abi.encodeCall encodes a call of (`token.transferFrom`)."""
    member = next((ir for ir in node.irs_of(Member) if ir.lvalue is function), None)
    return None if member is None else str(member.variable_right)


def _table_default(variable: StateVariable) -> Const | None:
    """The default value of the entries of a mapping to a boolean or an integer."""
    kind = variable.type
    if not isinstance(kind, MappingType) or not isinstance(kind.type_to, ElementaryType):
        return None
    name = kind.type_to.name
    if name == "bool":
        return Const(False)
    if name.startswith(("uint", "int")):
        return Const(0)
    return None


def _keyed_by(path: AccessPath, principal: Sym) -> bool:
    return any(isinstance(step, Element) and step.key == principal for step in path.steps)


def _destination_variable(node: Node, destination: object, depth: int = 0) -> StateVariable | None:
    """The state variable a call's destination is, an element of, or a conversion of in
    the node; or, for a local variable, what every assignment of it in the function
    copies (`SmartPool pool = pools[i]`)."""
    if isinstance(destination, StateVariable):
        return destination
    if depth > _MAX_BRANCH_WALK:
        return None
    if isinstance(destination, ReferenceVariable):
        origin = destination.points_to_origin
        return origin if isinstance(origin, StateVariable) else None
    for ir in node.irs_of(TypeConversion):
        if ir.lvalue is destination:
            return _destination_variable(node, ir.variable, depth + 1)
    if isinstance(destination, LocalVariable) and not destination.is_storage:
        return _local_origin(node, destination, depth)
    return None


def _local_origin(node: Node, local: LocalVariable, depth: int) -> StateVariable | None:
    function = node.function
    origins: set[StateVariable | None] = set()
    for other in function.nodes:
        for ir in other.irs:
            if ir.lvalue is local:
                value = ir.rvalue if isinstance(ir, Assignment) else None
                origins.add(_destination_variable(other, value, depth + 1))
    if len(origins) != 1:
        return None
    return next(iter(origins))


def _compound_kind(ir: Binary) -> AccessKind:
    if ir.lvalue is not ir.variable_left:
        return AccessKind.WRITE
    return relative_kind(ir) or AccessKind.WRITE


def _raw_slot(name: str, slot: SymValue) -> AccessPath:
    return AccessPath(SlotRoot(key_of(slot), transient=name.startswith("t")))


def _reads_storage(value: SymValue) -> bool:
    """Whether value was computed from storage: a later load of a slot it is written to keeps
    the stored value, so that a copy of the slot is still recognized (`x = s; ...; x == s`)"""
    return bool(storage_dependencies(value)) or isinstance(value, Unchanged)
