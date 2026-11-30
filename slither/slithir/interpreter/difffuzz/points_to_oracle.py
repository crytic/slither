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

from collections.abc import Iterable
from pathlib import Path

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
from slither.slithir.interpreter.difffuzz import oracle
from slither.slithir.interpreter.difffuzz.harness import BLOCK
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, Violation
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.frame import Frame, StorageLocation
from slither.slithir.interpreter.interpreter import Interpreter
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
    """Concrete keys compared as integers, or as bytes when longer than a word (a constant
    `bytes` key is the same value as the `BytesValue` the program computes)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, BytesValue):
        value = bytes(value.data)
    if isinstance(value, bytes) and len(value) <= 32:
        return int.from_bytes(value, "big")
    return value


def _constant_keys(value: object) -> list[object]:
    """A string constant is the key of its text; one written `0x...` may also be the bytes
    it spells (Vyper's `b"..."` literals are hex strings)."""
    if not isinstance(value, str):
        return [_key_value(value)]
    keys = [_key_value(value.encode())]
    if value.startswith("0x"):
        try:
            keys.append(_key_value(bytes.fromhex(value[2:])))
        except ValueError:
            pass
    return keys


class PointsToOracle(Interpreter):
    """An SSA interpreter checking the points-to sets of the references it defines."""

    def __init__(self, contract: Contract) -> None:
        super().__init__(contract.compilation_unit, BLOCK, ssa=True)
        self.report = OracleReport(contract.name)
        self._children: dict[Location, set[tuple[Edge, Location]]] = {}
        # Per frame: the memory references defined so far, with the object each held
        self._memory: dict[int, tuple[Frame, list[tuple[object, MemoryObject]]]] = {}

    def finish(self) -> None:
        """Locations are checked as the program runs."""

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
        expected = self._keys(frame, function, step.key)
        return expected is None or key in expected

    def _keys(self, frame: Frame, function: Function, key: Key) -> list[object] | None:
        """The concrete values a key may stand for in the frame, None if it may be anything."""
        if isinstance(key, Const):
            return _constant_keys(key.value)
        if key == CALLER:
            return [frame.message.sender]
        if isinstance(key, Sym):
            for index in range(len(function.parameters)):
                if key == argument_key(function, index):
                    return [_key_value(self._argument(frame, index))]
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


def check_file(path: Path, version: str, seed: int, transactions: int) -> list[OracleReport]:
    """Check every deployable contract of a Solidity file."""
    return oracle.check_file(PointsToOracle, path, version, seed, transactions)
