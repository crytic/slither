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

Accesses and events are kept in logs (see Log) that reference the callee logs they come
from through the call site, instead of copies of every callee access with the call
prefixed onto its node chain. Appending a callee is then constant time, whatever the
number of call chains below it, and the chains (and the calls each access follows) are
expanded only when the hazards of an entry point are computed.
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import TYPE_CHECKING

from slither.analyses.access_path import TOP, AccessPath, Const, RemoteRoot, StateRoot, Sym
from slither.analyses.reentrancy.framework import Domain
from slither.analyses.reentrancy.values import CallSiteId, Stored, SymValue, Unchanged, key_of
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


Item = Access | EventAccess


@dataclass(frozen=True, slots=True)
class AccessKey:
    """What the hazards decide on: an access without the chain of nodes leading to it."""

    path: AccessPath
    kind: AccessKind
    feeds_call: bool = False


def remote_path(path: AccessPath, instance: SymValue) -> AccessPath:
    """A state variable's path in the instance of its contract the caller called."""
    root = path.root
    assert isinstance(root, StateRoot)
    return AccessPath(RemoteRoot(root.variable, key_of(instance)), path.steps, path.truncated)


@dataclass(frozen=True, slots=True)
class _Local:
    """An access or event of the analyzed function, after the calls active when it happened."""

    item: Item
    active: frozenset[CallSiteId]


@dataclass(frozen=True, slots=True)
class _Via:
    """Every access or event of a callee's log, through call (None for a modifier body):
    its chains prefixed by the call's node, its calls renamed as calls of the caller, and
    after the caller's calls active at the call."""

    call: Operation | None
    log: "Log"
    active: frozenset[CallSiteId]


@dataclass(frozen=True, slots=True)
class _Remote:
    """The state-variable accesses of a function of another contract called at node, as
    accesses of the called instance's storage, after the caller's active calls."""

    node: Node
    log: "Log"
    instance: SymValue
    feeds_call: bool
    active: frozenset[CallSiteId]


_Atom = _Local | _Via | _Remote
Occurrences = dict[Item, frozenset[CallSiteId]]


class Log:
    """A set of accesses (or events), each with the calls it may happen after.

    The log is a flat set of atoms: local accesses, and references to callee logs through
    a call site (_Via, _Remote). Logs are immutable and compared by their atoms, so the
    fixpoint of a function terminates as before: atoms are drawn from the function's nodes,
    its active call sets and the (memoized) summaries of its callees.
    """

    __slots__ = ("_access_keys", "_keys", "atoms")

    def __init__(self, atoms: frozenset[_Atom] = frozenset()) -> None:
        self.atoms = atoms
        self._keys: frozenset[AccessKey | EventCall] | None = None
        self._access_keys: frozenset[AccessKey] | None = None

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Log) and (self.atoms is other.atoms or self.atoms == other.atoms)

    def __hash__(self) -> int:
        return hash(self.atoms)

    def __bool__(self) -> bool:
        """Whether the log has any access or event (an atom may stand for none)."""
        return bool(self.keys)

    def union(self, other: "Log") -> "Log":
        if not other.atoms or other.atoms is self.atoms:
            return self
        if not self.atoms:
            return other
        if other.atoms <= self.atoms:
            return self
        return Log(self.atoms | other.atoms)

    def add(self, atoms: Iterable[_Atom]) -> "Log":
        return self.union(Log(frozenset(atoms)))

    @property
    def keys(self) -> "frozenset[AccessKey | EventCall]":
        """The accesses without their chains (AccessKey), or the events (EventCall)."""
        if self._keys is None:
            keys: set[AccessKey | EventCall] = set()
            for atom in self.atoms:
                if isinstance(atom, _Local):
                    keys.add(_key(atom.item))
                elif isinstance(atom, _Via):
                    keys |= atom.log.keys
                else:
                    keys |= _remote_keys(atom)
            accesses = frozenset(k for k in keys if isinstance(k, AccessKey))
            if len(accesses) == len(keys):
                # A log of accesses: one set for both
                self._access_keys = accesses
                self._keys = accesses
            else:
                self._keys = frozenset(keys)
        return self._keys

    @property
    def access_keys(self) -> frozenset[AccessKey]:
        """The keys of a log of accesses (not events)."""
        if self._access_keys is None:
            self._access_keys = frozenset(k for k in self.keys if isinstance(k, AccessKey))
        return self._access_keys

    def paths_from(self, node: Node, since: "Log") -> Iterator[AccessPath]:
        """Paths of the accesses recorded at node (directly or through a call it makes) since
        the log was since."""
        for atom in self.atoms - since.atoms:
            if isinstance(atom, _Local):
                if atom.item.chain and atom.item.chain[0] is node and isinstance(atom.item, Access):
                    yield atom.item.path
            elif isinstance(atom, _Via):
                if atom.call is not None and atom.call.node is node:
                    yield from (k.path for k in atom.log.keys if isinstance(k, AccessKey))
            elif atom.node is node:
                yield from (k.path for k in _remote_keys(atom))

    def occurrences(self, memo: dict[int, Occurrences] | None = None) -> Occurrences:
        """Each access or event with its chain, and the calls it may happen after."""
        memo = {} if memo is None else memo
        cached = memo.get(id(self))
        if cached is not None:
            return cached
        result: Occurrences = {}
        for atom in self.atoms:
            if isinstance(atom, _Local):
                _add(result, atom.item, atom.active)
            elif isinstance(atom, _Via):
                _expand_via(atom, memo, result)
            else:
                _expand_remote(atom, memo, result)
        memo[id(self)] = result
        return result


EMPTY_LOG = Log()


def _key(item: Item) -> "AccessKey | EventCall":
    if isinstance(item, EventAccess):
        return item.event
    return AccessKey(item.path, item.kind, item.feeds_call)


def _remote_keys(atom: _Remote) -> frozenset[AccessKey]:
    return frozenset(
        AccessKey(remote_path(k.path, atom.instance), k.kind, atom.feeds_call)
        for k in atom.log.keys
        if isinstance(k, AccessKey) and isinstance(k.path.root, StateRoot)
    )


def _add(result: Occurrences, item: Item, calls: frozenset[CallSiteId]) -> None:
    current = result.get(item)
    result[item] = calls if current is None else current | calls


def _expand_via(atom: _Via, memo: dict[int, Occurrences], result: Occurrences) -> None:
    call = atom.call
    renamed: dict[frozenset[CallSiteId], frozenset[CallSiteId]] = {}
    for item, calls in atom.log.occurrences(memo).items():
        if call is None:
            _add(result, item, calls | atom.active)
            continue
        mapped = renamed.get(calls)
        if mapped is None:
            mapped = frozenset((call,) + c for c in calls) | atom.active
            renamed[calls] = mapped
        _add(result, item.prefixed(call.node), mapped)


def _expand_remote(atom: _Remote, memo: dict[int, Occurrences], result: Occurrences) -> None:
    for item in atom.log.occurrences(memo):
        if isinstance(item, Access) and isinstance(item.path.root, StateRoot):
            path = remote_path(item.path, atom.instance)
            remote = Access(path, (atom.node,) + item.chain, item.kind, atom.feeds_call)
            _add(result, remote, atom.active)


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
    reads_before: Log
    facts_at: Facts
    active_before: frozenset[CallSiteId]
    # Slots the call's target, value or arguments, or the conditions leading to it, depend on
    depends: frozenset[AccessPath] = frozenset()

    def join(self, other: "CallInfo") -> "CallInfo":
        return CallInfo(
            self.flags,
            self.reads_before.union(other.reads_before),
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
    # Each access and event with the calls it may happen after (see Log)
    reads: Log = EMPTY_LOG
    writes: Log = EMPTY_LOG
    events: Log = EMPTY_LOG
    active: frozenset[CallSiteId] = frozenset()
    calls: dict[CallSiteId, CallInfo] = field(default_factory=dict)
    facts: Facts = field(default_factory=dict)
    # The value last written to a slot on every path since the last external call, when it
    # is not a fact (must): a reentrant call may write the slot again
    stores: dict[AccessPath, SymValue] = field(default_factory=dict)
    env: dict[Variable, SymValue] = field(default_factory=dict)
    refs: dict[Variable, frozenset[AccessPath]] = field(default_factory=dict)
    returned: SymValue | None = None
    # The storage locations of the storage pointer the function returns (may)
    returned_refs: frozenset[AccessPath] = frozenset()
    # Slots checked unchanged since before each active call, on every path (must)
    verified: dict[CallSiteId, frozenset[AccessPath]] = field(default_factory=dict)
    # Slots read by the conditions evaluated so far (may)
    conditions: frozenset[AccessPath] = frozenset()

    def copy(self) -> "Self":
        return replace(
            self,
            calls=dict(self.calls),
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

    def as_summary(self) -> "Self":
        """The state as a summary: what its callers use, without the function's locals (the
        values and storage locations of its variables, and the values it stored)."""
        if self.env or self.refs or self.stores:
            return replace(self, env={}, refs={}, stores={})
        return self

    def occurrences(self) -> Occurrences:
        """Every access and event with its chain and the calls it may happen after."""
        memo: dict[int, Occurrences] = {}
        result: Occurrences = {}
        for log in (self.reads, self.writes, self.events):
            for item, calls in log.occurrences(memo).items():
                _add(result, item, calls)
        return result

    @property
    def after(self) -> dict[CallSiteId, AfterInfo]:
        """The accesses and events after each call."""
        return after_infos(self.occurrences())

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
            reads=self.reads.union(other.reads),
            writes=self.writes.union(other.writes),
            events=self.events.union(other.events),
            active=self.active | other.active,
            calls=self._join_calls(other),
            facts=meet_facts(self.facts, other.facts),
            stores={p: x for p, x in self.stores.items() if other.stores.get(p) == x},
            env={v: x for v, x in self.env.items() if other.env.get(v) == x},
            refs=self._join_refs(other),
            returned=_join_values(self.returned, other.returned),
            returned_refs=self.returned_refs | other.returned_refs,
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
        active = self.active
        self.reads = self.reads.add(_Local(a, active) for a in accesses if a.kind.is_read)
        self.writes = self.writes.add(_Local(a, active) for a in accesses if not a.kind.is_read)
        self.events = self.events.add(_Local(e, active) for e in events)

    def add_remote(
        self, node: Node, callee: "EffectState", observed: bool, instance: SymValue, feeds: bool
    ) -> frozenset[AccessKey]:
        """Record the storage accesses of a function of another contract called at node (its
        reads only if observed) as accesses of the instance's storage; return them."""
        written = _Remote(node, callee.writes, instance, feeds, self.active)
        remote = _remote_keys(written)
        if remote:
            self.writes = self.writes.add((written,))
        if observed:
            read = _Remote(node, callee.reads, instance, feeds, self.active)
            read_keys = _remote_keys(read)
            if read_keys:
                self.reads = self.reads.add((read,))
                remote |= read_keys
        return remote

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
        Return the callee's return value. The callee's accesses are referenced, not copied.
        """
        if not callee.reachable:
            self.reachable = False
            return None
        active_at_call = self.active
        renamed: dict[CallSiteId, CallSiteId] = {}

        def call_id(c: CallSiteId) -> CallSiteId:
            if call is None:
                return c
            name = renamed.get(c)
            if name is None:
                name = (call,) + c
                renamed[c] = name
            return name

        for callee_id, info in callee.calls.items():
            self._append_call(call_id(callee_id), info, call, call_id)
        self.reads = self.reads.add(_via(call, callee.reads, active_at_call))
        self.writes = self.writes.add(_via(call, callee.writes, active_at_call))
        self.events = self.events.add(_via(call, callee.events, active_at_call))
        self.active |= {call_id(c) for c in callee.active}
        for callee_id, paths in callee.verified.items():
            self.verified[call_id(callee_id)] = paths
        self.conditions |= callee.conditions
        self.facts = dict(callee.facts)
        self.kill_stores(key.path for key in callee.writes.access_keys)
        return _rebased(callee.returned, call_id, active_at_call)

    def _append_call(
        self,
        new_id: CallSiteId,
        info: CallInfo,
        call: Operation | None,
        call_id: Callable[[CallSiteId], CallSiteId],
    ) -> None:
        appended = CallInfo(
            info.flags,
            self.reads.add(_via(call, info.reads_before, frozenset())),
            # The callee summary's facts are not modified: share them
            info.facts_at,
            self.active | frozenset(call_id(c) for c in info.active_before),
            self.conditions | info.depends,
        )
        current = self.calls.get(new_id)
        self.calls[new_id] = appended if current is None else current.join(appended)
        self.stores = {}


def _via(call: Operation | None, log: Log, active: frozenset[CallSiteId]) -> tuple[_Atom, ...]:
    return (_Via(call, log, active),) if log else ()


def after_infos(occurrences: Occurrences) -> dict[CallSiteId, AfterInfo]:
    """The accesses and events after each call, from the calls each one follows."""
    reads: dict[CallSiteId, set[Access]] = {}
    writes: dict[CallSiteId, set[Access]] = {}
    events: dict[CallSiteId, set[EventAccess]] = {}
    for item, calls in occurrences.items():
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
