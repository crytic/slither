"""Activation records and the locations that reference variables point to."""

from collections.abc import Callable
from typing import Protocol

from slither.core.declarations.function import Function
from slither.core.solidity_types.type import Type
from slither.slithir.operations.operation import Operation
from slither.slithir.interpreter.errors import InterpreterError, Panic, PanicCodes, Unsupported
from slither.slithir.interpreter.machine import ContractInstance, Message
from slither.slithir.interpreter.storage import Storage
from slither.slithir.interpreter.types import struct_members, struct_of, unalias
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    StorageRef,
    StructValue,
    Value,
    copy_memory,
    default_value,
)
from slither.slithir.interpreter.conversions import coerce


class Location(Protocol):
    """Where a SlithIR reference variable points."""

    def load(self) -> Value: ...

    def store(self, value: Value) -> None: ...

    def delete(self) -> None: ...


class StorageLocation:
    def __init__(self, storage: Storage, ref: StorageRef) -> None:
        self.storage = storage
        self.ref = ref

    def load(self) -> Value:
        return self.storage.load_ref(self.ref)

    def store(self, value: Value) -> None:
        self.storage.assign(self.ref, value)

    def delete(self) -> None:
        self.storage.clear(self.ref)


def to_memory_value(storage: Storage, value: Value, target: Type | None) -> Value:
    """Value as stored into a memory slot of type `target`."""
    if isinstance(value, StorageRef):
        return storage.to_memory(value)
    return coerce(value, target)


class MemoryLocation:
    """An element of a memory array or a member of a memory struct."""

    def __init__(
        self,
        storage: Storage,
        container: ArrayValue | StructValue,
        key: int | str,
        copies: bool = False,
    ) -> None:
        self.storage = storage
        self.container = container
        self.key = key
        # Vyper copies the values it stores in an element or a member
        self.copies = copies

    def element_type(self) -> Type:
        if isinstance(self.container, ArrayValue):
            return self.container.elem_type
        struct = struct_of(unalias(self.container.struct_type))
        if struct is None:
            raise Unsupported(f"not a struct: {self.container.struct_type}")
        return dict(struct_members(struct))[str(self.key)]

    def load(self) -> Value:
        if isinstance(self.container, ArrayValue) and isinstance(self.key, int):
            return self.container.items[self.key]
        if isinstance(self.container, StructValue):
            return self.container.fields[str(self.key)]
        raise InterpreterError("malformed memory location")

    def store(self, value: Value) -> None:
        value = to_memory_value(self.storage, value, self.element_type())
        if self.copies:
            value = copy_memory(value)
        if isinstance(self.container, ArrayValue) and isinstance(self.key, int):
            self.container.items[self.key] = value
        elif isinstance(self.container, StructValue):
            self.container.fields[str(self.key)] = value

    def delete(self) -> None:
        self.store(default_value(self.element_type()))


class ByteLocation:
    """`b[i]` for `bytes` in memory."""

    def __init__(self, target: BytesValue, index: int) -> None:
        self.target = target
        self.index = index

    def load(self) -> Value:
        return bytes([self.target.data[self.index]])

    def store(self, value: Value) -> None:
        self.target.data[self.index] = _byte_of(value)

    def delete(self) -> None:
        self.target.data[self.index] = 0

    def delete_word(self) -> None:
        """`delete b[i]` of solc's legacy code generator before 0.8.37: it clears the 32 bytes
        starting at the element, past it up to the end of the 32-byte aligned allocation."""
        data = self.target.data
        end = self.index + 32
        if end > (len(data) + 31) // 32 * 32:
            raise Unsupported("legacy delete of a bytes element clears the next memory object")
        data[self.index : min(end, len(data))] = bytes(min(end, len(data)) - self.index)


class StorageByteLocation:
    """`b[i]` for `bytes` in storage."""

    def __init__(self, storage: Storage, ref: StorageRef, index: int) -> None:
        self.storage = storage
        self.ref = ref
        self.index = index

    def load(self) -> Value:
        return bytes([self.storage.read_bytes(self.ref)[self.index]])

    def store(self, value: Value) -> None:
        data = bytearray(self.storage.read_bytes(self.ref))
        data[self.index] = _byte_of(value)
        self.storage.write_bytes(self.ref, bytes(data))

    def delete(self) -> None:
        self.store(0)


class LengthLocation:
    """`x.length`; writable for storage dynamic arrays and bytes."""

    def __init__(self, storage: Storage, target: Value, bound: int | None = None) -> None:
        self.storage = storage
        self.target = target
        # The bound of a Vyper DynArray, whose length in memory can be assigned
        self.bound = bound

    def load(self) -> Value:
        target = self.target
        if isinstance(target, StorageRef):
            return self.storage.length(target)
        if isinstance(target, ArrayValue):
            return len(target.items)
        if isinstance(target, BytesValue):
            return len(target.data)
        if isinstance(target, bytes):
            return len(target)
        raise Unsupported(f"no length for {target!r}")

    def store(self, value: Value) -> None:
        target = self.target
        if isinstance(target, ArrayValue) and self.bound is not None and isinstance(value, int):
            if not 0 <= value <= self.bound:
                raise Panic(PanicCodes.OUT_OF_BOUNDS)
            target.items[value:] = []
            target.items += [
                default_value(target.elem_type) for _ in range(value - len(target.items))
            ]
            return
        if not isinstance(target, StorageRef) or not isinstance(value, int):
            raise Unsupported("only storage lengths can be assigned")
        self.storage.set_length(target, value)

    def delete(self) -> None:
        raise InterpreterError("cannot delete a length")


class ValueLocation:
    """A reference that only denotes a value (enum member, `bytesN` index, ...)."""

    def __init__(self, value: Value) -> None:
        self.value = value

    def load(self) -> Value:
        return self.value

    def store(self, value: Value) -> None:
        raise InterpreterError(f"cannot assign to the value {self.value!r}")

    def delete(self) -> None:
        raise InterpreterError(f"cannot delete the value {self.value!r}")


def _byte_of(value: Value) -> int:
    if isinstance(value, bytes) and len(value) == 1:
        return value[0]
    if isinstance(value, BytesValue) and len(value.data) == 1:
        # A one-character string literal
        return value.data[0]
    if isinstance(value, int):
        return value & 0xFF
    raise Unsupported(f"cannot store {value!r} as a byte")


def check_index(index: int, length: int) -> None:
    if index < 0 or index >= length:
        raise Panic(PanicCodes.OUT_OF_BOUNDS)


class Frame:
    """One activation of a function or modifier."""

    def __init__(
        self,
        function: Function,
        instance: ContractInstance,
        message: Message,
        placeholder: Callable[[], None] | None = None,
        ssa: bool = False,
    ) -> None:
        self.function = function
        self.instance = instance
        self.message = message
        self.placeholder = placeholder
        self.variables: dict[object, Value] = {}
        self.locations: dict[object, Location] = {}
        self.returned: list[Value] | None = None
        self.stopped = False
        self.condition = False
        self.base_constructor_args: dict[object, list[Value]] | None = None
        # The decoded revert data a catch clause binds (set when the try call reverted)
        self.caught: Value | None = None
        # SSA mode: run irs_ssa, with a value for each SSA version (see interpreter.ssa)
        self.ssa = ssa
        self.vyper = function.compilation_unit.is_vyper
        self.versions: dict[tuple[object, str, int], Value] = {}
        self.arguments: dict[object, Value] = {}
        # The offsets in the calldata of the calldata parameters (for assembly)
        self.calldata: dict[object, int] = {}
        # The calldata values assembly moved in the running block, by variable
        self.moved_calldata: dict[object, Value] = {}
        # The operation running, and for the initializer of a constant, whether its arithmetic
        # is checked: the reader's (see Interpreter.read_constant)
        self.operation: Operation | None = None
        self.checked: bool | None = None

    def is_checked(self, operation: Operation) -> bool:
        """Whether the arithmetic of operation reverts on overflow (from solc 0.8)."""
        if self.checked is not None:
            return self.checked
        return operation.node.scope.is_checked

    @property
    def storage(self) -> Storage:
        return self.instance.storage

    def location(self, reference: object) -> Location:
        location = self.locations.get(reference)
        if location is None:
            raise InterpreterError(f"reference {reference} used before it points anywhere")
        return location
