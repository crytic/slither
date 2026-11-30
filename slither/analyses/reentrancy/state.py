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

from slither.analyses.access_path import TOP, AccessPath, Const, RemoteRoot, StateRoot, Sym, Top
from slither.analyses.reentrancy.framework import Domain
from slither.analyses.reentrancy.values import (
    PASSED,
    CallSiteId,
    Derived,
    Stored,
    SymValue,
    Unchanged,
    join_values,
    key_of,
)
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
    # The value read is the one the function itself wrote since the last external call
    READ_OWN = "read_own"
    WRITE = "write"
    WRITE_INCREMENT = "write_increment"
    WRITE_DECREMENT = "write_decrement"
    # A checked subtraction: it reverts unless the slot still holds the amount
    WRITE_DECREMENT_CHECKED = "write_decrement_checked"

    @property
    def is_read(self) -> bool:
        return self in _READS


_READS = frozenset(
    {AccessKind.READ, AccessKind.READ_LOWER_BOUND, AccessKind.READ_UPDATE, AccessKind.READ_OWN}
)


@dataclass(frozen=True, slots=True)
class Provenance:
    """What a write knows of the calls it follows (the calls of its log occurrence).

    rechecked: the slots that a condition evaluated after each of those calls, on every
    path, read again (loaded after the call); stale: the slots that the written value was
    computed from and loaded before one of those calls; entry_rechecked: the slots
    rechecked since the entry of the function the write is in, which become the
    rechecked slots of the caller's calls active when the function was called; guards:
    the comparisons of loaded slots with constants the write happens under (see
    BranchFact)."""

    rechecked: frozenset[AccessPath] = frozenset()
    stale: frozenset[AccessPath] = frozenset()
    entry_rechecked: frozenset[AccessPath] = frozenset()
    guards: "frozenset[BranchFact]" = frozenset()


# A branch taken on `slot == constant` (True) or its negation (False), the slot loaded
# from storage: (slot, constant, equal)
BranchFact = tuple[AccessPath, Const, bool]


NO_PROVENANCE = Provenance()


@dataclass(frozen=True, slots=True)
class Access:
    path: AccessPath
    # The node in the analyzed function first, the node doing the access last
    chain: tuple[Node, ...]
    kind: AccessKind
    # The access happens in a node that also makes an external call or sends ether
    feeds_call: bool = False
    provenance: Provenance = NO_PROVENANCE
    # Accesses are hashed far more often than built (sets and maps of accesses)
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_hash",
            hash((self.path, self.chain, self.kind, self.feeds_call, self.provenance)),
        )

    def __hash__(self) -> int:
        return self._hash

    @property
    def node(self) -> Node:
        return self.chain[0]

    def prefixed(self, node: Node) -> "Access":
        return Access(self.path, (node,) + self.chain, self.kind, self.feeds_call, self.provenance)

    def with_provenance(self, provenance: Provenance) -> "Access":
        if provenance == self.provenance:
            return self
        return Access(self.path, self.chain, self.kind, self.feeds_call, provenance)

    @property
    def plain(self) -> "Access":
        """The access without its provenance, as the detectors report it."""
        return self.with_provenance(NO_PROVENANCE)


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


# The caller's calls active at a call, grouped by the slots rechecked since them
RecheckGroups = frozenset[tuple[frozenset[CallSiteId], frozenset[AccessPath]]]


@dataclass(frozen=True, slots=True)
class _Via:
    """Every access or event of a callee's log, through call (None for a modifier body):
    its chains prefixed by the call's node, its calls renamed as calls of the caller, and
    after the caller's calls active at the call.

    For a log of writes, groups gives the caller's active calls by the slots rechecked
    since them, and entry the slots the caller rechecked since its entry: a write's
    provenance for the caller's calls adds them to what the callee rechecked since its
    entry (the callee loaded every value after the caller's calls)."""

    call: Operation | None
    log: "Log"
    active: frozenset[CallSiteId]
    groups: RecheckGroups | None = None
    entry: frozenset[AccessPath] = frozenset()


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
    if atom.groups is not None:
        _expand_writes_via(atom, memo, result)
        return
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


def _expand_writes_via(atom: _Via, memo: dict[int, Occurrences], result: Occurrences) -> None:
    """_expand_via for a log of writes, giving each write its provenance for the caller's
    calls (see _Via)."""
    call = atom.call
    groups = atom.groups or frozenset()
    renamed: dict[frozenset[CallSiteId], frozenset[CallSiteId]] = {}
    for item, calls in atom.log.occurrences(memo).items():
        if call is not None:
            mapped = renamed.get(calls)
            if mapped is None:
                mapped = frozenset((call,) + c for c in calls)
                renamed[calls] = mapped
            calls = mapped
            item = item.prefixed(call.node)
        if not isinstance(item, Access):
            _add(result, item, calls | atom.active)
            continue
        provenance = item.provenance
        entry = provenance.entry_rechecked
        base = item.with_provenance(
            Provenance(
                provenance.rechecked, provenance.stale, entry | atom.entry, provenance.guards
            )
        )
        _add(result, base, calls)
        for group_calls, rechecked in groups:
            caller = Provenance(
                entry | rechecked, frozenset(), entry | atom.entry, provenance.guards
            )
            _add(result, item.with_provenance(caller), group_calls)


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
    # A delegatecall of this contract: it runs any of its functions, with the caller's data
    self_delegate: bool = False
    # Ether sent to an address that does not depend on who calls (a parameter, a constant)
    fixed_recipient: bool = False


@dataclass
class CallInfo:
    flags: CallFlags
    reads_before: Log
    facts_at: Facts
    active_before: frozenset[CallSiteId]
    # Slots the call's target, value or arguments, or the conditions leading to it, depend on
    depends: frozenset[AccessPath] = frozenset()
    # Among them, the slots in a divisor or a subtrahend of the value or the arguments
    inverse: frozenset[AccessPath] = frozenset()
    # The writes done before the call: the state a reentrant view sees half updated
    writes_before: "Log" = field(default_factory=lambda: EMPTY_LOG)
    # The comparisons of loaded slots with constants holding at the call (must)
    branch_at: frozenset[BranchFact] = frozenset()
    # Among the writes before, the callee's own (another contract's storage, a token's
    # balances): they happen during the call, before or after it calls back
    written_during: frozenset[AccessPath] = frozenset()

    def join(self, other: "CallInfo") -> "CallInfo":
        return CallInfo(
            self.flags,
            self.reads_before.union(other.reads_before),
            meet_facts(self.facts_at, other.facts_at),
            self.active_before | other.active_before,
            self.depends | other.depends,
            self.inverse | other.inverse,
            self.writes_before.union(other.writes_before),
            self.branch_at & other.branch_at,
            self.written_during | other.written_during,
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
        return _rebased_load(value, rename, active)
    if isinstance(value, Derived):
        sources = frozenset(_rebased_load(s, rename, active) for s in value.sources)
        return Derived(sources, value.inverse)
    if isinstance(value, Unchanged):
        return Unchanged(value.path, frozenset(rename(c) for c in value.calls if c != PASSED))
    return value


def _rebased_load(
    load: Stored, rename: Callable[[CallSiteId], CallSiteId], active: frozenset[CallSiteId]
) -> Stored:
    """A load of a callee, in its caller: after the caller's active calls, unless the caller
    passed the value (PASSED), loaded at the epoch the caller gave it."""
    if PASSED in load.epoch:
        return Stored(load.path, load.epoch - {PASSED})
    return Stored(load.path, active | frozenset(rename(c) for c in load.epoch))


def _join_values(left: SymValue | None, right: SymValue | None) -> SymValue | None:
    if left is None:
        return right
    if right is None:
        return left
    return join_values(left, right)


def _join_env(
    left: dict[Variable, SymValue], right: dict[Variable, SymValue]
) -> dict[Variable, SymValue]:
    """Values agreeing on both paths, and otherwise the loads they may depend on. A variable
    bound on one path only is unknown on the other: it keeps the loads of its value."""
    env: dict[Variable, SymValue] = {}
    for variable in left.keys() | right.keys():
        value = join_values(left.get(variable, TOP), right.get(variable, TOP))
        if not isinstance(value, Top):
            env[variable] = value
    return env


def _join_must(
    left: dict[CallSiteId, frozenset[AccessPath]], right: dict[CallSiteId, frozenset[AccessPath]]
) -> dict[CallSiteId, frozenset[AccessPath]]:
    """Slots per call holding on every path that made the call."""
    joined = dict(right)
    for call_id, paths in left.items():
        joined[call_id] = paths & right[call_id] if call_id in right else paths
    return joined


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
    # Slots that what the caller receives depends on: values written to slots keyed by the
    # caller, and calls made with the caller as an argument (may)
    consideration: frozenset[AccessPath] = frozenset()
    # Slots that a condition evaluated since each active call loaded again after it, on
    # every path (must), and those a condition loaded since the function's entry
    rechecked: dict[CallSiteId, frozenset[AccessPath]] = field(default_factory=dict)
    entry_rechecked: frozenset[AccessPath] = frozenset()
    # Slots the function wrote since the last external call, on every path (must)
    own: frozenset[AccessPath] = frozenset()
    # The comparisons of loaded slots with constants holding on every path (must)
    branch: frozenset[BranchFact] = frozenset()

    def copy(self) -> "Self":
        return replace(
            self,
            calls=dict(self.calls),
            facts=dict(self.facts),
            stores=dict(self.stores),
            env=dict(self.env),
            refs=dict(self.refs),
            verified=dict(self.verified),
            rechecked=dict(self.rechecked),
        )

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
            env=_join_env(self.env, other.env),
            refs=self._join_refs(other),
            returned=_join_values(self.returned, other.returned),
            returned_refs=self.returned_refs | other.returned_refs,
            verified=_join_must(self.verified, other.verified),
            conditions=self.conditions | other.conditions,
            consideration=self.consideration | other.consideration,
            rechecked=_join_must(self.rechecked, other.rechecked),
            entry_rechecked=self.entry_rechecked & other.entry_rechecked,
            own=self.own & other.own,
            branch=self.branch & other.branch,
        )
        if joined == self:
            return False
        self.__dict__.update(joined.__dict__)
        return True

    def add_accesses(
        self,
        accesses: frozenset[Access],
        events: frozenset[EventAccess],
        sources: frozenset[Stored] = frozenset(),
    ) -> None:
        """Record accesses done at the current point, after every active call; sources are
        the loads the written value was computed from."""
        if not accesses and not events:
            return
        active = self.active
        self.reads = self.reads.add(_Local(a, active) for a in accesses if a.kind.is_read)
        writes = [a for a in accesses if not a.kind.is_read]
        if writes:
            groups = self._provenances(sources)
            self.writes = self.writes.add(
                _Local(a.with_provenance(p), calls) for a in writes for p, calls in groups
            )
        self.events = self.events.add(_Local(e, active) for e in events)

    def _provenances(
        self, sources: frozenset[Stored]
    ) -> list[tuple[Provenance, frozenset[CallSiteId]]]:
        """The active calls grouped by the provenance of a write of a value computed from
        sources (see Provenance)."""
        entry = self.entry_rechecked
        if not self.active:
            return [(Provenance(entry_rechecked=entry, guards=self.branch), frozenset())]
        groups: dict[Provenance, set[CallSiteId]] = {}
        for call_id in self.active:
            stale = frozenset(s.path for s in sources if call_id not in s.epoch)
            provenance = Provenance(
                self.rechecked.get(call_id, frozenset()), stale, entry, self.branch
            )
            groups.setdefault(provenance, set()).add(call_id)
        return [(p, frozenset(calls)) for p, calls in groups.items()]

    def add_read_after(self, access: Access, calls: frozenset[CallSiteId]) -> None:
        """Record a read happening after calls only (a load made after them, used later)."""
        self.reads = self.reads.add((_Local(access, calls),))

    def recheck(self, sources: frozenset[Stored]) -> None:
        """A condition evaluated now depends on sources: the slots it loaded after a call
        (or in this function) are checked again since then."""
        for load in sources:
            if PASSED in load.epoch:
                continue
            self.entry_rechecked |= {load.path}
            for call_id in self.active & load.epoch:
                self.rechecked[call_id] = self.rechecked.get(call_id, frozenset()) | {load.path}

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

    def kill_branch(self, written: Iterable[AccessPath]) -> None:
        paths = list(written)
        if paths and self.branch:
            self.branch = frozenset(
                b for b in self.branch if not any(b[0].may_alias(w) for w in paths)
            )

    def kill_own(self, written: Iterable[AccessPath]) -> None:
        """Imprecise writes may overwrite what the function wrote to a slot."""
        paths = [w for w in written if not w.is_precise]
        if paths and self.own:
            self.own = frozenset(p for p in self.own if not any(p.may_alias(w) for w in paths))

    def kill_stores(self, written: Iterable[AccessPath]) -> None:
        paths = set(written)
        if not paths or not self.stores:
            return
        self.stores = {
            p: x for p, x in self.stores.items() if not any(p.may_alias(w) for w in paths)
        }

    def add_call(
        self,
        call_id: CallSiteId,
        flags: CallFlags,
        depends: frozenset[AccessPath],
        inverse: frozenset[AccessPath] = frozenset(),
        written_during: frozenset[AccessPath] = frozenset(),
    ) -> None:
        depends = depends | self.conditions
        info = CallInfo(
            flags,
            self.reads,
            dict(self.facts),
            self.active,
            depends,
            inverse,
            self.writes,
            self.branch,
            written_during,
        )
        current = self.calls.get(call_id)
        self.calls[call_id] = info if current is None else current.join(info)
        self.active |= {call_id}
        self.stores = {}
        self.own = frozenset()
        self.verified[call_id] = frozenset()
        self.rechecked[call_id] = frozenset()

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
        if callee.writes:
            writes = _Via(
                call, callee.writes, active_at_call, self._recheck_groups(), self.entry_rechecked
            )
            self.writes = self.writes.add((writes,))
        self.events = self.events.add(_via(call, callee.events, active_at_call))
        self.active |= {call_id(c) for c in callee.active}
        for callee_id, paths in callee.verified.items():
            self.verified[call_id(callee_id)] = paths
        checked = callee.entry_rechecked
        if checked:
            for active_id in active_at_call:
                self.rechecked[active_id] = self.rechecked.get(active_id, frozenset()) | checked
            self.entry_rechecked |= checked
        for callee_id, paths in callee.rechecked.items():
            self.rechecked[call_id(callee_id)] = paths
        self.conditions |= callee.conditions
        self.consideration |= callee.consideration
        self.facts = dict(callee.facts)
        self.kill_stores(key.path for key in callee.writes.access_keys)
        if callee.calls:
            self.own = callee.own
        else:
            self.kill_own(key.path for key in callee.writes.access_keys)
            self.own |= callee.own
        self.kill_branch(key.path for key in callee.writes.access_keys)
        self.branch |= callee.branch
        return _rebased(callee.returned, call_id, active_at_call)

    def _recheck_groups(self) -> RecheckGroups:
        groups: dict[frozenset[AccessPath], set[CallSiteId]] = {}
        for call_id in self.active:
            groups.setdefault(self.rechecked.get(call_id, frozenset()), set()).add(call_id)
        return frozenset((frozenset(calls), paths) for paths, calls in groups.items())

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
            info.inverse,
            self.writes.add(_via(call, info.writes_before, frozenset())),
            self.branch | info.branch_at,
            info.written_during,
        )
        current = self.calls.get(new_id)
        self.calls[new_id] = appended if current is None else current.join(appended)
        self.stores = {}
        self.own = frozenset()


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
