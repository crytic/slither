"""Semantics of each SlithIR operation and of CFG nodes."""

from collections.abc import Callable, MutableSequence
from typing import TYPE_CHECKING

from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.scope import Scope
from slither.core.declarations.contract import Contract
from slither.core.declarations.enum import Enum
from slither.core.declarations.binding import function_value
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
)
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.calldata import in_calldata
from slither.slithir.interpreter.conversions import convert
from slither.slithir.interpreter.errors import (
    InterpreterError,
    Panic,
    PanicCodes,
    Revert,
    Unsupported,
)
from slither.slithir.interpreter.frame import (
    ByteLocation,
    Frame,
    LengthLocation,
    Location,
    MemoryLocation,
    StorageByteLocation,
    StorageLocation,
    ValueLocation,
    check_index,
    to_memory_value,
)
from slither.slithir.interpreter.machine import BlockEnv
from slither.slithir.interpreter.integers import arithmetic, bitwise, decimal_arithmetic, wrap
from slither.slithir.interpreter.memory import FREE_MEMORY_START, MEMORY_POINTER_LIMIT
from slither.slithir.interpreter.types import (
    value_type,
    fixed_length,
    flag_limit,
    int_info,
    is_decimal,
    is_flag,
    is_dynamic_bytes,
    struct_members,
    struct_of,
    type_of,
    unalias,
)
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    FunctionValue,
    StorageRef,
    StructValue,
    Value,
    default_value,
)
from slither.slithir.operations import (
    Origin,
    Assignment,
    Binary,
    BinaryType,
    Condition,
    Delete,
    Index,
    IndexRange,
    InitArray,
    Length,
    Member,
    NewArray,
    NewElementaryType,
    NewStructure,
    Nop,
    Operation,
    Placeholder,
    Return,
    TypeConversion,
    Unary,
    UnaryType,
    Unpack,
)
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.reference import ReferenceVariable
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Handler = Callable[["Interpreter", Frame, Operation], None]

ARITHMETIC = {"+", "-", "*", "/", "%", "**"}
BITWISE = {"&", "|", "^", "<<", ">>"}


# Reading variables ---------------------------------------------------------------------------


BLOCK_READERS: dict[str, Callable[[BlockEnv], int]] = {
    "tx.gasprice": lambda block: block.gas_price,
    "block.number": lambda block: block.number,
    "block.timestamp": lambda block: block.timestamp,
    "now": lambda block: block.timestamp,
    "block.coinbase": lambda block: block.coinbase,
    "block.chainid": lambda block: block.chain_id,
    "chain.id": lambda block: block.chain_id,
    "block.basefee": lambda block: block.base_fee,
    "block.gaslimit": lambda block: block.gas_limit,
    "block.difficulty": lambda block: block.prevrandao,
    "block.prevrandao": lambda block: block.prevrandao,
}

FRAME_READERS: dict[str, Callable[[Frame], Value]] = {
    "msg.sender": lambda frame: frame.message.sender,
    "msg.value": lambda frame: frame.message.value,
    "msg.sig": lambda frame: frame.message.data[:4].ljust(4, b"\0"),
    "msg.data": lambda frame: BytesValue(frame.message.data),
    "tx.origin": lambda frame: frame.message.origin,
    "this": lambda frame: frame.instance.address,
    "self": lambda frame: frame.instance.address,
}


def environment(interp: "Interpreter", frame: Frame, name: str) -> Value:
    """The value of a Solidity or Vyper environment variable (`msg.sender`, `block.number`...)."""
    block_reader = BLOCK_READERS.get(name)
    if block_reader is not None:
        return block_reader(interp.block)
    reader = FRAME_READERS.get(name)
    if reader is not None:
        return reader(frame)
    if name == "self.balance":
        return interp.world.balances.get(frame.instance.address, 0)
    if name == "block.prevhash":
        return interp.block.block_hash(interp.block.number - 1)
    raise Unsupported(f"environment variable {name}")


def read_variable(interp: "Interpreter", frame: Frame, var: object) -> Value:
    if frame.ssa and isinstance(var, LocalIRVariable | StateIRVariable):
        from slither.slithir.interpreter.ssa import read_version

        return read_version(interp, frame, var)
    if isinstance(var, Constant):
        return interp.constant_value(var)
    if isinstance(var, ReferenceVariable):
        return frame.location(var).load()
    if isinstance(var, StateVariable | TopLevelVariable | SolidityVariable):
        return _read_global(interp, frame, var)
    if isinstance(var, list):
        # An array literal passed to a call (Vyper's ``x in [a, b]``, raw_log topics)
        items = [read_variable(interp, frame, item) for item in var]
        if not items:
            from slither.core.solidity_types.elementary_type import ElementaryType

            return ArrayValue(ElementaryType("bytes32"), [])
        return ArrayValue(static_type(var[0], items[0]), items)
    if isinstance(var, Contract) and var.is_library:
        return _library_address(interp, var)
    if isinstance(var, Function):
        operation = frame.operation
        if operation is None:
            return FunctionValue(var)
        return FunctionValue(function_value(frame.function, operation.node, var))
    return _read_local(interp, frame, var)


def _library_address(interp: "Interpreter", library: Contract) -> int:
    """`address(L)`: where the library is deployed (and linked)."""
    addresses = [a for a, i in interp.world.instances.items() if i.contract is library]
    if len(addresses) != 1:
        raise Unsupported(f"address of library {library.name} deployed {len(addresses)} times")
    return addresses[0]


def _read_global(
    interp: "Interpreter", frame: Frame, var: StateVariable | TopLevelVariable | SolidityVariable
) -> Value:
    """A variable outside the frame: state, top-level constant or environment variable."""
    if isinstance(var, StateVariable):
        return interp.read_state(frame, var)
    if isinstance(var, TopLevelVariable):
        return interp.read_constant(frame, var)
    return environment(interp, frame, var.name)


def _read_local(interp: "Interpreter", frame: Frame, var: object) -> Value:
    if not isinstance(var, Variable):
        raise Unsupported(f"cannot read {var!r}")
    if var in frame.variables:
        return frame.variables[var]
    if not isinstance(var, LocalVariable):
        raise InterpreterError(f"{var} read before it is assigned")
    frame.variables[var] = interp.initial_local(var)
    return frame.variables[var]


def static_type(var: object, value: Value) -> Type:
    """The Solidity type of an IR argument, inferred from its value if SlithIR lost it."""
    from slither.core.solidity_types.elementary_type import ElementaryType

    if isinstance(var, Variable | Constant | SolidityVariable):
        declared = value_type(var.type)
        if declared is not None:
            return declared
    if isinstance(value, bool):
        return ElementaryType("bool")
    if isinstance(value, bytes):
        return ElementaryType(f"bytes{len(value)}")
    if isinstance(value, BytesValue):
        return ElementaryType("string" if value.is_string else "bytes")
    if isinstance(value, int):
        return ElementaryType("uint256")
    if isinstance(value, StorageRef):
        return value.type
    raise Unsupported(f"cannot infer the type of {var}")


# CFG nodes -------------------------------------------------------------------------------------


def declare_uninitialized(interp: "Interpreter", frame: Frame, node: Node) -> None:
    var = node.variable_declaration
    if node.type is not NodeType.VARIABLE or var is None or node.expression is not None:
        return
    if var in frame.function.parameters:
        # The parameters of a Yul function are declared by the nodes of its entry
        return
    from slither.slithir.utils.ssa_builder import declaration_resets

    if not declaration_resets(node):
        # solc < 0.5: zeroed once, the first time (the variables of a function start at zero)
        if not frame.ssa and var not in frame.variables:
            frame.variables[var] = interp.initial_local(var)
        return
    if frame.ssa:
        from slither.slithir.interpreter.ssa import reset_declared

        reset_declared(frame, var)
    else:
        frame.variables[var] = interp.initial_local(var)


def node_irs(frame: Frame, node: Node) -> list[Operation]:
    return node.irs_ssa if frame.ssa else node.irs


def _execute_node(interp: "Interpreter", frame: Frame, node: Node) -> None:
    if node.type is NodeType.PLACEHOLDER:
        if frame.placeholder is None:
            raise InterpreterError("placeholder outside of a modifier")
        frame.placeholder()
        if frame.ssa:
            # The state versions after the body of the modified function (Placeholder)
            for ir in node.irs_ssa:
                interp.execute(frame, ir)
        return
    if node.type is NodeType.THROW:
        raise Revert(b"", "throw")
    declare_uninitialized(interp, frame, node)
    for ir in node_irs(frame, node):
        interp.execute(frame, ir)
        if frame.stopped:
            return


def step_node(interp: "Interpreter", frame: Frame, node: Node) -> Node | None:
    """Execute one node and return its successor."""
    if node.type in (NodeType.ASSEMBLY, NodeType.ENDASSEMBLY):
        from slither.slithir.interpreter.yul import entered_node

        entered_node(interp, frame, node)
    if node.type is NodeType.TRY:
        from slither.slithir.interpreter.calls import run_try

        return run_try(interp, frame, node)
    _execute_node(interp, frame, node)
    if frame.stopped:
        return None
    if node.type in (NodeType.IF, NodeType.IFLOOP):
        return node.son_true if frame.condition else node.son_false
    return node.sons[0] if node.sons else None


# Simple operations -----------------------------------------------------------------------------


def _assignment(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Assignment)
    interp.write(frame, ir.lvalue, interp.read(frame, ir.rvalue), _var_type(ir.rvalue))


def _int_kind(*candidates: Type | None) -> tuple[int, bool]:
    for candidate in candidates:
        if candidate is not None:
            info = int_info(candidate)
            if info is not None:
                return info
    return 256, False


def _var_type(var: object) -> Type | None:
    return value_type(var.type) if isinstance(var, Variable) else None


def _compare(op: str, a: Value, b: Value) -> bool:
    if isinstance(a, bytes) and isinstance(b, int) and not isinstance(b, bool):
        a = int.from_bytes(a, "big")
    if isinstance(b, bytes) and isinstance(a, int) and not isinstance(a, bool):
        b = int.from_bytes(b, "big")
    if isinstance(a, BytesValue) and isinstance(b, BytesValue):
        # Vyper compares Bytes and String values by content (solc has no such comparison)
        a, b = bytes(a.data), bytes(b.data)
    if op == "==":
        return a == b
    if op == "!=":
        return a != b
    if not isinstance(a, int | bytes) or not isinstance(b, type(a)):
        raise Unsupported(f"cannot compare {a!r} and {b!r}")
    if isinstance(a, bytes) and isinstance(b, bytes):
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
    if isinstance(a, int) and isinstance(b, int):
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
    raise Unsupported(f"cannot compare {a!r} and {b!r}")


def _bytes_bitwise(op: str, a: bytes, b: Value, legacy: bool) -> bytes:
    size = len(a)
    left = int.from_bytes(a, "big")
    if isinstance(b, bytes):
        right = int.from_bytes(b, "big")
    elif isinstance(b, int):
        right = b
    else:
        raise Unsupported(f"bitwise {op} with {b!r}")
    result = bitwise(op, left, right, (8 * size, False), legacy)
    return result.to_bytes(size, "big")


def _binary(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Binary)
    op = ir.type.value
    a = interp.read(frame, ir.variable_left)
    b = interp.read(frame, ir.variable_right)
    result: Value
    if ir.type in (BinaryType.ANDAND, BinaryType.OROR):
        result = (bool(a) and bool(b)) if op == "&&" else (bool(a) or bool(b))
    elif op in ("==", "!=", "<", ">", "<=", ">="):
        result = _compare(op, a, b)
    elif isinstance(a, bytes) and op in BITWISE:
        result = _bytes_bitwise(op, a, b, interp.version < (0, 5, 0))
    elif isinstance(a, int) and isinstance(b, int | bytes):
        right = int.from_bytes(b, "big") if isinstance(b, bytes) else b
        result = _integer_binary(interp, frame, ir, int(a), right)
    else:
        raise Unsupported(f"binary {op} on {a!r} and {b!r}")
    interp.write(frame, ir.lvalue, result)


def _is_pop_lowering(ir: Binary) -> bool:
    """`arr.pop()` is lowered to `length - 1`; on an empty array solc panics with 0x31."""
    return ir.origin is Origin.POP


def _integer_binary(interp: "Interpreter", frame: Frame, ir: Binary, a: int, b: int) -> int:
    op = ir.type.value
    kind = _int_kind(
        _var_type(ir.lvalue), _var_type(ir.variable_left), _var_type(ir.variable_right)
    )
    if op not in ARITHMETIC:
        return bitwise(op, a, b, kind, interp.version < (0, 5, 0))
    if op == "-" and a == 0 and _is_pop_lowering(ir):
        # pop() checks for an empty array even in unchecked blocks
        raise Panic(PanicCodes.POP_EMPTY)
    checked = frame.is_checked(ir) and interp.version >= (0, 8, 0)
    types = (_var_type(ir.lvalue), _var_type(ir.variable_left), _var_type(ir.variable_right))
    if op in ("*", "/") and any(t is not None and is_decimal(t) for t in types):
        return decimal_arithmetic(op, a, b, kind)
    return arithmetic(op, a, b, kind, checked)


def _unary(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Unary)
    value = interp.read(frame, ir.rvalue)
    result: Value
    if ir.type is UnaryType.BANG:
        result = not value
    elif isinstance(value, bytes):
        result = bytes(~byte & 0xFF for byte in value)
    elif isinstance(value, int):
        bits, signed = _int_kind(_var_type(ir.lvalue), _var_type(ir.rvalue))
        result = wrap(~value, bits, signed)
        lvalue_type = _var_type(ir.lvalue)
        if lvalue_type is not None and is_flag(lvalue_type):
            result &= flag_limit(lvalue_type) - 1
    else:
        raise Unsupported(f"unary {ir.type} on {value!r}")
    interp.write(frame, ir.lvalue, result)


def _condition(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Condition)
    frame.condition = bool(interp.read(frame, ir.value))


def _type_conversion(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, TypeConversion)
    value = interp.read(frame, ir.variable)
    if interp.vyper:
        from slither.slithir.interpreter.vyper.conversions import vyper_convert

        source = static_type(ir.variable, value) if not isinstance(value, tuple) else None
        interp.write(frame, ir.lvalue, vyper_convert(value, source, ir.type))
        return
    interp.write(frame, ir.lvalue, convert(value, ir.type))


def _unpack(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Unpack)
    values = interp.read(frame, ir.tuple)
    if not isinstance(values, tuple):
        raise InterpreterError(f"unpacking non-tuple {values!r}")
    interp.write(frame, ir.lvalue, values[ir.index])


def _return(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Return)
    values: list[Value] = []
    for var in ir.values:
        value = interp.read(frame, var)
        if isinstance(value, tuple):
            values.extend(value)
        else:
            values.append(value)
    frame.returned = values
    frame.stopped = True


def _nop(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    return


# References --------------------------------------------------------------------------------


def index_location(frame: Frame, base: Value, key: Value) -> Location:
    storage = frame.storage
    if isinstance(base, StorageRef):
        t = unalias(base.type)
        if isinstance(t, MappingType):
            return StorageLocation(storage, storage.mapping_entry(base, key))
        index = _as_index(key)
        if is_dynamic_bytes(t):
            check_index(index, storage.length(base))
            return StorageByteLocation(storage, base, index)
        return StorageLocation(storage, storage.element(base, index))
    index = _as_index(key)
    if isinstance(base, ArrayValue):
        check_index(index, len(base.items))
        location = MemoryLocation(storage, base, index, frame.vyper)
        if in_calldata(base):
            # solc checks a calldata item where it is accessed, even if it is not used
            location.load()
        return location
    if isinstance(base, BytesValue):
        check_index(index, len(base.data))
        return ByteLocation(base, index)
    if isinstance(base, bytes):
        check_index(index, len(base))
        return ValueLocation(base[index : index + 1])
    raise Unsupported(f"cannot index {base!r}")


def _as_index(key: Value) -> int:
    if isinstance(key, bool) or not isinstance(key, int):
        raise Unsupported(f"non-integer index {key!r}")
    return key


def _index(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Index)
    base = interp.read(frame, ir.variable_left)
    key = interp.read(frame, ir.variable_right)
    frame.locations[ir.lvalue] = index_location(frame, base, key)


def _slice_bound(interp: "Interpreter", frame: Frame, bound: object, default: int) -> int:
    if bound is None:
        return default
    value = interp.read(frame, bound)
    if isinstance(value, bool) or not isinstance(value, int):
        raise Unsupported(f"slice bound {value!r}")
    return value


def _index_range(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, IndexRange)
    base = interp.read(frame, ir.base)
    if isinstance(base, BytesValue):
        items: bytes | bytearray | MutableSequence[Value] = base.data
    elif isinstance(base, ArrayValue):
        items = base.items
    else:
        raise Unsupported(f"slice of {base!r}")
    start = _slice_bound(interp, frame, ir.start, 0)
    end = _slice_bound(interp, frame, ir.end, len(items))
    if start > end or end > len(items):
        raise Revert(b"", "slice out of bounds")
    if isinstance(base, BytesValue):
        result: Value = BytesValue(base.data[start:end], base.is_string)
    else:
        # A slice of calldata stays in calldata: its items are checked when read
        result = ArrayValue(base.elem_type, base.items[start:end])
    interp.write(frame, ir.lvalue, result)


def _contract_member(
    interp: "Interpreter", frame: Frame, contract: Contract, name: str
) -> Location:
    for var in contract.state_variables:
        if var.name == name and var.is_constant:
            return ValueLocation(interp.read_constant(frame, var))
    functions = [f for f in contract.functions if f.name == name]
    if len(functions) == 1:
        # `C.f`, as abi.encodeCall takes it
        return ValueLocation(FunctionValue(functions[0]))
    raise Unsupported(f"member {name} of contract {contract.name}")


def member(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Member)
    left = ir.variable_left
    name = str(ir.variable_right)
    location: Location
    if isinstance(left, Enum):
        location = ValueLocation(left.values.index(name))
    elif isinstance(left, Contract):
        location = _contract_member(interp, frame, left, name)
    else:
        base = interp.read(frame, left)
        reference_type = ir.lvalue.type
        if isinstance(reference_type, FunctionRefType) and isinstance(base, int):
            # this.f, c.f: an external function pointer
            location = ValueLocation(external_pointer(base, reference_type.function))
        elif isinstance(base, StructValue):
            location = MemoryLocation(frame.storage, base, name, frame.vyper)
            if in_calldata(base):
                location.load()
        elif isinstance(base, StorageRef) and struct_of(unalias(base.type)) is not None:
            location = StorageLocation(frame.storage, frame.storage.member(base, name))
        elif isinstance(base, FunctionValue) and base.is_external and name in _FUNCTION_PARTS:
            location = FunctionPartLocation(interp, frame, left, name, ir.lvalue)
        else:
            raise Unsupported(f"member {name} of {base!r}")
    frame.locations[ir.lvalue] = location


_FUNCTION_PARTS = ("address", "selector")


class FunctionPartLocation:
    """`f.address` or `f.selector` of an external function variable (assignable in assembly)."""

    def __init__(
        self, interp: "Interpreter", frame: Frame, var: object, part: str, reference: object
    ) -> None:
        self.interp = interp
        self.frame = frame
        self.var = var
        self.part = part
        self.reference = reference

    def _pointer(self) -> FunctionValue:
        pointer = self.interp.read(self.frame, self.var)
        assert isinstance(pointer, FunctionValue)
        return pointer

    def load(self) -> Value:
        pointer = self._pointer()
        if self.part == "address":
            return pointer.address or 0
        return pointer.selector or bytes(4)

    def store(self, value: Value) -> None:
        pointer = self._pointer()
        if self.part == "address" and isinstance(value, int):
            pointer = FunctionValue(None, value, pointer.selector)
        elif self.part == "selector" and isinstance(value, bytes):
            pointer = FunctionValue(None, pointer.address, value)
        else:
            raise Unsupported(f"{self.part} of a function assigned {value!r}")
        # In SSA form, the write defines the version the reference points to (its weak update
        # copied the function value before the write)
        target = getattr(self.reference, "points_to", None) if self.frame.ssa else None
        self.interp.write(self.frame, target if target is not None else self.var, pointer)

    def delete(self) -> None:
        raise InterpreterError(f"cannot delete the {self.part} of a function")


def external_pointer(address: int, function: Function) -> FunctionValue:
    from slither.slithir.interpreter.abi import selector_of
    from slither.slithir.interpreter.types import type_of

    types = [type_of(p) for p in function.parameters]
    return FunctionValue(None, address, selector_of(function.name, types))


def length(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Length)
    array_type = _var_type(ir.value)
    bound = array_type.max_length if isinstance(array_type, BoundedArrayType) else None
    location = LengthLocation(frame.storage, interp.read(frame, ir.value), bound)
    frame.locations[ir.lvalue] = location


def _deleted(ir: Delete) -> object:
    """The deleted variable (any kind of variable, despite the narrower annotation)."""
    return ir.variable


def _define_version_after_delete(
    interp: "Interpreter", frame: Frame, ir: Delete, reference: ReferenceVariable
) -> None:
    """In SSA form, `x_2 = delete REF` (REF pointing into x_1) defines the version x_2 of the
    local variable deleted into; it holds the same (memory) value as x_1, now modified."""
    origin = reference.points_to_origin
    lvalue = ir.lvalue
    if frame.ssa and isinstance(lvalue, LocalIRVariable) and isinstance(origin, LocalIRVariable):
        if lvalue is not origin:
            interp.write(frame, lvalue, interp.read(frame, origin))


def _delete(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Delete)
    var = _deleted(ir)
    if isinstance(var, ReferenceVariable):
        location = frame.location(var)
        if isinstance(location, ByteLocation) and interp.legacy and interp.version < (0, 8, 37):
            location.delete_word()
        else:
            location.delete()
        _define_version_after_delete(interp, frame, ir, var)
    elif isinstance(var, StateVariable) and var.is_immutable:
        # An immutable is not in storage: deleting it in the constructor resets its value
        interp.write(frame, ir.lvalue or var, default_value(type_of(var)))
    elif isinstance(var, StateVariable):
        frame.storage.clear(interp.state_ref(frame.instance, var))
    elif isinstance(var, Variable):
        # In SSA form, `v_2 = delete v_1` defines the version v_2
        interp.write(frame, ir.lvalue or var, interp.initial_local(var))
    else:
        raise Unsupported(f"delete {var!r}")


# Allocation ------------------------------------------------------------------------------------


MAX_ALLOCATION = 1 << 20


def _allocation_size(interp: "Interpreter", value: Value, element_size: int) -> int:
    """The length of a new memory array (`element_size` bytes per element, 1 for bytes)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise Unsupported(f"allocation size {value!r}")
    if value >= 1 << 64:
        raise Panic(PanicCodes.ALLOCATION)
    if value > MAX_ALLOCATION:
        # The legacy code generator has no limit: it runs out of gas; via-IR panics when the
        # free memory pointer would pass the limit (the pointer is taken to be at its start)
        data = (value * element_size + 31) // 32 * 32
        via_ir = not (interp.legacy or interp.vyper)
        if via_ir and FREE_MEMORY_START + 32 + data > MEMORY_POINTER_LIMIT:
            raise Panic(PanicCodes.ALLOCATION)
        raise Unsupported(f"allocation of {value} elements")
    return value


def _new_array(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, NewArray)
    length = _allocation_size(interp, interp.read(frame, ir.arguments[0]), 32)
    elem = ir.array_type.type
    interp.write(frame, ir.lvalue, ArrayValue(elem, [default_value(elem) for _ in range(length)]))


def _new_elementary_type(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, NewElementaryType)
    length = _allocation_size(interp, interp.read(frame, ir.arguments[0]), 1)
    interp.write(frame, ir.lvalue, BytesValue(bytes(length), ir.type.name == "string"))


def _new_structure(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, NewStructure)
    from slither.core.solidity_types.user_defined_type import UserDefinedType

    struct = ir.structure
    members = [(n, t) for n, t in struct_members(struct) if not isinstance(t, MappingType)]
    if len(members) != len(ir.arguments):
        raise Unsupported(f"struct {struct.name} built with {len(ir.arguments)} arguments")
    fields: dict[str, Value] = {}
    for (name, member_type), arg in zip(members, ir.arguments, strict=True):
        fields[name] = to_memory_value(frame.storage, interp.read(frame, arg), member_type)
    interp.write(frame, ir.lvalue, StructValue(UserDefinedType(struct), fields))


def _init_array(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, InitArray)
    lvalue_type = _var_type(ir.lvalue)
    target = unalias(lvalue_type) if lvalue_type is not None else None
    if not isinstance(target, ArrayType):
        raise Unsupported(f"array literal of type {target}")
    values = [interp.read(frame, v) for v in ir.init_values]
    length = fixed_length(target)
    if length is not None and length != len(values):
        raise Unsupported(f"array literal of {len(values)} elements for {target}")
    items = [to_memory_value(frame.storage, v, target.type) for v in values]
    interp.write(frame, ir.lvalue, ArrayValue(target.type, items))


HANDLERS: dict[type, Handler] = {
    Assignment: _assignment,
    Binary: _binary,
    Unary: _unary,
    Condition: _condition,
    TypeConversion: _type_conversion,
    Unpack: _unpack,
    Return: _return,
    Nop: _nop,
    Index: _index,
    IndexRange: _index_range,
    Member: member,
    Length: length,
    Delete: _delete,
    NewArray: _new_array,
    NewElementaryType: _new_elementary_type,
    NewStructure: _new_structure,
    InitArray: _init_array,
    Placeholder: _nop,
}


# The handler of each operation class, found through its MRO once
_RESOLVED_HANDLERS: dict[type, Handler] = {}


def _handler(operation_type: type) -> Handler | None:
    handler = _RESOLVED_HANDLERS.get(operation_type)
    if handler is not None:
        return handler
    from slither.slithir.interpreter.calls import CALL_HANDLERS

    for cls in operation_type.__mro__:
        handler = HANDLERS.get(cls) or CALL_HANDLERS.get(cls)
        if handler is not None:
            _RESOLVED_HANDLERS[operation_type] = handler
            return handler
    return None


def execute_operation(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    scope = ir.node.scope
    if isinstance(scope, Scope) and scope.is_yul:
        from slither.slithir.interpreter.yul import YUL_HANDLERS

        yul_handler = YUL_HANDLERS.get(type(ir))
        if yul_handler is not None:
            yul_handler(interp, frame, ir)
            return
    handler = _handler(type(ir))
    if handler is None:
        raise Unsupported(f"operation {type(ir).__name__}: {ir}")
    handler(interp, frame, ir)
