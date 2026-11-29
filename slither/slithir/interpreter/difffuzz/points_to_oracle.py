"""The SlithIR interpreter as a soundness oracle for the points-to analysis.

`PointsToOracle` runs the SSA form and checks, after every operation defining a reference
(a pointer version, a reference `REF = x[k]`, a temporary returned by a call):

- storage: the location the reference actually holds is one the analysis' points-to set of
  that variable denotes (`slither.analyses.storage_pointer.points_to_paths`);
- memory: two references of one frame that hold the same object may alias by the analysis.

Storage paths are concretized against the run: the roots by the storage layout (state
variables), the frame's arguments (storage parameters) or the slot itself, and the steps
by the child locations every `Index`, `Member` and `Length` operation produced during the
run, with their concrete key. Symbolic keys denote the value they stand for in the frame
(an argument, msg.sender); any other key matches any child. A truncated path denotes its
location and everything below it.
"""

import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from eth_abi.abi import encode

from slither.analyses.access_path import (
    CALLER,
    LENGTH,
    AccessPath,
    AnyRoot,
    Const,
    Field,
    Key,
    ParamRoot,
    SlotRoot,
    StateRoot,
    Step,
    Sym,
)
from slither.analyses.storage_pointer import may_alias, points_to_paths
from slither.analyses.storage_pointer.domain import argument_key
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.slithir.interpreter.abi import abi_type
from slither.slithir.interpreter.difffuzz.harness import (
    BLOCK,
    SENDERS,
    callable_entries,
    random_abi_value,
    random_calldata,
)
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.frame import Frame, StorageLocation
from slither.slithir.interpreter.interpreter import Interpreter
from slither.slithir.interpreter.types import type_of
from slither.slithir.interpreter.values import ArrayValue, BytesValue, StorageRef, StructValue
from slither.slithir.operations import Index, Length, Member, Operation, OperationWithLValue
from slither.slithir.variables import LocalIRVariable, ReferenceVariable, TemporaryVariable

# A storage location: slot, byte offset and type
Location = tuple[int, int, str]
# How a child location was reached: ("field", name), ("index", key) or ("length", None)
Edge = tuple[str, object]
MemoryObject = ArrayValue | StructValue | BytesValue


def _location(ref: StorageRef) -> Location:
    return (ref.slot, ref.offset, str(ref.type))


def _key_value(value: object) -> object:
    """Concrete keys compared as integers or bytes."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, bytes) and len(value) <= 32:
        return int.from_bytes(value, "big")
    return value


@dataclass(frozen=True)
class Violation:
    """A concrete storage location, or a memory alias, the analysis misses."""

    function: str
    variable: str
    detail: str

    def __str__(self) -> str:
        return f"{self.function}: {self.variable} {self.detail}"


@dataclass
class OracleReport:
    contract: str
    checked: int = 0
    violations: list[Violation] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def add(self, violation: Violation) -> None:
        if violation not in self.violations:
            self.violations.append(violation)


class PointsToOracle(Interpreter):
    """An SSA interpreter checking the points-to sets of the references it defines."""

    def __init__(self, contract: Contract) -> None:
        super().__init__(contract.compilation_unit, BLOCK, ssa=True)
        self.report = OracleReport(contract.name)
        self._children: dict[Location, set[tuple[Edge, Location]]] = {}
        # Per frame: the memory references defined so far, with the object each held
        self._memory: dict[int, tuple[Frame, list[tuple[object, MemoryObject]]]] = {}

    def execute(self, frame: Frame, ir: Operation) -> None:
        super().execute(frame, ir)
        if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
            return
        value = self._held_value(frame, ir.lvalue)
        if isinstance(value, StorageRef):
            if isinstance(ir, (Index, Member, Length)):
                self._record_child(frame, ir, value)
            self._check_storage(frame, ir, value)
        elif isinstance(value, (ArrayValue, StructValue, BytesValue)):
            self._check_memory(frame, ir, value)

    def _held_value(self, frame: Frame, variable: object) -> object:
        if isinstance(variable, ReferenceVariable):
            location = frame.locations.get(variable)
            return location.ref if isinstance(location, StorageLocation) else None
        if not isinstance(variable, (LocalIRVariable, TemporaryVariable)):
            return None
        if isinstance(variable, LocalIRVariable) and variable.location == "reference_to_storage":
            # The SSA placeholder of what a storage parameter points to, not a program value
            return None
        try:
            return self.read(frame, variable)
        except InterpreterError:
            return None

    def _record_child(self, frame: Frame, ir: Index | Member | Length, ref: StorageRef) -> None:
        base_variable = ir.value if isinstance(ir, Length) else ir.variable_left
        base = self._storage_value(frame, base_variable)
        if base is None:
            return
        edge: Edge
        if isinstance(ir, Member):
            edge = ("field", str(ir.variable_right))
        elif isinstance(ir, Length):
            edge = ("length", None)
        else:
            edge = ("index", _key_value(self.read(frame, ir.variable_right)))
        self._children.setdefault(_location(base), set()).add((edge, _location(ref)))

    def _storage_value(self, frame: Frame, variable: object) -> StorageRef | None:
        value = self._held_value(frame, variable)
        if value is None and not isinstance(variable, ReferenceVariable):
            try:
                value = self.read(frame, variable)
            except InterpreterError:
                return None
        return value if isinstance(value, StorageRef) else None

    # region Memory

    def _check_memory(self, frame: Frame, ir: OperationWithLValue, value: MemoryObject) -> None:
        function = ir.node.function
        _, defined = self._memory.setdefault(id(frame), (frame, []))
        for other, held in defined:
            if held is not value or other is ir.lvalue:
                continue
            self.report.checked += 1
            if not may_alias(function, ir.lvalue, other):
                detail = f"holds the object {other} holds, but they do not alias"
                self.report.add(Violation(function.canonical_name, str(ir.lvalue), detail))
        defined.append((ir.lvalue, value))

    # endregion
    # region Storage

    def _check_storage(self, frame: Frame, ir: OperationWithLValue, ref: StorageRef) -> None:
        function = ir.node.function
        paths = points_to_paths(function, ir.lvalue)
        self.report.checked += 1
        location = _location(ref)
        if any(self._denotes(frame, function, path, location) for path in paths):
            return
        detail = (
            f"refers to slot {location[0]} (offset {location[1]}, {location[2]}) "
            f"not in {sorted(str(p) for p in paths)}"
        )
        self.report.add(Violation(function.canonical_name, str(ir.lvalue), detail))

    def _denotes(
        self, frame: Frame, function: Function, path: AccessPath, location: Location
    ) -> bool:
        if isinstance(path.root, AnyRoot):
            return True
        current = self._roots(frame, path)
        for step in path.steps:
            current = self._step(frame, function, current, step)
        if path.truncated:
            current = self._descendants(current)
        if not path.steps:
            return any(c[:2] == location[:2] for c in current)
        return location in current

    def _roots(self, frame: Frame, path: AccessPath) -> set[Location]:
        root = path.root
        if isinstance(root, StateRoot):
            try:
                return {_location(self.state_ref(frame.instance, root.variable))}
            except (InterpreterError, KeyError):
                return set()
        if isinstance(root, ParamRoot):
            argument = self._argument(frame, root.index)
            return {_location(argument)} if isinstance(argument, StorageRef) else set()
        if isinstance(root, SlotRoot) and isinstance(root.slot, Const):
            slot = root.slot.value
            return {(slot, 0, "")} if isinstance(slot, int) else set()
        return set()

    def _argument(self, frame: Frame, index: int) -> object:
        parameters = frame.function.parameters
        if index >= len(parameters):
            return None
        return frame.arguments.get(parameters[index])

    def _step(
        self, frame: Frame, function: Function, current: Iterable[Location], step: Step
    ) -> set[Location]:
        result: set[Location] = set()
        for location in current:
            for (kind, key), child in self._children_of(location):
                if self._matches(frame, function, step, kind, key):
                    result.add(child)
        return result

    def _children_of(self, location: Location) -> set[tuple[Edge, Location]]:
        if location[2]:
            return self._children.get(location, set())
        # A raw slot: whatever type the program gave it
        found: set[tuple[Edge, Location]] = set()
        for parent, children in self._children.items():
            if parent[:2] == location[:2]:
                found |= children
        return found

    def _matches(
        self, frame: Frame, function: Function, step: Step, kind: str, key: object
    ) -> bool:
        if isinstance(step, Field):
            return kind == "field" and key == step.name
        if step is LENGTH:
            return kind == "length"
        if kind != "index":
            return False
        expected = self._key(frame, function, step.key)
        return expected is None or expected == key

    def _key(self, frame: Frame, function: Function, key: Key) -> object:
        """The concrete value of a key in the frame, None if it may be anything."""
        if isinstance(key, Const):
            value = key.value
            return value.encode() if isinstance(value, str) else _key_value(value)
        if key == CALLER:
            return frame.message.sender
        if isinstance(key, Sym):
            for index in range(len(function.parameters)):
                if key == argument_key(function, index):
                    return _key_value(self._argument(frame, index))
        return None

    def _descendants(self, roots: set[Location]) -> set[Location]:
        found = set(roots)
        frontier = list(roots)
        while frontier:
            for _, child in self._children_of(frontier.pop()):
                if child not in found:
                    found.add(child)
                    frontier.append(child)
        return found

    # endregion


def _deploy_args(rng: random.Random, contract: Contract) -> bytes:
    constructor = contract.constructor
    if constructor is None or not constructor.parameters:
        return b""
    types = [type_of(p) for p in constructor.parameters]
    values = [random_abi_value(rng, t, list(SENDERS)) for t in types]
    return encode([abi_type(t) for t in types], values)


def check_contract(contract: Contract, rng: random.Random, transactions: int) -> OracleReport:
    """Deploy contract in the oracle and send it random transactions."""
    oracle = PointsToOracle(contract)
    try:
        result, address = oracle.deploy(contract, SENDERS[0], args_data=_deploy_args(rng, contract))
    except InterpreterError as error:
        oracle.report.errors.append(f"constructor: {error}")
        return oracle.report
    entries = callable_entries(contract)
    if not result.success or not entries:
        return oracle.report
    addresses = [*SENDERS, address, 0]
    for _ in range(transactions):
        name, types, payable = rng.choice(entries)
        data = random_calldata(rng, name, types, addresses)
        try:
            oracle.transact(rng.choice(SENDERS), address, data, 1000 if payable else 0)
        except InterpreterError as error:
            oracle.report.errors.append(f"{name}: {error}")
    return oracle.report


def check_file(path: Path, version: str, seed: int, transactions: int) -> list[OracleReport]:
    """Check every deployable contract of a Solidity file."""
    from slither.slithir.interpreter.difffuzz.fuzz import compile_file, deployable

    slither = compile_file(path, version)
    if isinstance(slither, str):
        raise InterpreterError(f"{path}: {slither}")
    rng = random.Random(seed)
    return [
        check_contract(contract, rng, transactions)
        for contract in slither.contracts_derived
        if deployable(contract, path)
    ]
