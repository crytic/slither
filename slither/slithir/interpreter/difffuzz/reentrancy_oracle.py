"""The SlithIR interpreter as a soundness oracle for the reentrancy analysis.

`ReentrancyOracle` runs each transaction A three times from the same state, with a call R to
an entry point of the same contract chosen at random:

- reentrant: the accounts the transactions come from are attackers; at one external call A
  makes to one of them (a low-level or high-level call, not `send` or `transfer`, which
  forward too little gas), the attacker calls R, then returns successfully;
- serial: A then R, and R then A, as separate transactions.

When A and the reentrant R succeed and the reentrant schedule leaves the contract's storage,
or the attacker's balance, different from both serial ones (a state inconsistency, as in
SAILFISH), the analysis (`reentrancy_hazards`) must report at that call a stale write or a
destructive read reentered by R, on each state variable whose slots differ and that A writes
after the call. A variable only R writes diverged because R read state A had not updated yet,
and any hazard reentered by R at the call covers it, as it covers slots of no known variable and
a difference of the balance only.

Out of scope: reentrancy through high-level calls to the attacker (calls to an account without
code revert in the interpreter), read-only reentrancy (view functions change no state), events
after the call, and calls with limited gas.

Precision: over the calls and reentered functions the harness exercised, `reported` counts the
(variable, reentered function) hazards the analysis reports, and `reproduced` those that a
schedule made inconsistent.
"""

import random
from dataclasses import dataclass, field

from slither.analyses.reentrancy.hazards import CallSiteHazards, reentrancy_hazards
from slither.analyses.access_path import StateRoot
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.difffuzz.harness import (
    BLOCK,
    INITIAL_BALANCE,
    SENDERS,
    random_calldata,
)
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, Violation
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.frame import Frame, StorageLocation
from slither.slithir.interpreter.interpreter import Interpreter
from slither.slithir.interpreter.machine import Message, Snapshot, TxResult
from slither.slithir.interpreter.types import type_of
from slither.slithir.operations import Index, Length, Member, Operation, Send, Transfer
from slither.slithir.variables import ReferenceVariable

ATTACKERS = frozenset(SENDERS)
# What the attacker returns: enough words for the results of most calls
ATTACK_RETURN = (1).to_bytes(32, "big") * 8
# Storage of the contract and the attacker's balance
State = tuple[frozenset[tuple[int, int]], tuple[int, ...]]


@dataclass
class Plan:
    """The call R, and the reentry the reentrant schedule made."""

    function: Function
    data: bytes
    value: int
    chain: tuple[Operation, ...] = ()
    # The binding the transaction entered, which ran the first operation of chain
    entry: Function | None = None
    reentered: bool = False
    succeeded: bool = False
    # R returned, and the state variables A wrote after
    returned: bool = False
    written_after: set[str] = field(default_factory=set)


@dataclass
class _Hazards:
    """The analysis' hazards at one call, by state variable and reentered function."""

    covered: set[tuple[str, str]] = field(default_factory=set)
    # Hazards on paths that are not a state variable cover any variable
    anywhere: set[str] = field(default_factory=set)


class ReentrancyOracle(Interpreter):
    """An IR interpreter playing an attacker that reenters at external calls."""

    def __init__(self, contract: Contract) -> None:
        super().__init__(contract.compilation_unit, BLOCK)
        self.contract = contract
        self.report = OracleReport(contract.name)
        self.rng = random.Random(f"reentrancy:{contract.name}")
        self.entries = [
            f
            for f in contract.functions_entry_points
            if not (f.is_constructor or f.view or f.pure or f.is_fallback or f.is_receive)
        ]
        for sender in SENDERS:
            self.world.balances[sender] = INITIAL_BALANCE
        self._plan: Plan | None = None
        self._stack: list[tuple[Frame, Operation]] = []
        self._victim = 0
        # Slots reached through each state variable
        self._slot_vars: dict[int, StateVariable] = {}
        # (entry, call, reentered) the harness exercised, and the inconsistent variables
        self._attempts: set[tuple[Function, Operation, Function]] = set()
        self._found: set[tuple[Function, Operation, str, Function]] = set()

    # region Schedules

    def transact(self, sender: int, to: int, data: bytes, value: int = 0) -> TxResult:
        plan = self._new_plan(to)
        if plan is None or sender not in ATTACKERS:
            return super().transact(sender, to, data, value)
        self._victim = to
        start = self.world.snapshot()
        mine = (sender, data, value)
        theirs = (sender, plan.data, plan.value)
        serial = {self._serial(start, [mine, theirs]), self._serial(start, [theirs, mine])}
        self.world.restore(start)
        self._plan = plan
        try:
            result = super().transact(sender, to, data, value)
        finally:
            self._plan = None
        if result.success and plan.reentered and plan.succeeded:
            self._compare(plan, self._state(), serial)
        return result

    def _new_plan(self, to: int) -> Plan | None:
        if not self.entries or self.world.code_at(to) is None:
            return None
        function = self.rng.choice(self.entries)
        types = [type_of(p) for p in function.parameters]
        addresses = [*SENDERS, to, 0]
        data = random_calldata(self.rng, function.name, types, addresses)
        value = self.rng.choice([0, 1000]) if function.payable else 0
        return Plan(function, data, value)

    def _serial(self, start: Snapshot, calls: list[tuple[int, bytes, int]]) -> State:
        self.world.restore(start)
        for sender, data, value in calls:
            super().transact(sender, self._victim, data, value)
        return self._state()

    def _state(self) -> State:
        instance = self.world.instances.get(self._victim)
        words = instance.storage.words if instance is not None else {}
        storage = frozenset((slot, word) for slot, word in words.items() if word)
        return storage, tuple(self.world.balances.get(a, 0) for a in SENDERS)

    def message_call(self, message: Message, to: int, static: bool = False) -> tuple[bool, bytes]:
        plan = self._plan
        last = self._stack[-1][1] if self._stack else None
        if (
            plan is None
            or plan.reentered
            or to not in ATTACKERS
            or message.sender != self._victim
            or isinstance(last, (Send, Transfer))
        ):
            return super().message_call(message, to, static)
        if not self.world.transfer(message.sender, to, message.value):
            return False, b""
        plan.reentered = True
        plan.chain = tuple(ir for _, ir in self._stack)
        plan.entry = self._stack[0][0].function if self._stack else None
        reentry = Message(to, plan.value, plan.data, message.origin)
        plan.succeeded, _ = super().message_call(reentry, self._victim, static)
        plan.returned = True
        return True, ATTACK_RETURN

    def execute(self, frame: Frame, ir: Operation) -> None:
        self._stack.append((frame, ir))
        try:
            super().execute(frame, ir)
        finally:
            self._stack.pop()
        if isinstance(ir, (Index, Member, Length)):
            self._record_slot(frame, ir.lvalue)
        plan = self._plan
        if plan is not None and plan.returned and frame.instance.address == self._victim:
            written = _written_state(frame, ir)
            if written is not None:
                plan.written_after.add(written.canonical_name)

    def _record_slot(self, frame: Frame, ref: ReferenceVariable) -> None:
        location = frame.locations.get(ref)
        if not isinstance(location, StorageLocation):
            return
        root: object = ref
        while isinstance(root, ReferenceVariable):
            root = root.points_to
        if isinstance(root, StateVariable):
            self._slot_vars[location.ref.slot] = root

    # endregion
    # region Checks

    def _compare(self, plan: Plan, reentrant: State, serial: set[State]) -> None:
        entry = plan.entry
        if not plan.chain or entry is None:
            return
        call = plan.chain[-1]
        self._attempts.add((entry, call, plan.function))
        self.report.checked += 1
        if reentrant in serial:
            return
        hazards = self._hazards(entry, call)
        reentered = plan.function.name
        for variable in self._inconsistent(reentrant, serial) or {""}:
            self._found.add((entry, call, variable, plan.function))
            if _covers(hazards, variable, reentered, variable in plan.written_after):
                continue
            where = f"`{call}` (node {call.node.node_id})"
            what = f"state variable {variable}" if variable else "the attacker's balance"
            detail = (
                f"reentering {plan.function.full_name} at {where} leaves {what} inconsistent "
                "with both serial orders, but no stale write or destructive read covers it"
            )
            self.report.add(Violation(entry.canonical_name, variable or "balance", detail))

    def _inconsistent(self, reentrant: State, serial: set[State]) -> set[str]:
        """The state variables whose slots differ from a serial schedule ("": unknown)."""
        mine = dict(reentrant[0])
        slots: set[int] = set()
        for other in serial:
            theirs = dict(other[0])
            slots |= {s for s in mine.keys() | theirs.keys() if mine.get(s) != theirs.get(s)}
        names: set[str] = set()
        for slot in slots:
            variable = self._slot_vars.get(slot) or self._declared_at(slot)
            names.add(variable.canonical_name if variable is not None else "")
        return names

    def _declared_at(self, slot: int) -> StateVariable | None:
        for variable in self.contract.state_variables:
            if variable.is_constant or variable.is_immutable:
                continue
            try:
                declared, _ = self.compilation_unit.storage_layout_of(self.contract, variable)
            except (KeyError, InterpreterError):
                continue
            if declared == slot:
                return variable
        return None

    def _hazards(self, entry: Function, call: Operation) -> _Hazards:
        result = _Hazards()
        by_call = reentrancy_hazards(self.compilation_unit).get(entry, {})
        for call_id, hazards in by_call.items():
            if call_id and call_id[-1] is call:
                _collect(result, hazards)
        return result

    def finish(self) -> None:
        for entry, call, reentered in self._attempts:
            hazards = self._hazards(entry, call)
            reported = {v for v, r in hazards.covered if r == reentered.name}
            self.report.metrics["reported"] += len(reported)
            self.report.metrics["reproduced"] += sum(
                (entry, call, v, reentered) in self._found for v in reported
            )

    # endregion


def _covers(hazards: _Hazards, variable: str, reentered: str, written_after: bool) -> bool:
    """A hazard reentered by `reentered` on `variable`. A variable A does not write after the
    call (only R does, from the stale state it read), or an unknown one, is covered by any
    hazard reentered by `reentered`: the hazards are A's accesses after the call."""
    if reentered in hazards.anywhere or (variable, reentered) in hazards.covered:
        return True
    if variable and written_after:
        return False
    return any(r == reentered for _, r in hazards.covered)


def _written_state(frame: Frame, ir: Operation) -> StateVariable | None:
    """The state variable `ir` writes (directly or through a storage reference)."""
    lvalue = ir.lvalue
    if isinstance(lvalue, StateVariable):
        return lvalue
    if not isinstance(lvalue, ReferenceVariable):
        return None
    if not isinstance(frame.locations.get(lvalue), StorageLocation):
        return None
    root: object = lvalue
    while isinstance(root, ReferenceVariable):
        root = root.points_to
    return root if isinstance(root, StateVariable) else None


def _collect(result: _Hazards, hazards: CallSiteHazards) -> None:
    for accesses in (hazards.stale_writes, hazards.destructive_reads):
        for access, targets in accesses.items():
            names = {t.name for t in targets if isinstance(t, Function)}
            root = access.path.root
            if isinstance(root, StateRoot):
                result.covered |= {(root.variable.canonical_name, n) for n in names}
            else:
                result.anywhere |= names
