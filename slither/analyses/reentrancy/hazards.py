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

from collections.abc import Hashable, Iterable, Iterator
from typing import TypeVar
from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property

from slither.analyses.manager import Analysis
from slither.analyses.access_path import (
    CALLER,
    OTHER_CALLER,
    ANY_ROOT,
    AccessPath,
    Const,
    Element,
    RemoteRoot,
    Root,
    SlotRoot,
    StateRoot,
)
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries, Frame
from slither.analyses.reentrancy.state import (
    Access,
    AccessKey,
    AccessKind,
    AfterInfo,
    CallInfo,
    CallSiteId,
    EffectState,
    NO_PROVENANCE,
    EventAccess,
    Fact,
    Facts,
    Occurrences,
    Provenance,
    after_infos,
)
from slither.analyses.reentrancy.values import BALANCE, TOKEN_BALANCES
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
_COMMUTING_WITH_ADDITION = frozenset(
    {
        AccessKind.READ_UPDATE,
        AccessKind.READ_LOWER_BOUND,
        AccessKind.WRITE_INCREMENT,
        AccessKind.WRITE_DECREMENT,
        AccessKind.WRITE_DECREMENT_CHECKED,
    }
)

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
    def _index(self) -> "_PathIndex[AccessKey]":
        return _PathIndex(self.state.reads.access_keys | self.state.writes.access_keys)

    @cached_property
    def _written_paths(self) -> frozenset[AccessPath]:
        return frozenset(k.path for k in self.state.writes.access_keys)

    @cached_property
    def _aliasing_cache(self) -> dict[AccessPath, list[AccessKey]]:
        return {}

    def accesses(self, path: AccessPath) -> list[AccessKey]:
        if path not in self._aliasing_cache:
            self._aliasing_cache[path] = self._index.aliasing(path)
        return self._aliasing_cache[path]

    @cached_property
    def _writes_cache(self) -> dict[AccessPath, bool]:
        return {}

    def writes(self, path: AccessPath) -> bool:
        if path == BALANCE:
            return self._changes_balance
        if path not in self._writes_cache:
            self._writes_cache[path] = any(p.may_alias(path) for p in self._written_paths)
        return self._writes_cache[path]

    @cached_property
    def _changes_balance(self) -> bool:
        """The entry point receives ether, or sends some."""
        if self.function.payable:
            return True
        return any(info.flags.sends_eth for info in self.state.calls.values())

    @cached_property
    def pays_from_balance(self) -> bool:
        """The entry point computes a call (an amount sent) from address(this).balance."""
        return any(k.path == BALANCE and k.feeds_call for k in self.state.reads.access_keys)

    def commutes_at(
        self, path: AccessPath, kinds: frozenset[AccessKind] = frozenset(_COMMUTING_REENTRANT)
    ) -> bool:
        return all(a.kind in kinds for a in self.accesses(path))


class ReentrySet:
    """The entry points reentrant at a call, with what the hazards ask of them per path.

    Call sites with the same facts share one set (see ContractReentrancy.closure), so each
    question is answered once per path instead of once per call site."""

    def __init__(self, reentries: list[Reentry]) -> None:
        self.reentries = reentries
        self.changes_state = any(r.changes_state for r in reentries)
        self._relevant: dict[AccessPath, list[Reentry]] = {}
        self._noncommuting: dict[tuple[AccessPath, bool], bool] = {}
        self._targets: dict[AccessPath, frozenset[FunctionContract]] = {}
        self._observers: dict[AccessPath, frozenset[FunctionContract]] = {}
        self._writers: dict[AccessPath, frozenset[FunctionContract]] = {}

    def __iter__(self) -> Iterator[Reentry]:
        return iter(self.reentries)

    def __len__(self) -> int:
        return len(self.reentries)

    def relevant(self, path: AccessPath) -> list[Reentry]:
        """State-changing reentries accessing the path."""
        if path not in self._relevant:
            self._relevant[path] = [
                r for r in self.reentries if r.changes_state and r.accesses(path)
            ]
        return self._relevant[path]

    def noncommuting(
        self,
        path: AccessPath,
        pre: frozenset[AccessKind] = frozenset(),
        post: frozenset[AccessKind] = frozenset(),
    ) -> bool:
        """Some state-changing reentry does more at the path than add to a balance. When
        the function only updated the slot before the call (no check) and only adds to it
        after, a reentry updating it (adding or subtracting) or checking a lower bound
        commutes with the addition too."""
        widened = pre <= {AccessKind.READ_UPDATE} and post <= {AccessKind.WRITE_INCREMENT}
        key = (path, widened)
        if key not in self._noncommuting:
            kinds = _COMMUTING_WITH_ADDITION if widened else frozenset(_COMMUTING_REENTRANT)
            self._noncommuting[key] = any(
                not r.commutes_at(path, kinds) for r in self.relevant(path)
            )
        return self._noncommuting[key]

    def targets(self, path: AccessPath) -> frozenset[FunctionContract]:
        """Reentries changing state, or views, that access the path."""
        if path not in self._targets:
            self._targets[path] = frozenset(
                r.function
                for r in self.reentries
                if (r.changes_state or _is_view(r.function)) and r.accesses(path)
            )
        return self._targets[path]

    def observers(self, path: AccessPath) -> frozenset[FunctionContract]:
        """Reentries observing the path without changing state (views, in effect)."""
        if path not in self._observers:
            self._observers[path] = frozenset(
                r.function
                for r in self.reentries
                if _observes(r) and (r.changes_state or _is_view(r.function)) and r.accesses(path)
            )
        return self._observers[path]

    def writers(self, path: AccessPath) -> frozenset[FunctionContract]:
        if path not in self._writers:
            self._writers[path] = frozenset(r.function for r in self.reentries if r.writes(path))
        return self._writers[path]

    def write(self, path: AccessPath) -> bool:
        return bool(self.writers(path))

    def source_writers(
        self, path: AccessPath, source: AccessPath, observed: frozenset[AccessPath]
    ) -> frozenset[FunctionContract]:
        """State-changing reentries writing source, and accessing path or writing a slot A
        reads after the call (observed): a value computed from source before the call and
        written to path after it mixes the states before and after them. A reentry doing
        neither runs as if after the analyzed function."""
        return frozenset(
            r.function
            for r in self.reentries
            if r.changes_state
            and r.writes(source)
            and (r.accesses(path) or any(r.writes(p) for p in observed))
        )

    def stale_source(
        self, path: AccessPath, sources: frozenset[AccessPath], observed: frozenset[AccessPath]
    ) -> bool:
        return any(self.source_writers(path, source, observed) for source in sources)

    def balance_readers(self, path: AccessPath) -> frozenset[FunctionContract]:
        """State-changing reentries writing path that pay an amount computed from the
        ether balance."""
        return frozenset(
            r.function
            for r in self.reentries
            if r.changes_state and r.pays_from_balance and r.writes(path)
        )


_A = TypeVar("_A", Access, AccessKey)


class _PathIndex[A: (Access, AccessKey)]:
    """Accesses grouped by path, and paths grouped by root and first step: a query compares
    a path only with the paths that may alias it at their root and first step (see
    roots_may_alias and steps_may_alias); may_alias decides the rest."""

    def __init__(self, accesses: Iterable[A]) -> None:
        self.groups: dict[AccessPath, list[A]] = _by_path(accesses)
        self._buckets: dict[Hashable, dict[Hashable, list[AccessPath]]] = {}
        for path in self.groups:
            by_step = self._buckets.setdefault(_root_bucket(path.root), {})
            by_step.setdefault(_step_bucket(path), []).append(path)
        self._kinds: dict[AccessPath, frozenset[AccessKind]] = {}

    def kinds(
        self,
        path: AccessPath,
        excluded: frozenset[AccessPath] = frozenset(),
        updates: frozenset[AccessPath] = frozenset(),
    ) -> frozenset[AccessKind]:
        """The kinds of the accesses that may alias path (empty: no such access), but those
        of the paths excluded, and the relative-update reads of the paths updates."""
        if excluded or updates:
            return frozenset(
                a.kind
                for a in self.aliasing(path)
                if a.path not in excluded
                and not (a.kind is AccessKind.READ_UPDATE and a.path in updates)
            )
        kinds = self._kinds.get(path)
        if kinds is None:
            kinds = frozenset(a.kind for a in self.aliasing(path))
            self._kinds[path] = kinds
        return kinds

    def aliasing(self, path: AccessPath) -> list[A]:
        if path.root is ANY_ROOT:
            candidates: Iterable[AccessPath] = self.groups
        else:
            candidates = (
                *_candidates(self._buckets.get(_root_bucket(path.root)), path),
                *_candidates(self._buckets.get(ANY_ROOT), path),
            )
        return [a for p in candidates if p.may_alias(path) for a in self.groups[p]]


_NO_STEP = "<no step>"
_OTHER_ELEMENT = "<element>"


def _root_bucket(root: Root) -> Hashable:
    """Roots that may alias share a bucket (see roots_may_alias), the any-root has its own."""
    if isinstance(root, SlotRoot):
        return (SlotRoot, root.transient)
    if isinstance(root, RemoteRoot):
        return (RemoteRoot, root.variable)
    return root


def _step_bucket(path: AccessPath) -> Hashable:
    """A field, the length, an element at a constant key: steps only aliasing themselves
    among these. Elements at other keys share a bucket."""
    if not path.steps:
        return _NO_STEP
    step = path.steps[0]
    if isinstance(step, Element) and not isinstance(step.key, Const):
        return _OTHER_ELEMENT
    return step


def _candidates(
    by_step: dict[Hashable, list[AccessPath]] | None, path: AccessPath
) -> Iterable[AccessPath]:
    if by_step is None:
        return ()
    if not path.steps:
        return [p for paths in by_step.values() for p in paths]
    step = path.steps[0]
    if isinstance(step, Element) and not isinstance(step.key, Const):
        keys = [
            k for k in by_step if k is _NO_STEP or k is _OTHER_ELEMENT or isinstance(k, Element)
        ]
    elif isinstance(step, Element):
        keys = [_NO_STEP, step, _OTHER_ELEMENT]
    else:
        keys = [_NO_STEP, step]
    return [p for key in keys for p in by_step.get(key, ())]


@dataclass
class CallSiteHazards:
    function: FunctionContract
    call_id: CallSiteId
    info: CallInfo
    # The sets are shared between accesses and with the accesses after the call: read-only
    stale_writes: dict[Access, frozenset[Target]] = field(default_factory=dict)
    destructive_reads: dict[Access, frozenset[Target]] = field(default_factory=dict)
    read_only: dict[Access, frozenset[Target]] = field(default_factory=dict)
    benign_writes: frozenset[Access] = frozenset()
    events: frozenset[EventAccess] = frozenset()
    # Writes after a send, transfer or gas-capped call, if it could reenter with more gas
    limited_gas_writes: frozenset[Access] = frozenset()
    # Calls sending ether before each write or event after the call
    eth_calls: dict[Access | EventAccess, set[CallSiteId]] = field(default_factory=dict)

    def merge(self, other: "CallSiteHazards") -> None:
        for mine, theirs in (
            (self.stale_writes, other.stale_writes),
            (self.destructive_reads, other.destructive_reads),
            (self.read_only, other.read_only),
        ):
            for access, targets in theirs.items():
                mine[access] = mine.get(access, frozenset()) | targets
        for access, calls in other.eth_calls.items():
            self.eth_calls.setdefault(access, set()).update(calls)
        self.benign_writes |= other.benign_writes
        self.events |= other.events
        self.limited_gas_writes |= other.limited_gas_writes


def state_variable_of(access: Access, contract: Contract) -> StateVariable | None:
    """The state variable of contract that the access is to, if it is to one."""
    return state_variable_of_root(access.path.root, contract)


def state_variable_of_root(root: Root, contract: Contract) -> StateVariable | None:
    """The state variable of contract that root is, if it is one."""
    if not isinstance(root, StateRoot):
        return None
    for variable in contract.state_variables:
        if variable.canonical_name == root.variable.canonical_name:
            return variable
    return None


def _pre_post_commute(pre: frozenset[AccessKind], post: frozenset[AccessKind]) -> bool:
    """x is only checked to be large enough before the call and only added to or subtracted
    from after it (pre and post: the kinds of the accesses to x): a reentrant call only
    adding to x (Reentry.commutes_at) cannot break the check."""
    return pre <= frozenset(_COMMUTING_PRE) and post <= frozenset(_COMMUTING_POST)


def _revalidates(pre: frozenset[AccessKind], post: frozenset[AccessKind]) -> bool:
    """x is only checked to be large enough before the call, and after it A does x -= a
    with checked arithmetic: whatever a reentrant call did, A reverts unless x >= a still
    holds, so the outcome is the one of running the reentrant call first. Without the
    check, x was only updated before the call (x += a): a reentrant call observes it."""
    checked = AccessKind.READ_LOWER_BOUND in pre
    return (
        checked
        and pre <= frozenset(_COMMUTING_PRE)
        and post <= {AccessKind.WRITE_DECREMENT_CHECKED}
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
        self._closures: dict[ClosureKey, tuple[Facts, ReentrySet]] = {}
        # One Reentry per function and summary, so its per-path answers are shared
        self._reentry_objects: dict[tuple[Function, int], Reentry] = {}
        self._key_indexes: dict[frozenset[AccessKey], _PathIndex[AccessKey]] = {}
        self._expanded: dict[
            FunctionContract, tuple[EffectState, Occurrences, dict[CallSiteId, AfterInfo]]
        ] = {}
        self._write_indexes: dict[frozenset[Access], _PathIndex[Access]] = {}

    @cached_property
    def _front_runners(self) -> list[Reentry]:
        """Entry points another user may call first, and that write storage."""
        return [
            Reentry(f, s)
            for f in self.entries
            if (s := self._summaries.entry_summary(f, {}, _FRONT_RUNNER)).reachable and s.writes
        ]

    def entry_state(self, function: Function) -> EffectState:
        return self._summaries.entry_summary(function, {}, OUTER)

    def reentries(self, facts: Facts, verified: frozenset[AccessPath]) -> list[Reentry]:
        """Entry points that complete when reentered, and whose writes are not reverted by a
        check of the reentered function that a slot is unchanged since before the call."""
        result = []
        for frame in _REENTRANT:
            for function in self.entries:
                state = self._summaries.entry_summary(function, facts, frame)
                reentry = self._reentry(function, state)
                if state.reachable and not any(reentry.writes(path) for path in verified):
                    result.append(reentry)
        return result

    def _reentry(self, function: FunctionContract, state: EffectState) -> Reentry:
        key = (function, id(state))
        reentry = self._reentry_objects.get(key)
        if reentry is None or reentry.state is not state:
            reentry = Reentry(function, state)
            self._reentry_objects[key] = reentry
        return reentry

    def closure(
        self, facts: Facts, verified: frozenset[AccessPath] = frozenset()
    ) -> tuple[Facts, ReentrySet]:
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
                if any(path.may_alias(w.path) for w in reentry.state.writes.access_keys)
            }
            if not killed:
                break
            kept: Facts = {p: v for p, v in current.items() if p not in killed}
            current = kept
        self._closures[key] = (current, ReentrySet(reentries))
        return self._closures[key]

    def _facts_at(self, state: EffectState, info: CallInfo) -> Facts:
        """Facts at a call, minus what reentrancy at an earlier call may have changed."""
        facts: Facts = dict(info.facts_at)
        for earlier in info.active_before:
            earlier_info = state.calls.get(earlier)
            if earlier_info is None or not earlier_info.flags.callback:
                continue
            _, reentries = self.closure(earlier_info.facts_at)
            kept: Facts = {
                path: value for path, value in facts.items() if not reentries.write(path)
            }
            facts = kept
        return facts

    def analyze(self, function: FunctionContract) -> list[CallSiteHazards]:
        state, follows, afters = self._expansion(function)
        return self._hazards(function, state, follows, afters)

    def _expansion(
        self, function: FunctionContract
    ) -> tuple[EffectState, Occurrences, dict[CallSiteId, AfterInfo]]:
        """function's entry state with its accesses expanded, kept until forget(function) so
        that the hazards and the order dependencies share it."""
        expanded = self._expanded.get(function)
        if expanded is None:
            state = self.entry_state(function)
            follows = state.occurrences()
            expanded = (state, follows, after_infos(follows))
            self._expanded[function] = expanded
        return expanded

    def forget(self, function: FunctionContract) -> None:
        self._expanded.pop(function, None)

    def _hazards(
        self,
        function: FunctionContract,
        state: EffectState,
        follows: Occurrences,
        afters: dict[CallSiteId, AfterInfo],
    ) -> list[CallSiteHazards]:
        eth_calls = frozenset(c for c, info in state.calls.items() if info.flags.sends_eth)
        follows = _plain_occurrences(follows) if eth_calls else follows
        results = []
        for call_id, info in state.calls.items():
            if not info.flags.callback and not info.flags.limited_gas:
                continue
            after = afters.get(call_id, AfterInfo())
            verified = state.verified.get(call_id, frozenset())
            held, reentries = self.closure(self._facts_at(state, info), verified)
            hazards = CallSiteHazards(function, call_id, info)
            hazards.eth_calls = _eth_calls_before(eth_calls, follows, after)
            reentrant = reentries.changes_state
            if info.flags.limited_gas:
                if reentrant:
                    hazards.limited_gas_writes = frozenset(
                        w.plain
                        for w in after.writes
                        if not isinstance(w.path.root, RemoteRoot) and w.path.root != TOKEN_BALANCES
                    )
                    hazards.events = after.events
            else:
                self._writes_after(hazards, after, reentries, held)
                self._reads_after(hazards, after, reentries)
                if reentrant:
                    hazards.events = after.events
            results.append(hazards)
        return results

    def order_dependencies(self, function: FunctionContract) -> list["OrderDependence"]:
        """Ether transfers whose target, amount or condition another user can change first."""
        state, _, afters = self._expansion(function)
        return self._order(function, state, afters)

    def _order(
        self,
        function: FunctionContract,
        state: EffectState,
        afters: dict[CallSiteId, AfterInfo],
    ) -> list["OrderDependence"]:
        results = []
        for call_id, info in state.calls.items():
            if not info.flags.sends_eth:
                continue
            dependence = OrderDependence(function, call_id)
            locks = _locks(info, afters.get(call_id, AfterInfo()))
            # A payment into the function: what the payer receives for it is ordered too
            received = state.consideration if function.payable else frozenset()
            for path in (info.depends | received) - locks:
                if path.root == TOKEN_BALANCES or self._is_released_lock(path, info.facts_at):
                    # A token's balances order the token's transfers, not this payment
                    continue
                lowered = path in info.inverse
                changed_by = {
                    w.function
                    for w in self._front_runners
                    if _changes(w, path, lowered) and not _same_payment(w, function, info)
                }
                if changed_by:
                    dependence.paths[path] = changed_by
            if dependence.paths:
                results.append(dependence)
        return results

    def _with_getter(self, path: AccessPath, functions: frozenset[FunctionContract]) -> set[Target]:
        """The functions, and the public getter of the slot's variable."""
        targets: set[Target] = set(functions)
        root = path.root
        variable = state_variable_of_root(root, self.contract)
        if variable is not None and variable.visibility == "public":
            targets.add(variable)
        return targets

    def _writes_after(
        self,
        hazards: CallSiteHazards,
        after: AfterInfo,
        reentries: ReentrySet,
        held: Facts,
    ) -> None:
        """held: the facts holding during the call, whatever the reentrant calls do. A slot
        among them holds the value A stored before the call, which reentrant calls read as A
        intends (a lock released after the call, a flag enabling the callbacks of a
        protocol): writing it after the call is not stale. A delegatecall of this contract
        with the caller's data runs functions A does not intend: a slot holding A's value at
        the call, written after it, is stale if a state-changing reentry accesses it
        (SAILFISH Fig. 14).

        A write is classified by its path and its provenance (see Provenance): it is stale
        when its value was computed from a slot loaded before the call that a reentry
        writes, or when its path was read before the call and a reentry accesses it, unless
        the accesses commute. A read before the call of a slot that a condition loaded and
        checked again after the call, on every path to the write, does not count, unless the
        call depends on the slot (it sent or computed what the read before allowed)."""
        writes_after = self._writes_index(after.writes)
        reads_before = self._keys_index(hazards.info.reads_before.access_keys)
        depends = hazards.info.depends
        updates = _recurring_updates(hazards.info, after)
        observed = frozenset(r.path for r in after.reads)
        # Slots the function itself wrote before the call: a reentry reads its update. The
        # callee's own writes may come after it calls back (ERC777 runs the sender's hook
        # before moving the balances)
        written = frozenset(k.path for k in hazards.info.writes_before.access_keys)
        updated = written - hazards.info.written_during
        benign: list[Access] = []
        for path, writes in writes_after.groups.items():
            if hazards.info.flags.self_delegate and path in hazards.info.facts_at:
                self._pending_write(hazards, path, writes, reentries)
                continue
            if path in held or self._is_released_lock(path, hazards.info.facts_at):
                continue
            if path.root == TOKEN_BALANCES:
                # The token moves its balances: the function writes nothing of its own
                continue
            for provenance, group in _by_provenance(writes).items():
                if _infeasible_after(provenance, hazards.info, reentries, writes_after):
                    continue
                plain = [w.plain for w in group]
                rechecked = _revalidated(provenance.rechecked, depends)
                kind = self._write_hazard(
                    path,
                    provenance,
                    (rechecked, updates, observed, updated),
                    (writes_after, reads_before),
                    reentries,
                    hazards.info.flags.sends_eth,
                )
                if kind is _WriteHazard.STALE:
                    targets = frozenset(self._stale_targets(path, provenance, reentries, observed))
                    for write in plain:
                        hazards.stale_writes[write] = targets
                elif kind is _WriteHazard.BENIGN:
                    viewers = frozenset(self._half_updated_viewers(path, hazards.info, reentries))
                    for write in plain if viewers else []:
                        hazards.read_only[write] = viewers
                    if not viewers:
                        benign.extend(plain)
                elif kind is _WriteHazard.OBSERVED:
                    viewers = frozenset(self._with_getter(path, reentries.observers(path)))
                    for write in plain if viewers else []:
                        hazards.read_only[write] = viewers
        if not reentries.changes_state:
            # No reentrant call changes state (a lock held): a write after the call is no
            # reentrancy, even a benign one
            hazards.benign_writes = frozenset()
            return
        # All the writes are benign in the common case: share the set of writes after the call
        shared = len(benign) == len(after.writes) and all(
            w.provenance == NO_PROVENANCE for w in after.writes
        )
        hazards.benign_writes = after.writes if shared else frozenset(benign)

    def _write_hazard(
        self,
        path: AccessPath,
        provenance: Provenance,
        slots: tuple[
            frozenset[AccessPath],
            frozenset[AccessPath],
            frozenset[AccessPath],
            frozenset[AccessPath],
        ],
        indexes: tuple["_PathIndex[Access]", "_PathIndex[AccessKey]"],
        reentries: ReentrySet,
        sends_eth: bool,
    ) -> "_WriteHazard":
        """slots: those rechecked after the call, those updated in a loop, those read after
        the call, and those written before it; sends_eth: the call sends ether."""
        rechecked, updates, observed, updated = slots
        writes_after, reads_before = indexes
        # A source the function updated before the call: a reentry sees the update, as if
        # it ran after the function (TokenVesting: claimed += x; call; supply += x)
        if reentries.stale_source(path, provenance.stale - updated, observed):
            return _WriteHazard.STALE
        if sends_eth and reentries.balance_readers(path):
            # The ether sent left before the reentry point: a reentry reading the balance
            # runs after that part of A, and its write of path before A's
            return _WriteHazard.STALE
        # A read of what the function itself wrote is no read of the shared state
        pre = reads_before.kinds(path, rechecked, updates) - {AccessKind.READ_OWN}
        if not pre:
            # Another contract's write the analyzed code never read is that contract's own
            if isinstance(path.root, RemoteRoot):
                return _WriteHazard.NONE
            return _WriteHazard.BENIGN
        # Some state-changing reentry accessing the path does not commute with the write
        # (see _pre_post_commute), and the write does not revalidate the check
        if reentries.relevant(path):
            post = writes_after.kinds(path)
            if not _revalidates(pre, post) and (
                not _pre_post_commute(pre, post) or reentries.noncommuting(path, pre, post)
            ):
                return _WriteHazard.STALE
        return _WriteHazard.OBSERVED

    def _half_updated_viewers(
        self, path: AccessPath, info: CallInfo, reentries: ReentrySet
    ) -> set[Target]:
        """Views reading the slot written after the call and a slot written before it: during
        the call they observe the state half updated (the Curve pattern), whether or not the
        function read the slot before."""
        before = self._keys_index(info.writes_before.access_keys)
        if not before.groups:
            return set()
        viewers: set[FunctionContract] = set()
        for reentry in reentries:
            if not _observes(reentry) or not reentry.accesses(path):
                continue
            keys = reentry.state.reads.access_keys
            if any(not k.path.may_alias(path) and before.aliasing(k.path) for k in keys):
                viewers.add(reentry.function)
        return self._with_getter(path, frozenset(viewers)) if viewers else set()

    def _is_released_lock(self, path: AccessPath, facts: Facts) -> bool:
        """A bitmask lock restored after the call, or a slot that holds the same value
        whoever writes it, and already held it at the call (facts: those at the call): a
        constant the function wrote before the call, or an address picked on deployment (a
        resolver's answer, or by the code at fixed addresses). Writing it after the call, or
        another user writing it first, changes nothing; a constant only set later (a public
        initializer) is still a change from its initial value."""
        root = path.root
        if not isinstance(root, StateRoot):
            return False
        variable = root.variable
        if self._summaries.is_restored_lock(variable):
            return True
        value = self._summaries.fixed_value(variable)
        if not isinstance(value, tuple):
            return False
        return value[0] in ("call", "network") or path in facts

    def _pending_write(
        self,
        hazards: CallSiteHazards,
        path: AccessPath,
        writes: list[Access],
        reentries: ReentrySet,
    ) -> None:
        """A write after the call of a slot holding A's value during the call."""
        targets = reentries.relevant(path)
        if not targets:
            return
        functions = frozenset(self._with_getter(path, frozenset(r.function for r in targets)))
        for write in writes:
            hazards.stale_writes[write.plain] = functions

    def _stale_targets(
        self,
        path: AccessPath,
        provenance: Provenance,
        reentries: ReentrySet,
        observed: frozenset[AccessPath],
    ) -> set[Target]:
        """The reentries accessing the written path, and those writing a slot the written
        value was computed from."""
        targets = self._with_getter(path, reentries.targets(path))
        for source in provenance.stale:
            targets |= reentries.source_writers(path, source, observed)
        return targets | reentries.balance_readers(path)

    def _reads_after(
        self, hazards: CallSiteHazards, after: AfterInfo, reentries: ReentrySet
    ) -> None:
        """Destructive reads, classified per path like the writes."""
        stale = _PathIndex(hazards.stale_writes)
        reads_before = self._keys_index(hazards.info.reads_before.access_keys)
        feeding = _by_path(read for read in after.reads if read.feeds_call)
        for path, reads in feeding.items():
            if (
                stale.aliasing(path)
                or not reads_before.kinds(path) - {AccessKind.READ_OWN}
                or self._is_released_lock(path, hazards.info.facts_at)
            ):
                continue
            writers: frozenset[Target] = frozenset(reentries.writers(path))
            for read in reads if writers else []:
                hazards.destructive_reads[read] = writers

    def _keys_index(self, keys: frozenset[AccessKey]) -> "_PathIndex[AccessKey]":
        """The index of the reads before a call, shared by the calls with the same reads
        before them (with its answers per path)."""
        index = self._key_indexes.get(keys)
        if index is None:
            index = _PathIndex(keys)
            self._key_indexes[keys] = index
        return index

    def _writes_index(self, writes: frozenset[Access]) -> "_PathIndex[Access]":
        """The index of the writes after a call, shared by the calls with the same writes."""
        index = self._write_indexes.get(writes)
        if index is None:
            index = _PathIndex(writes)
            self._write_indexes[writes] = index
        return index


class _WriteHazard(Enum):
    STALE = "stale"
    BENIGN = "benign"
    # Read before the call, not exploited: read-only reentrancy if a view observes it
    OBSERVED = "observed"
    NONE = "none"


def _recurring_updates(info: CallInfo, after: AfterInfo) -> frozenset[AccessPath]:
    """Slots read by the same relative update (x += a) before and after the call: a loop.
    The update before the call was complete before it, and the value it read fed only
    itself."""
    updates = [r for r in after.reads if r.kind is AccessKind.READ_UPDATE]
    if not updates:
        return frozenset()
    before = info.reads_before.occurrences()
    return frozenset(r.path for r in updates if r in before)


def _infeasible_after(
    provenance: Provenance,
    info: CallInfo,
    reentries: ReentrySet,
    writes_after: "_PathIndex[Access]",
) -> bool:
    """The write happens under `slot == c` while the call happens under `slot != c` (or
    the reverse), and nothing can change the slot in between: no reentry writes it, and
    the function's writes of it after the call all happen under the same contradiction
    (`if (proxy == 0) { ...; proxy = new P(); }` after a call made only when proxy != 0)."""
    for path, constant, equal in provenance.guards:
        if (path, constant, not equal) not in info.branch_at or reentries.write(path):
            continue
        guard = (path, constant, equal)
        if all(guard in w.provenance.guards for w in writes_after.aliasing(path)):
            return True
    return False


def _revalidated(
    rechecked: frozenset[AccessPath], depends: frozenset[AccessPath]
) -> frozenset[AccessPath]:
    """The slots rechecked after a call that the call does not depend on."""
    if not rechecked:
        return rechecked
    return frozenset(r for r in rechecked if not any(r.may_alias(d) for d in depends))


def _by_provenance(writes: Iterable[Access]) -> dict[Provenance, list[Access]]:
    grouped: dict[Provenance, list[Access]] = {}
    for write in writes:
        grouped.setdefault(write.provenance, []).append(write)
    return grouped


def _by_path[A: (Access, AccessKey)](accesses: Iterable[A]) -> dict[AccessPath, list[A]]:
    """Accesses grouped by path: many accesses (chains) share one path."""
    grouped: dict[AccessPath, list[A]] = {}
    for access in accesses:
        grouped.setdefault(access.path, []).append(access)
    return grouped


def _locks(info: CallInfo, after: AfterInfo) -> frozenset[AccessPath]:
    """Slots set to a constant before the call and written again after it, as locks are."""
    return frozenset(
        path for path in info.facts_at if any(path.may_alias(w.path) for w in after.writes)
    )


def _same_payment(writer: Reentry, function: FunctionContract, info: CallInfo) -> bool:
    """The writer is the paying function itself, and the recipient does not depend on who
    calls it (refund(investor)): running it first makes the same payment to the same
    address, which the second run then does not repeat."""
    return writer.function is function and info.flags.fixed_recipient


def _changes(writer: Reentry, path: AccessPath, lowered: bool) -> bool:
    """The writer may change the slot in a way that lowers or redirects a payment: lowered,
    the payment is lower when the slot is higher (a divisor), and an increment lowers it."""
    writes = [a for a in writer.state.writes.access_keys if a.path.may_alias(path)]
    return any(lowered or a.kind is not AccessKind.WRITE_INCREMENT for a in writes)


def _is_view(function: Function) -> bool:
    return function.view or function.pure


def _observes(reentry: Reentry) -> bool:
    """The reentered function returns data without changing state: a view, in effect."""
    return not reentry.changes_state and bool(reentry.function.returns)


def _eth_calls_before(
    eth_calls: frozenset[CallSiteId], follows: Occurrences, after: AfterInfo
) -> dict[Access | EventAccess, set[CallSiteId]]:
    """The calls sending ether that each write or event after a call follows (only for those
    following one: a missing item has none)."""
    result: dict[Access | EventAccess, set[CallSiteId]] = {}
    if not eth_calls:
        return result
    for item in (*after.writes, *after.events):
        key = item.plain if isinstance(item, Access) else item
        before = follows.get(key, frozenset()) & eth_calls
        if before:
            result[key] = set(before)
    return result


def _plain_occurrences(follows: Occurrences) -> Occurrences:
    """The calls each access follows, whatever its provenance (the provenance of a write
    differs between the calls it follows)."""
    if all(not isinstance(i, Access) or i.provenance == NO_PROVENANCE for i in follows):
        return follows
    plain: Occurrences = {}
    for item, calls in follows.items():
        key = item.plain if isinstance(item, Access) else item
        current = plain.get(key)
        plain[key] = calls if current is None else current | calls
    return plain


def _contexts(compilation_unit: SlitherCompilationUnit) -> list[Contract]:
    return [c for c in compilation_unit.contracts if not c.is_interface and not c.is_library]


@dataclass(frozen=True)
class _Cache:
    hazards: dict[FunctionContract, dict[CallSiteId, CallSiteHazards]]
    dependencies: dict[FunctionContract, dict[CallSiteId, OrderDependence]]


# The hazards of every call site of the unit's contracts (the reentrancy detectors)
REENTRANCY_HAZARDS: Analysis[_Cache] = Analysis(
    "reentrancy-hazards", lambda unit: _analyze_unit(unit)
)


def _unit_cache(compilation_unit: SlitherCompilationUnit) -> _Cache:
    return compilation_unit.analyses.get(REENTRANCY_HAZARDS)


def order_dependencies(
    compilation_unit: SlitherCompilationUnit,
) -> dict[FunctionContract, dict[CallSiteId, OrderDependence]]:
    """Transaction order dependencies of every entry point, merged over inheriting contracts."""
    return _unit_cache(compilation_unit).dependencies


def reentrancy_hazards(
    compilation_unit: SlitherCompilationUnit,
) -> dict[FunctionContract, dict[CallSiteId, CallSiteHazards]]:
    """Hazards of every entry point, merged over the contracts that inherit it."""
    return _unit_cache(compilation_unit).hazards


def _analyze_unit(compilation_unit: SlitherCompilationUnit) -> _Cache:
    """Compute the hazards and the order dependencies of every entry point together: both
    come from one expansion of each entry point's accesses."""
    hazards: dict[FunctionContract, dict[CallSiteId, CallSiteHazards]] = {}
    orders: dict[FunctionContract, dict[CallSiteId, OrderDependence]] = {}
    # Shared by every contract: library functions are called with the same contexts from all
    # the contracts using them
    summaries = EffectSummaries()
    for contract in _contexts(compilation_unit):
        analysis = ContractReentrancy(contract, summaries)
        for function in analysis.entries:
            by_call = hazards.setdefault(function, {})
            dependencies = orders.setdefault(function, {})
            found = analysis.analyze(function)
            ordered = analysis.order_dependencies(function)
            analysis.forget(function)
            for hazard in found:
                if hazard.call_id in by_call:
                    by_call[hazard.call_id].merge(hazard)
                else:
                    by_call[hazard.call_id] = hazard
            for dependence in ordered:
                if dependence.call_id in dependencies:
                    dependencies[dependence.call_id].merge(dependence)
                else:
                    dependencies[dependence.call_id] = dependence
    # Both queries are answered: the summaries are not needed anymore
    summaries.release()
    return _Cache(hazards, orders)
