"""Reentrancy hazards of a contract, in the sense of SAILFISH's state inconsistencies.

For every external call site c of an entry point A, the analysis computes:
- the storage facts that hold at c (e.g. a lock set to true), closed under
  the effects of every entry point that can be reentered while they hold
  (an attacker may chain reentrant calls, and each one may unlock others),
- the entry points that can complete when reentered at c, for an attacker
  calling back as the same msg.sender or as another address,
- the hazards of c:
  - stale write: A reads x before c and writes x after c, and a reentered
    state-changing entry point accesses x (read-write or write-write hazard;
    same-function when it is A, cross-function otherwise), unless every
    access commutes (increments of a balance only checked as a lower bound),
  - destructive read: A reads x before c and again after c to compute an
    external call, while a reentered entry point writes x,
  - read-only: the pending write of x can only be observed by view
    functions (read-only reentrancy),
  - benign writes (written after c, never read before) and events after c.

Only reentry into entry points that can complete under the facts at c is
considered, so mutexes, OpenZeppelin's ReentrancyGuard, transient locks and
state-based guards are proven by analysis rather than recognized by name.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

from slither.analyses.access_path import (
    CALLER,
    OTHER_CALLER,
    AccessPath,
    RemoteRoot,
    StateRoot,
)
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries, Frame
from slither.analyses.reentrancy.state import (
    Access,
    AccessKind,
    AfterInfo,
    CallInfo,
    CallSiteId,
    EffectState,
    EventAccess,
    Fact,
    Facts,
)
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.state_variable import StateVariable

Target = Function | StateVariable

_COMMUTING_PRE = (AccessKind.READ_LOWER_BOUND, AccessKind.READ_UPDATE)
_COMMUTING_POST = (
    AccessKind.WRITE_INCREMENT,
    AccessKind.WRITE_DECREMENT,
    AccessKind.WRITE_DECREMENT_CHECKED,
)
_COMMUTING_REENTRANT = (AccessKind.READ_UPDATE, AccessKind.WRITE_INCREMENT)
_CONTEXT_KEY = "ReentrancyHazards"
_ORDER_CONTEXT_KEY = "TransactionOrderDependencies"
_SUMMARIES_CONTEXT_KEY = "ReentrancyEffectSummaries"

# An attacker reentering as the same msg.sender, or from another address
_REENTRANT = (Frame(CALLER, "re:"), Frame(OTHER_CALLER, "re:"))
# Another user's transaction, ordered before the analyzed one
_FRONT_RUNNER = Frame(OTHER_CALLER, "tx:")

ClosureKey = tuple[frozenset[tuple[AccessPath, Fact]], frozenset[AccessPath]]


@dataclass(frozen=True)
class Reentry:
    """An entry point that completes when reentered, with its effects."""

    function: FunctionContract
    state: EffectState

    @property
    def changes_state(self) -> bool:
        return bool(self.state.writes or self.state.calls or self.state.events)

    @cached_property
    def _accesses_by_path(self) -> dict[AccessPath, list[Access]]:
        return _by_path(self.state.reads | self.state.writes)

    @cached_property
    def _written_paths(self) -> frozenset[AccessPath]:
        return frozenset(a.path for a in self.state.writes)

    @cached_property
    def _aliasing_cache(self) -> dict[AccessPath, list[Access]]:
        return {}

    def accesses(self, path: AccessPath) -> list[Access]:
        if path not in self._aliasing_cache:
            self._aliasing_cache[path] = _aliasing(self._accesses_by_path, path)
        return self._aliasing_cache[path]

    @cached_property
    def _writes_cache(self) -> dict[AccessPath, bool]:
        return {}

    def writes(self, path: AccessPath) -> bool:
        if path not in self._writes_cache:
            self._writes_cache[path] = any(p.may_alias(path) for p in self._written_paths)
        return self._writes_cache[path]


@dataclass
class CallSiteHazards:
    function: FunctionContract
    call_id: CallSiteId
    info: CallInfo
    stale_writes: dict[Access, set[Target]] = field(default_factory=dict)
    destructive_reads: dict[Access, set[Target]] = field(default_factory=dict)
    read_only: dict[Access, set[Target]] = field(default_factory=dict)
    benign_writes: set[Access] = field(default_factory=set)
    events: set[EventAccess] = field(default_factory=set)
    # Writes after a send, transfer or gas-capped call, if it could reenter with more gas
    limited_gas_writes: set[Access] = field(default_factory=set)
    # Calls sending ether before each write or event after the call
    eth_calls: dict[Access | EventAccess, set[CallSiteId]] = field(default_factory=dict)

    def merge(self, other: "CallSiteHazards") -> None:
        for mine, theirs in (
            (self.stale_writes, other.stale_writes),
            (self.destructive_reads, other.destructive_reads),
            (self.read_only, other.read_only),
        ):
            for access, targets in theirs.items():
                mine.setdefault(access, set()).update(targets)
        for access, calls in other.eth_calls.items():
            self.eth_calls.setdefault(access, set()).update(calls)
        self.benign_writes |= other.benign_writes
        self.events |= other.events
        self.limited_gas_writes |= other.limited_gas_writes


def state_variable_of(access: Access, contract: Contract) -> StateVariable | None:
    """The state variable of contract that the access is to, if it is to one."""
    root = access.path.root
    if not isinstance(root, StateRoot):
        return None
    for variable in contract.state_variables:
        if variable.canonical_name == root.variable.canonical_name:
            return variable
    return None


def _commutes(pre: Iterable[Access], post: Iterable[Access], reentrant: list[Access]) -> bool:
    """A reentrant call only adding to x cannot break a check that x is large enough."""
    return (
        all(a.kind in _COMMUTING_PRE for a in pre)
        and all(a.kind in _COMMUTING_POST for a in post)
        and all(a.kind in _COMMUTING_REENTRANT for a in reentrant)
    )


def _revalidates(pre: Iterable[Access], post: Iterable[Access]) -> bool:
    """x is only checked to be large enough before the call, and after it A does x -= a
    with checked arithmetic: whatever a reentrant call did, A reverts unless x >= a still
    holds, so the outcome is the one of running the reentrant call first."""
    return all(a.kind in _COMMUTING_PRE for a in pre) and all(
        a.kind is AccessKind.WRITE_DECREMENT_CHECKED for a in post
    )


@dataclass
class OrderDependence:
    """An ether transfer depending on slots that other users' transactions write."""

    function: FunctionContract
    call_id: CallSiteId
    paths: dict[AccessPath, set[FunctionContract]] = field(default_factory=dict)

    def merge(self, other: "OrderDependence") -> None:
        for path, writers in other.paths.items():
            self.paths.setdefault(path, set()).update(writers)


class ContractReentrancy:
    """Reentrancy analysis of the entry points of one contract."""

    def __init__(self, contract: Contract, summaries: EffectSummaries | None = None) -> None:
        """summaries may be shared by the contracts of a compilation unit: a summary depends
        only on the function and its calling context, not on the contract analyzed."""
        self.contract = contract
        self.entries = [
            f
            for f in contract.functions_entry_points
            if f.entry_point is not None and not f.is_constructor
        ]
        self._summaries = summaries if summaries is not None else EffectSummaries()
        self._closures: dict[ClosureKey, tuple[Facts, list[Reentry]]] = {}

    def entry_state(self, function: Function) -> EffectState:
        return self._summaries.entry_summary(function, {}, OUTER)

    def reentries(self, facts: Facts, verified: frozenset[AccessPath]) -> list[Reentry]:
        """Entry points that complete when reentered, and whose writes are not reverted by a
        check of the reentered function that a slot is unchanged since before the call."""
        result = []
        for frame in _REENTRANT:
            for function in self.entries:
                state = self._summaries.entry_summary(function, facts, frame)
                reentry = Reentry(function, state)
                if state.reachable and not any(reentry.writes(path) for path in verified):
                    result.append(reentry)
        return result

    def closure(
        self, facts: Facts, verified: frozenset[AccessPath] = frozenset()
    ) -> tuple[Facts, list[Reentry]]:
        """Facts that survive any sequence of reentrant calls, and the entries that complete."""
        key = (frozenset(facts.items()), verified)
        if key in self._closures:
            return self._closures[key]
        current: Facts = dict(facts)
        while True:
            reentries = self.reentries(current, verified)
            killed = {
                path
                for path in current
                for reentry in reentries
                if any(path.may_alias(w.path) for w in reentry.state.writes)
            }
            if not killed:
                break
            kept: Facts = {p: v for p, v in current.items() if p not in killed}
            current = kept
        self._closures[key] = (current, reentries)
        return current, reentries

    def _facts_at(self, state: EffectState, info: CallInfo) -> Facts:
        """Facts at a call, minus what reentrancy at an earlier call may have changed."""
        facts: Facts = dict(info.facts_at)
        for earlier in info.active_before:
            earlier_info = state.calls.get(earlier)
            if earlier_info is None or not earlier_info.flags.callback:
                continue
            _, reentries = self.closure(earlier_info.facts_at)
            kept: Facts = {
                path: value
                for path, value in facts.items()
                if not any(r.writes(path) for r in reentries)
            }
            facts = kept
        return facts

    def analyze(self, function: FunctionContract) -> list[CallSiteHazards]:
        state = self.entry_state(function)
        results = []
        for call_id, info in state.calls.items():
            if not info.flags.callback and not info.flags.limited_gas:
                continue
            after = state.after.get(call_id, AfterInfo())
            verified = state.verified.get(call_id, frozenset())
            held, reentries = self.closure(self._facts_at(state, info), verified)
            hazards = CallSiteHazards(function, call_id, info)
            hazards.eth_calls = _eth_calls_before(state, after)
            reentrant = any(r.changes_state for r in reentries)
            if info.flags.limited_gas:
                if reentrant:
                    hazards.limited_gas_writes = {
                        w for w in after.writes if not isinstance(w.path.root, RemoteRoot)
                    }
                    hazards.events = set(after.events)
            else:
                self._writes_after(hazards, after, reentries, held)
                self._reads_after(hazards, after, reentries)
                if reentrant:
                    hazards.events = set(after.events)
            results.append(hazards)
        return results

    def order_dependencies(self, function: FunctionContract) -> list["OrderDependence"]:
        """Ether transfers whose target, amount or condition another user can change first."""
        state = self.entry_state(function)
        writers = [
            Reentry(f, s)
            for f in self.entries
            if (s := self._summaries.entry_summary(f, {}, _FRONT_RUNNER)).reachable and s.writes
        ]
        results = []
        for call_id, info in state.calls.items():
            if not info.flags.sends_eth:
                continue
            dependence = OrderDependence(function, call_id)
            locks = _locks(info, state.after.get(call_id, AfterInfo()))
            for path in info.depends - locks:
                changed_by = {w.function for w in writers if _changes(w, path)}
                if changed_by:
                    dependence.paths[path] = changed_by
            if dependence.paths:
                results.append(dependence)
        return results

    def _targets(self, access: Access, reentries: list[Reentry]) -> set[Target]:
        """Reentrant entry points changing state or views that access the slot, and its getter."""
        targets: set[Target] = {
            r.function
            for r in reentries
            if (r.changes_state or _is_view(r.function)) and r.accesses(access.path)
        }
        variable = state_variable_of(access, self.contract)
        if variable is not None and variable.visibility == "public":
            targets.add(variable)
        return targets

    def _writes_after(
        self,
        hazards: CallSiteHazards,
        after: AfterInfo,
        reentries: list[Reentry],
        held: Facts,
    ) -> None:
        """held: the facts holding during the call, whatever the reentrant calls do. A slot
        among them holds the value A stored before the call, which reentrant calls read as A
        intends (a lock released after the call): writing it after the call is not stale.

        The hazard of a write depends on its path only: writes are classified per path."""
        writes_by_path = _by_path(after.writes)
        reads_before = _by_path(hazards.info.reads_before)
        for path, writes in writes_by_path.items():
            if path in held:
                continue
            pre = _aliasing(reads_before, path)
            if not pre:
                # Another contract's write the analyzed code never read is that contract's own
                if not isinstance(path.root, RemoteRoot):
                    hazards.benign_writes.update(writes)
                continue
            post = _aliasing(writes_by_path, path)
            exploiting = [
                r
                for r in reentries
                if r.changes_state
                and r.accesses(path)
                and not _commutes(pre, post, r.accesses(path))
                and not _revalidates(pre, post)
            ]
            if exploiting:
                targets = self._targets(writes[0], reentries)
                for write in writes:
                    hazards.stale_writes[write] = set(targets)
                continue
            viewers = self._targets(writes[0], [r for r in reentries if _observes(r)])
            for write in writes if viewers else []:
                hazards.read_only[write] = set(viewers)

    def _reads_after(
        self, hazards: CallSiteHazards, after: AfterInfo, reentries: list[Reentry]
    ) -> None:
        """Destructive reads, classified per path like the writes."""
        stale = _by_path(hazards.stale_writes)
        reads_before = _by_path(hazards.info.reads_before)
        feeding = _by_path(read for read in after.reads if read.feeds_call)
        for path, reads in feeding.items():
            if _aliasing(stale, path) or not _aliasing(reads_before, path):
                continue
            writers: set[Target] = {r.function for r in reentries if r.writes(path)}
            for read in reads if writers else []:
                hazards.destructive_reads[read] = set(writers)


def _by_path(accesses: Iterable[Access]) -> dict[AccessPath, list[Access]]:
    """Accesses grouped by path: many accesses (chains) share one path."""
    grouped: dict[AccessPath, list[Access]] = {}
    for access in accesses:
        grouped.setdefault(access.path, []).append(access)
    return grouped


def _aliasing(grouped: dict[AccessPath, list[Access]], path: AccessPath) -> list[Access]:
    return [a for p, group in grouped.items() if p.may_alias(path) for a in group]


def _locks(info: CallInfo, after: AfterInfo) -> frozenset[AccessPath]:
    """Slots set to a constant before the call and written again after it, as locks are."""
    return frozenset(
        path for path in info.facts_at if any(path.may_alias(w.path) for w in after.writes)
    )


def _changes(writer: Reentry, path: AccessPath) -> bool:
    """The writer may change the slot in a way that lowers or redirects a payment."""
    writes = [a for a in writer.state.writes if a.path.may_alias(path)]
    return any(a.kind is not AccessKind.WRITE_INCREMENT for a in writes)


def _is_view(function: Function) -> bool:
    return function.view or function.pure


def _observes(reentry: Reentry) -> bool:
    """The reentered function returns data without changing state: a view, in effect."""
    return not reentry.changes_state and bool(reentry.function.returns)


def _eth_calls_before(
    state: EffectState, after: AfterInfo
) -> dict[Access | EventAccess, set[CallSiteId]]:
    result: dict[Access | EventAccess, set[CallSiteId]] = {}
    eth_calls = [c for c, info in state.calls.items() if info.flags.sends_eth]
    for item in (*after.writes, *after.events):
        calls = state.after.get
        result[item] = {
            c
            for c in eth_calls
            if item in calls(c, AfterInfo()).writes or item in calls(c, AfterInfo()).events
        }
    return result


def _contexts(compilation_unit: SlitherCompilationUnit) -> list[Contract]:
    return [c for c in compilation_unit.contracts if not c.is_interface and not c.is_library]


def _shared_summaries(compilation_unit: SlitherCompilationUnit) -> EffectSummaries:
    """Effect summaries shared by every contract of the unit (library functions are called
    with the same contexts from all the contracts using them)."""
    summaries = compilation_unit.context.get(_SUMMARIES_CONTEXT_KEY)
    if not isinstance(summaries, EffectSummaries):
        summaries = EffectSummaries()
        compilation_unit.context[_SUMMARIES_CONTEXT_KEY] = summaries
    return summaries


@dataclass(frozen=True)
class _Cache:
    hazards: dict[FunctionContract, dict[CallSiteId, CallSiteHazards]]


@dataclass(frozen=True)
class _OrderCache:
    dependencies: dict[FunctionContract, dict[CallSiteId, OrderDependence]]


def order_dependencies(
    compilation_unit: SlitherCompilationUnit,
) -> dict[FunctionContract, dict[CallSiteId, OrderDependence]]:
    """Transaction order dependencies of every entry point, merged over inheriting contracts."""
    cached = compilation_unit.context.get(_ORDER_CONTEXT_KEY)
    if isinstance(cached, _OrderCache):
        return cached.dependencies
    result: dict[FunctionContract, dict[CallSiteId, OrderDependence]] = {}
    summaries = _shared_summaries(compilation_unit)
    for contract in _contexts(compilation_unit):
        analysis = ContractReentrancy(contract, summaries)
        for function in analysis.entries:
            by_call = result.setdefault(function, {})
            for dependence in analysis.order_dependencies(function):
                if dependence.call_id in by_call:
                    by_call[dependence.call_id].merge(dependence)
                else:
                    by_call[dependence.call_id] = dependence
    compilation_unit.context[_ORDER_CONTEXT_KEY] = _OrderCache(result)
    return result


def reentrancy_hazards(
    compilation_unit: SlitherCompilationUnit,
) -> dict[FunctionContract, dict[CallSiteId, CallSiteHazards]]:
    """Hazards of every entry point, merged over the contracts that inherit it."""
    context = compilation_unit.context
    cached = context.get(_CONTEXT_KEY)
    if isinstance(cached, _Cache):
        return cached.hazards
    result: dict[FunctionContract, dict[CallSiteId, CallSiteHazards]] = {}
    summaries = _shared_summaries(compilation_unit)
    for contract in _contexts(compilation_unit):
        analysis = ContractReentrancy(contract, summaries)
        for function in analysis.entries:
            by_call = result.setdefault(function, {})
            for hazards in analysis.analyze(function):
                if hazards.call_id in by_call:
                    by_call[hazards.call_id].merge(hazards)
                else:
                    by_call[hazards.call_id] = hazards
    context[_CONTEXT_KEY] = _Cache(result)
    return result
