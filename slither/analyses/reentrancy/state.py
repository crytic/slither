"""Abstract state of the reentrancy effect analysis.

At a program point the state records, for the paths that reach it:
- the storage accesses performed so far (may),
- the external call sites executed so far (may), and for each call site the
  accesses done before it, the constant storage facts that held when it was
  made (must) and the accesses and events after it,
- constant facts about storage (must) used to prune infeasible branches,
- the values stored in storage slots since the last external call (must), which later
  loads read instead of the value the slot held before,
- the symbolic value of local variables and the storage location of
  references and storage pointers.

The state is closed under composition: the exit state of a callee, computed
from an empty state, can be appended to a caller state (see EffectState.append).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING

from slither.analyses.access_path import TOP, AccessPath, Const, Sym
from slither.analyses.reentrancy.framework import Domain
from slither.analyses.reentrancy.values import CallSiteId, Stored, SymValue, Unchanged
from slither.core.cfg.node import Node
from slither.core.variables.variable import Variable
from slither.slithir.operations.event_call import EventCall
from slither.slithir.operations.operation import Operation

if TYPE_CHECKING:
    from typing_extensions import Self


class AccessKind(Enum):
    READ = "read"
    # The value is only compared as the larger side (x >= a, a < x)
    READ_LOWER_BOUND = "read_lower_bound"
    # The value is only used by a relative update of the same slot (x += a)
    READ_UPDATE = "read_update"
    WRITE = "write"
    WRITE_INCREMENT = "write_increment"
    WRITE_DECREMENT = "write_decrement"
    # A checked subtraction: it reverts unless the slot still holds the amount
    WRITE_DECREMENT_CHECKED = "write_decrement_checked"

    @property
    def is_read(self) -> bool:
        return self in (AccessKind.READ, AccessKind.READ_LOWER_BOUND, AccessKind.READ_UPDATE)


@dataclass(frozen=True, slots=True)
class Access:
    path: AccessPath
    # The node in the analyzed function first, the node doing the access last
    chain: tuple[Node, ...]
    kind: AccessKind
    # The access happens in a node that also makes an external call or sends ether
    feeds_call: bool = False
    # Accesses are hashed far more often than built (sets and maps of accesses)
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_hash", hash((self.path, self.chain, self.kind, self.feeds_call)))

    def __hash__(self) -> int:
        return self._hash

    @property
    def node(self) -> Node:
        return self.chain[0]

    def prefixed(self, node: Node) -> "Access":
        return Access(self.path, (node,) + self.chain, self.kind, self.feeds_call)


@dataclass(frozen=True, slots=True)
class EventAccess:
    event: EventCall
    chain: tuple[Node, ...]
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_hash", hash((self.event, self.chain)))

    def __hash__(self) -> int:
        return self._hash

    def prefixed(self, node: Node) -> "EventAccess":
        return EventAccess(self.event, (node,) + self.chain)


# A known value: a constant, or a symbol fixed for the transaction such as this
Fact = Const | Sym
Facts = dict[AccessPath, Fact]


def meet_facts(left: Facts, right: Facts) -> Facts:
    return {path: value for path, value in left.items() if right.get(path) == value}


def kill_facts(facts: Facts, written: AccessPath) -> Facts:
    return {path: value for path, value in facts.items() if not path.may_alias(written)}


@dataclass(frozen=True)
class CallFlags:
    # Can reenter with enough gas to change state
    callback: bool
    # Can reenter only if the gas stipend becomes larger (send, transfer, gas: 2300)
    limited_gas: bool
    sends_eth: bool


@dataclass
class CallInfo:
    flags: CallFlags
    reads_before: frozenset[Access]
    facts_at: Facts
    active_before: frozenset[CallSiteId]
    # Slots the call's target, value or arguments, or the conditions leading to it, depend on
    depends: frozenset[AccessPath] = frozenset()

    def join(self, other: "CallInfo") -> "CallInfo":
        return CallInfo(
            self.flags,
            self.reads_before | other.reads_before,
            meet_facts(self.facts_at, other.facts_at),
            self.active_before | other.active_before,
            self.depends | other.depends,
        )


@dataclass(frozen=True)
class AfterInfo:
    reads: frozenset[Access] = frozenset()
    writes: frozenset[Access] = frozenset()
    events: frozenset[EventAccess] = frozenset()

    def join(self, other: "AfterInfo") -> "AfterInfo":
        return AfterInfo(
            self.reads | other.reads, self.writes | other.writes, self.events | other.events
        )


def _rebased(
    value: SymValue | None,
    rename: Callable[[CallSiteId], CallSiteId],
    active: frozenset[CallSiteId],
) -> SymValue | None:
    """A callee's value in its caller: the calls it names get the caller's ids, and a value
    read from storage also follows the caller's calls active when the callee was called."""
    if isinstance(value, Stored):
        return Stored(value.path, active | frozenset(rename(c) for c in value.epoch))
    if isinstance(value, Unchanged):
        return Unchanged(value.path, frozenset(rename(c) for c in value.calls))
    return value


def _join_values(left: SymValue | None, right: SymValue | None) -> SymValue | None:
    if left is None:
        return right
    if right is None or left == right:
        return left
    return TOP


@dataclass
class EffectState(Domain):
    reachable: bool = False
    reads: frozenset[Access] = frozenset()
    writes: frozenset[Access] = frozenset()
    events: frozenset[EventAccess] = frozenset()
    active: frozenset[CallSiteId] = frozenset()
    calls: dict[CallSiteId, CallInfo] = field(default_factory=dict)
    # The calls each access and event may happen after: the active calls when it happened,
    # on some path. The accesses after a call are derived from it (see after)
    after_calls: dict[Access | EventAccess, frozenset[CallSiteId]] = field(default_factory=dict)
    facts: Facts = field(default_factory=dict)
    # The value last written to a slot on every path since the last external call, when it
    # is not a fact (must): a reentrant call may write the slot again
    stores: dict[AccessPath, SymValue] = field(default_factory=dict)
    env: dict[Variable, SymValue] = field(default_factory=dict)
    refs: dict[Variable, frozenset[AccessPath]] = field(default_factory=dict)
    returned: SymValue | None = None
    # Slots checked unchanged since before each active call, on every path (must)
    verified: dict[CallSiteId, frozenset[AccessPath]] = field(default_factory=dict)
    # Slots read by the conditions evaluated so far (may)
    conditions: frozenset[AccessPath] = frozenset()

    def copy(self) -> "Self":
        return replace(
            self,
            calls=dict(self.calls),
            after_calls=dict(self.after_calls),
            facts=dict(self.facts),
            stores=dict(self.stores),
            env=dict(self.env),
            refs=dict(self.refs),
            verified=dict(self.verified),
        )

    def _join_verified(self, other: "EffectState") -> dict[CallSiteId, frozenset[AccessPath]]:
        verified = dict(other.verified)
        for call_id, paths in self.verified.items():
            verified[call_id] = paths & other.verified[call_id] if call_id in verified else paths
        return verified

    def verify(self, check: Unchanged) -> None:
        for call_id in self.active:
            if call_id in check.calls:
                self.verified[call_id] = self.verified.get(call_id, frozenset()) | {check.path}

    def _join_calls(self, other: "EffectState") -> dict[CallSiteId, CallInfo]:
        calls = dict(self.calls)
        for call_id, info in other.calls.items():
            calls[call_id] = calls[call_id].join(info) if call_id in calls else info
        return calls

    def _join_after(
        self, other: "EffectState"
    ) -> dict[Access | EventAccess, frozenset[CallSiteId]]:
        after = dict(self.after_calls)
        for item, calls in other.after_calls.items():
            current = after.get(item)
            after[item] = calls if current is None else current | calls
        return after

    @property
    def after(self) -> dict[CallSiteId, AfterInfo]:
        """The accesses and events after each call (computed from after_calls)."""
        reads: dict[CallSiteId, set[Access]] = {}
        writes: dict[CallSiteId, set[Access]] = {}
        events: dict[CallSiteId, set[EventAccess]] = {}
        for item, calls in self.after_calls.items():
            for call_id in calls:
                if isinstance(item, EventAccess):
                    events.setdefault(call_id, set()).add(item)
                elif item.kind.is_read:
                    reads.setdefault(call_id, set()).add(item)
                else:
                    writes.setdefault(call_id, set()).add(item)
        return {
            call_id: AfterInfo(
                frozenset(reads.get(call_id, ())),
                frozenset(writes.get(call_id, ())),
                frozenset(events.get(call_id, ())),
            )
            for call_id in reads.keys() | writes.keys() | events.keys()
        }

    def _join_refs(self, other: "EffectState") -> dict[Variable, frozenset[AccessPath]]:
        refs = dict(self.refs)
        for variable, paths in other.refs.items():
            refs[variable] = refs.get(variable, frozenset()) | paths
        return refs

    def join(self, other: "Self") -> bool:
        if not other.reachable:
            return False
        if not self.reachable:
            self.__dict__.update(other.copy().__dict__)
            return True
        joined = EffectState(
            reachable=True,
            reads=self.reads | other.reads,
            writes=self.writes | other.writes,
            events=self.events | other.events,
            active=self.active | other.active,
            calls=self._join_calls(other),
            after_calls=self._join_after(other),
            facts=meet_facts(self.facts, other.facts),
            stores={p: x for p, x in self.stores.items() if other.stores.get(p) == x},
            env={v: x for v, x in self.env.items() if other.env.get(v) == x},
            refs=self._join_refs(other),
            returned=_join_values(self.returned, other.returned),
            verified=self._join_verified(other),
            conditions=self.conditions | other.conditions,
        )
        if joined == self:
            return False
        self.__dict__.update(joined.__dict__)
        return True

    def add_accesses(self, accesses: frozenset[Access], events: frozenset[EventAccess]) -> None:
        """Record accesses done at the current point, after every active call."""
        if not accesses and not events:
            return
        reads = frozenset(a for a in accesses if a.kind.is_read)
        writes = accesses - reads
        self.reads |= reads
        self.writes |= writes
        self.events |= events
        active = self.active
        if not active:
            return
        after = self.after_calls
        for item in (*accesses, *events):
            current = after.get(item)
            after[item] = active if current is None else current | active

    def kill_store(self, written: AccessPath) -> None:
        self.kill_stores((written,))

    def kill_stores(self, written: Iterable[AccessPath]) -> None:
        paths = set(written)
        if not paths or not self.stores:
            return
        self.stores = {
            p: x for p, x in self.stores.items() if not any(p.may_alias(w) for w in paths)
        }

    def add_call(
        self, call_id: CallSiteId, flags: CallFlags, depends: frozenset[AccessPath]
    ) -> None:
        depends = depends | self.conditions
        info = CallInfo(flags, self.reads, dict(self.facts), self.active, depends)
        current = self.calls.get(call_id)
        self.calls[call_id] = info if current is None else current.join(info)
        self.active |= {call_id}
        self.stores = {}
        self.verified[call_id] = frozenset()

    def append(self, callee: "EffectState", call: Operation | None) -> SymValue | None:
        """Append the exit state of a callee analyzed from an empty state.

        call is the operation calling the callee, used to prefix the callee's
        call sites and accesses; None appends a modifier's placeholder body.
        Return the callee's return value.
        """
        if not callee.reachable:
            self.reachable = False
            return None
        node = call.node if call is not None else None
        active_at_call = self.active
        rename = _Renaming(call, node)
        access, call_id = rename.access, rename.call_id

        for callee_id, info in callee.calls.items():
            self._append_call(call_id(callee_id), info, access, call_id)
        after = self.after_calls
        for item, calls in callee.after_calls.items():
            new_item = rename.item(item)
            renamed = rename.calls(calls)
            current = after.get(new_item)
            after[new_item] = renamed if current is None else current | renamed
        events = frozenset(rename.event(e) for e in callee.events)
        self.add_accesses(frozenset(access(a) for a in callee.reads | callee.writes), events)
        self.active |= {call_id(c) for c in callee.active}
        for callee_id, paths in callee.verified.items():
            self.verified[call_id(callee_id)] = paths
        self.conditions |= callee.conditions
        self.facts = dict(callee.facts)
        self.kill_stores(write.path for write in callee.writes)
        return _rebased(callee.returned, call_id, active_at_call)

    def _append_call(
        self,
        new_id: CallSiteId,
        info: CallInfo,
        access: Callable[[Access], Access],
        call_id: Callable[[CallSiteId], CallSiteId],
    ) -> None:
        appended = CallInfo(
            info.flags,
            self.reads | frozenset(access(a) for a in info.reads_before),
            dict(info.facts_at),
            self.active | frozenset(call_id(c) for c in info.active_before),
            self.conditions | info.depends,
        )
        current = self.calls.get(new_id)
        self.calls[new_id] = appended if current is None else current.join(appended)
        self.stores = {}


class _Renaming:
    """A callee's accesses and call sites as seen from its caller, each computed once.

    call is the operation calling the callee and node its node; None for a modifier's body,
    which keeps the names of the function it wraps."""

    def __init__(self, call: Operation | None, node: Node | None) -> None:
        self._call = call
        self._node = node
        self._accesses: dict[Access, Access] = {}
        self._events: dict[EventAccess, EventAccess] = {}
        self._ids: dict[CallSiteId, CallSiteId] = {}
        self._sets: dict[frozenset[CallSiteId], frozenset[CallSiteId]] = {}

    def access(self, access: Access) -> Access:
        if self._node is None:
            return access
        renamed = self._accesses.get(access)
        if renamed is None:
            renamed = access.prefixed(self._node)
            self._accesses[access] = renamed
        return renamed

    def event(self, event: EventAccess) -> EventAccess:
        if self._node is None:
            return event
        renamed = self._events.get(event)
        if renamed is None:
            renamed = event.prefixed(self._node)
            self._events[event] = renamed
        return renamed

    def item(self, item: Access | EventAccess) -> Access | EventAccess:
        return self.event(item) if isinstance(item, EventAccess) else self.access(item)

    def call_id(self, call_id: CallSiteId) -> CallSiteId:
        if self._call is None:
            return call_id
        renamed = self._ids.get(call_id)
        if renamed is None:
            renamed = (self._call,) + call_id
            self._ids[call_id] = renamed
        return renamed

    def calls(self, calls: frozenset[CallSiteId]) -> frozenset[CallSiteId]:
        if self._call is None:
            return calls
        renamed = self._sets.get(calls)
        if renamed is None:
            renamed = frozenset(self.call_id(c) for c in calls)
            self._sets[calls] = renamed
        return renamed
