"""Inline assembly (Yul) on the interpreter's state.

The operations of the nodes of an assembly block work on 256-bit words. A Solidity variable that
assembly reads or assigns denotes, as in solc:

- a value type: its value, cleaned (signed integers sign extended, `bytesN` left aligned);
- a state variable: its slot (`x.slot`; `x.offset` is a member, see parse_yul._with_suffix), and
  `sstore(x.slot, v)` is lowered to the assignment `x := v` of the whole slot word;
- a storage pointer: its slot, and assigning it (`p.slot := s`) moves it to the start of slot s;
- a memory reference: its address (see memory.Memory), and assigning it makes it the object of
  its type at that address;
- a calldata reference: its offset in the calldata (only for the parameters of the function
  that the message called).

`gas()` gives a word the interpreter cannot know: it may only be passed as the gas of a call.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.scope import Scope
from slither.core.declarations.function import Function
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.errors import Unsupported
from slither.slithir.interpreter.frame import Frame, ValueLocation
from slither.slithir.interpreter.memory import (
    WORD_MASK,
    Memory,
    clean_value_of,
    is_memory_object,
    word_of,
)
from slither.slithir.interpreter.types import (
    is_dynamic_bytes,
    is_string,
    is_value_type,
    struct_of,
    type_of,
    unalias,
)
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    StorageRef,
    StructValue,
    Value,
)
from slither.slithir.operations import (
    Assignment,
    Binary,
    InternalCall,
    Length,
    Member,
    Operation,
    SolidityCall,
    TypeConversion,
    Unary,
    UnaryType,
)
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.reference import ReferenceVariable
from slither.slithir.variables.state_variable import StateIRVariable
from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.tuple import TupleVariable

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Handler = Callable[["Interpreter", Frame, Operation], None]

SIGN_BIT = 1 << 255
WORD = 1 << 256


class GasLeft(int):
    """The word `gas()` gives: the gas left, which the interpreter does not model."""


class Address(int):
    """A word computed from a memory address. Solidity allocations do not move the free memory
    pointer of the interpreter like they move solc's, so such a word may only stay in assembly
    (or point to a memory value): a Solidity value or storage word made of it is not modelled."""


def derived(word: int, *operands: int) -> int:
    """`word`, an Address when one of the operands it is computed from is."""
    if any(isinstance(operand, Address) for operand in operands):
        return Address(word)
    return word


def is_yul(node: Node) -> bool:
    scope = node.scope
    return isinstance(scope, Scope) and scope.is_yul


def memory_of(interp: "Interpreter") -> Memory:
    return interp.context.memory


# Blocks ------------------------------------------------------------------------------------


def enter_block(interp: "Interpreter", frame: Frame, node: Node) -> None:
    """At the ASSEMBLY node of a block: write the memory values Solidity code changed, and give
    an address to those the frame holds (solc allocated them before the block)."""
    if not is_yul(node):
        raise Unsupported(f"inline assembly of solc < 0.6 in {frame.function.canonical_name}")
    if node is frame.function.entry_point:
        # The entry of a Yul function, which only runs inside a block
        return
    memory = memory_of(interp)
    memory.flush()
    for var, value in list(frame.variables.items()):
        t = getattr(var, "type", None)
        # Calldata variables are offsets in the calldata, not memory objects
        in_calldata = getattr(var, "location", None) == "calldata"
        if isinstance(t, Type) and not in_calldata and _holds_memory_object(value, t):
            assert isinstance(value, BytesValue | ArrayValue | StructValue)
            memory.address_of(value, t)


def leave_block(interp: "Interpreter", frame: Frame) -> None:
    """At the ENDASSEMBLY node: read back the memory values from what assembly wrote."""
    memory_of(interp).load()
    for var, moved in frame.moved_calldata.items():
        if not interp.legacy and _past_calldata(frame, moved, frame.calldata[var]):
            # via-IR checks, in some of the uses of the calldata, that it ends in the calldata
            raise Unsupported(f"calldata {var} moved past the end of the calldata")
    frame.moved_calldata.clear()


def _holds_memory_object(value: Value, t: Type) -> bool:
    t = unalias(t)
    if isinstance(value, BytesValue):
        return is_dynamic_bytes(t)
    if isinstance(value, ArrayValue):
        return isinstance(t, ArrayType)
    return isinstance(value, StructValue) and struct_of(t) is not None


# Reading and writing variables ---------------------------------------------------------------


def _declared(var: object) -> object:
    """The variable an SSA version is a version of."""
    if isinstance(var, StateIRVariable | LocalIRVariable):
        return var.non_ssa_version
    return var


def _is_reference(var: object) -> bool:
    t = getattr(var, "type", None)
    return isinstance(t, Type) and not is_value_type(t)


def read_word(interp: "Interpreter", frame: Frame, var: object) -> int:
    """The word that `var` denotes in assembly."""
    if isinstance(var, Constant):
        return _constant_word(interp, var)
    location = _location_word(interp, frame, var)
    if location is not None:
        return location
    value = interp.read(frame, var)
    if isinstance(value, StorageRef):
        return value.slot
    if is_memory_object(value):
        assert isinstance(value, BytesValue | ArrayValue | StructValue)
        return Address(memory_of(interp).address_of(value, _type(var)))
    if isinstance(value, GasLeft | Address):
        return value
    return word_of(value)


def _location_word(interp: "Interpreter", frame: Frame, var: object) -> int | None:
    """The word of a variable that denotes where it is: the slot of a state variable, the
    calldata offset of a calldata variable, a selector (right aligned)."""
    declared = _declared(var)
    if isinstance(declared, StateVariable) and not declared.is_constant:
        return interp.state_ref(frame.instance, declared).slot
    if isinstance(declared, LocalVariable) and _is_reference(declared):
        if declared.location == "calldata":
            return _calldata_offset(frame, declared)
    if _is_selector(frame, var):
        selector = frame.location(var).load()
        assert isinstance(selector, bytes)
        return int.from_bytes(selector, "big")
    return None


def _is_selector(frame: Frame, var: object) -> bool:
    if not isinstance(var, ReferenceVariable):
        return False
    from slither.slithir.interpreter.operations import FunctionPartLocation

    location = frame.locations.get(var)
    return isinstance(location, FunctionPartLocation) and location.part == "selector"


def _constant_word(interp: "Interpreter", constant: Constant) -> int:
    value = interp.constant_value(constant)
    if isinstance(value, BytesValue):
        # A string literal is the word of its bytes, left aligned
        if len(value.data) > 32:
            raise Unsupported(f"string literal of {len(value.data)} bytes in assembly")
        return int.from_bytes(bytes(value.data).ljust(32, b"\0"), "big")
    return word_of(value)


def _calldata_offset(frame: Frame, var: LocalVariable) -> int:
    offset = frame.calldata.get(var)
    if offset is None:
        raise Unsupported(f"calldata offset of {var.name} in assembly (not a parameter)")
    return offset


# The longest calldata `bytes` assembly may make (a length beyond the calldata reads zeros)
MAX_CALLDATA_LENGTH = 1 << 20


def check_number(*words: int) -> None:
    if any(isinstance(word, GasLeft) for word in words):
        raise Unsupported("gas() used as a number (gas is not modelled)")


def check_value(*words: int) -> None:
    """The words become values outside assembly (Solidity variables, storage, logs)."""
    check_number(*words)
    if any(isinstance(word, Address) for word in words):
        raise Unsupported("a memory address leaves assembly (the free memory pointer differs)")


def _write_raw(frame: Frame, var: object, value: Value) -> None:
    if frame.ssa and isinstance(var, LocalIRVariable):
        from slither.slithir.interpreter.ssa import write_raw

        write_raw(frame, var, value)
    else:
        frame.variables[var] = value


# The variables the Yul code of each function declares, filled as the functions run
_YUL_VARIABLES: Analysis[dict[Function, set[object]]] = Analysis("yul-variables", lambda _: {})


def _yul_variables(function: Function) -> set[object]:
    """The variables that Yul code of `function` declares."""
    cache = function.compilation_unit.analyses.get(_YUL_VARIABLES)
    if function not in cache:
        cache[function] = {
            node.variable_declaration
            for node in function.nodes
            if node.type is NodeType.VARIABLE and is_yul(node)
        }
    return cache[function]


def write_word(interp: "Interpreter", frame: Frame, var: object, word: int) -> None:
    """`var := word` in assembly."""
    declared = _declared(var)
    if isinstance(var, TemporaryVariable) or declared in _yul_variables(frame.function):
        _write_raw(frame, var, word)
        return
    if _is_memory_reference(declared):
        # A pointer to a memory value: any address, approximate or not
        interp.write(frame, var, memory_of(interp).object_at(word, _type(var), read=False))
        return
    check_value(word)
    if isinstance(declared, StateVariable):
        _store_slot(interp, frame, declared, word)
        return
    t = getattr(var, "type", None)
    if not isinstance(t, Type):
        raise Unsupported(f"assignment in assembly to {var} of unknown type")
    if _is_selector(frame, var):
        frame.location(var).store((word & 0xFFFFFFFF).to_bytes(4, "big"))
        return
    if isinstance(var, ReferenceVariable):
        frame.location(var).store(clean_value_of(word, t))
        return
    interp.write(frame, var, _value_of_word(declared, word, t))


def _type(var: object) -> Type:
    t = getattr(var, "type", None)
    if not isinstance(t, Type):
        raise Unsupported(f"assignment in assembly to {var} of unknown type")
    return t


def _is_memory_reference(declared: object) -> bool:
    return (
        isinstance(declared, LocalVariable)
        and _is_reference(declared)
        and not declared.is_storage
        and declared.location != "calldata"
    )


def _value_of_word(declared: object, word: int, t: Type) -> Value:
    if is_value_type(t):
        return clean_value_of(word, t)
    if isinstance(declared, LocalVariable) and declared.is_storage:
        return StorageRef(t, word, 0)
    raise Unsupported(f"assignment of the calldata variable {declared} in assembly")


def _store_slot(interp: "Interpreter", frame: Frame, declared: StateVariable, word: int) -> None:
    """`sstore(x.slot, word)`, lowered to `x := word`."""
    ref = interp.state_ref(frame.instance, declared)
    frame.storage.store(ref.slot, word)
    storage_written(interp, frame)


def storage_written(interp: "Interpreter", frame: Frame) -> None:
    """Assembly wrote a storage slot: the SSA versions of the state variables, which SSA does
    not define for raw writes, take the values in storage."""
    if frame.ssa:
        from slither.slithir.interpreter.ssa import storage_changed

        storage_changed(interp, frame)


# Operations --------------------------------------------------------------------------------


def _assignment(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Assignment)
    write_word(interp, frame, ir.lvalue, read_word(interp, frame, ir.rvalue))


def _signed(word: int) -> int:
    return word - WORD if word & SIGN_BIT else word


def _is_signed(var: object) -> bool:
    t = getattr(var, "type", None)
    return isinstance(t, ElementaryType) and t.name == "int256"


def _divide(op: str, a: int, b: int, signed: bool) -> int:
    if b == 0:
        return 0
    if not signed:
        return a // b if op == "/" else a % b
    x, y = _signed(a), _signed(b)
    quotient = abs(x) // abs(y)
    if op == "/":
        return (quotient if (x < 0) == (y < 0) else -quotient) & WORD_MASK
    remainder = abs(x) % abs(y)
    return (-remainder if x < 0 else remainder) & WORD_MASK


def _shift(op: str, a: int, b: int, signed: bool) -> int:
    if op == "<<":
        return (a << b) & WORD_MASK if b < 256 else 0
    if not signed:
        return a >> b if b < 256 else 0
    return (_signed(a) >> min(b, 256)) & WORD_MASK


def _compare(op: str, a: int, b: int, signed: bool) -> int:
    if signed:
        a, b = _signed(a), _signed(b)
    return int(a < b if op == "<" else a > b)


_ARITHMETIC: dict[str, Callable[[int, int], int]] = {
    "+": lambda a, b: (a + b) & WORD_MASK,
    "-": lambda a, b: (a - b) & WORD_MASK,
    "*": lambda a, b: (a * b) & WORD_MASK,
    "**": lambda a, b: pow(a, b, WORD),
    "&": lambda a, b: a & b,
    "|": lambda a, b: a | b,
    "^": lambda a, b: a ^ b,
    "==": lambda a, b: int(a == b),
}


def binary_word(op: str, a: int, b: int, signed: bool) -> int:
    simple = _ARITHMETIC.get(op)
    if simple is not None:
        return simple(a, b)
    if op in ("/", "%"):
        return _divide(op, a, b, signed)
    if op in ("<<", ">>"):
        return _shift(op, a, b, signed)
    if op in ("<", ">"):
        return _compare(op, a, b, signed)
    raise Unsupported(f"operator {op} in assembly")


def _binary(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Binary)
    a = read_word(interp, frame, ir.variable_left)
    b = read_word(interp, frame, ir.variable_right)
    check_number(a, b)
    # sdiv, smod, slt, sgt and sar convert their operands to int256 (the shift amount of sar
    # stays unsigned)
    signed = _is_signed(ir.variable_left)
    result = derived(binary_word(ir.type.value, a, b, signed), a, b)
    write_word(interp, frame, ir.lvalue, result)


def _unary(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Unary)
    value = read_word(interp, frame, ir.rvalue)
    check_number(value)
    result = int(value == 0) if ir.type is UnaryType.BANG else ~value & WORD_MASK
    write_word(interp, frame, ir.lvalue, derived(result, value))


def _type_conversion(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    """The conversions to int256 and back around signed operations, and `address()`: words
    stay as they are."""
    assert isinstance(ir, TypeConversion)
    write_word(interp, frame, ir.lvalue, read_word(interp, frame, ir.variable))


def _member(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Member)
    declared = _declared(ir.variable_left)
    if isinstance(declared, StateVariable) and str(ir.variable_right) == "offset":
        ref = interp.state_ref(frame.instance, declared)
        frame.locations[ir.lvalue] = ValueLocation(ref.offset)
        return
    if _is_calldata(declared) and str(ir.variable_right) == "offset":
        assert isinstance(declared, LocalVariable)
        location = CalldataPartLocation(interp, frame, declared, "offset", ir.lvalue)
        frame.locations[ir.lvalue] = location
        return
    from slither.slithir.interpreter.operations import member

    member(interp, frame, ir)


def _length(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Length)
    declared = _declared(ir.value)
    if _is_calldata(declared):
        assert isinstance(declared, LocalVariable)
        location = CalldataPartLocation(interp, frame, declared, "length", ir.lvalue)
        frame.locations[ir.lvalue] = location
        return
    from slither.slithir.interpreter.operations import length

    length(interp, frame, ir)


def _is_calldata(declared: object) -> bool:
    return isinstance(declared, LocalVariable) and declared.location == "calldata"


class CalldataPartLocation:
    """`x.offset` or `x.length` of a calldata array or `bytes` in assembly: assigning one makes
    `x` the calldata at the new offset and length."""

    def __init__(
        self,
        interp: "Interpreter",
        frame: Frame,
        var: LocalVariable,
        part: str,
        reference: object,
    ) -> None:
        self.interp = interp
        self.frame = frame
        self.var = var
        self.part = part
        self.reference = reference
        # The SSA version the reference points to, which a write defines
        self.target = getattr(reference, "points_to", None) if frame.ssa else None

    def _value(self) -> Value:
        return self.interp.read(self.frame, self.target if self.target is not None else self.var)

    def _length(self) -> int:
        value = self._value()
        if isinstance(value, BytesValue):
            return len(value.data)
        if isinstance(value, ArrayValue):
            return len(value.items)
        raise Unsupported(f"length of calldata {value!r} in assembly")

    def load(self) -> Value:
        if self.part == "offset":
            return _calldata_offset(self.frame, self.var)
        return self._length()

    def store(self, value: Value) -> None:
        if isinstance(value, bool) or not isinstance(value, int):
            raise Unsupported(f"calldata {self.part} assigned {value!r}")
        offset = value if self.part == "offset" else _calldata_offset(self.frame, self.var)
        length = value if self.part == "length" else self._length()
        moved = _calldata_at(self.frame, type_of(self.var), offset, length)
        self.frame.moved_calldata[self.var] = moved
        self.frame.calldata[self.var] = offset
        self.interp.write(self.frame, self.target if self.target is not None else self.var, moved)

    def delete(self) -> None:
        raise Unsupported(f"delete of the calldata {self.part} of {self.var.name}")


def _past_calldata(frame: Frame, value: Value, offset: int) -> bool:
    from slither.slithir.interpreter.abi import is_dynamic, static_size

    if isinstance(value, BytesValue):
        return offset + len(value.data) > len(frame.message.data)
    assert isinstance(value, ArrayValue)
    stride = 32 if is_dynamic(value.elem_type) else static_size(value.elem_type)
    return offset + len(value.items) * stride > len(frame.message.data)


def _calldata_at(frame: Frame, t: Type, offset: int, length: int) -> Value:
    """The calldata `bytes` or dynamic array of type `t` whose items start at `offset` (in the
    calldata, selector included); reading past the end of the calldata gives zeros."""
    from slither.slithir.interpreter.calldata import CalldataItems

    data = frame.message.data
    t = unalias(t)
    if is_dynamic_bytes(t):
        if length > MAX_CALLDATA_LENGTH:
            raise Unsupported(f"calldata of {length} bytes in assembly")
        return BytesValue(data[offset : offset + length].ljust(length, b"\0"), is_string(t))
    if not isinstance(t, ArrayType) or offset < 4:
        raise Unsupported(f"calldata {t} at {offset} in assembly")
    return ArrayValue(t.type, CalldataItems(data[4:], t.type, offset - 4, range(length)))


def _internal_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    """A call of a Yul function, with words as arguments and results."""
    assert isinstance(ir, InternalCall)
    function = ir.function
    if function is None:
        raise Unsupported(f"unresolved call in assembly {ir}")
    args = [read_word(interp, frame, arg) for arg in ir.arguments]
    results = interp.call(function, args, frame.instance, frame.message)
    words = [r if isinstance(r, int) else word_of(r) for r in results]
    lvalue = ir.lvalue
    if isinstance(lvalue, TupleVariable):
        _write_raw(frame, lvalue, tuple(words))
    elif lvalue is not None and words:
        write_word(interp, frame, lvalue, words[0])


def _solidity_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    from slither.slithir.interpreter.yul_builtins import YUL_BUILTINS, check_arguments

    assert isinstance(ir, SolidityCall)
    name = ir.function.name
    builtin = YUL_BUILTINS.get(name)
    if builtin is None:
        # The builtins lowered to Solidity ones (balance, ...)
        from slither.slithir.interpreter.builtins import solidity_call

        solidity_call(interp, frame, ir)
        return
    args = [read_word(interp, frame, arg) for arg in ir.arguments]
    check_arguments(name, args)
    result = builtin(interp, frame, args)
    if ir.lvalue is not None and result is not None:
        write_word(interp, frame, ir.lvalue, result)


YUL_HANDLERS: dict[type, Handler] = {
    Assignment: _assignment,
    Binary: _binary,
    Unary: _unary,
    TypeConversion: _type_conversion,
    Member: _member,
    Length: _length,
    InternalCall: _internal_call,
    SolidityCall: _solidity_call,
}


def entered_node(interp: "Interpreter", frame: Frame, node: Node) -> None:
    """The block boundaries: ASSEMBLY and ENDASSEMBLY nodes."""
    if node.type is NodeType.ASSEMBLY:
        enter_block(interp, frame, node)
    elif node.type is NodeType.ENDASSEMBLY:
        leave_block(interp, frame)
