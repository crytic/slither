"""Storage slots computed by keccak256.

solc lays out the elements of mappings and dynamic arrays (and long bytes and strings) at
keccak256-computed slots, and ERC-7201 namespaces and hand-written storage (solady's
`keccak256(seed, key)`) do the same. Such a slot, possibly offset by a constant, is never a
declared variable's own slot or a small constant: a collision is cryptographically
negligible. It may hold the elements of any declared mapping or dynamic array.
"""

from collections.abc import Callable
from typing import cast

from slither.core.declarations.function import Function
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    MappingType,
    StructureType,
)
from slither.analyses.access_path import HashInput
from slither.analyses.constant_value import folded_variable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    InternalCall,
    Operation,
    Return,
    SolidityCall,
    TypeConversion,
    Unary,
    UnaryType,
)
from slither.slithir.variables import Constant
from slither.core.declarations.binding import inline_callee

_HASHES = ("keccak256(", "sha3(")
# Offsetting a hashed slot by a constant keeps it a hashed slot (a struct field, an element),
# and so does adding any value to it (an array element)
_OFFSETS = (BinaryType.ADDITION, BinaryType.SUBTRACTION, BinaryType.OR, BinaryType.CARET)
_KEY_DEFINITIONS = "SLOTS_SSA_DEFINITIONS"


def _definitions(function: Function) -> dict[object, list[Operation]]:
    if _KEY_DEFINITIONS in function.context:
        return cast("dict[object, list[Operation]]", function.context[_KEY_DEFINITIONS])
    definitions: dict[object, list[Operation]] = {}
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = ir.lvalue
            if lvalue is not None:
                definitions.setdefault(lvalue, []).append(ir)
    function.context[_KEY_DEFINITIONS] = definitions
    return definitions


def _hash_of(ir: Operation, function: Function, seen: set[Function]) -> Operation | None:
    """The keccak256 operation ir's value is computed from, if it is a hashed slot."""
    if isinstance(ir, SolidityCall):
        return ir if ir.function.name.startswith(_HASHES) else None
    if isinstance(ir, Assignment):
        return _hash_of_value(ir.rvalue, function, seen)
    if isinstance(ir, TypeConversion):
        return _hash_of_value(ir.variable, function, seen)
    if isinstance(ir, Binary) and ir.type in _OFFSETS:
        left, right = ir.variable_left, ir.variable_right
        if isinstance(right, Constant):
            return _hash_of_value(left, function, seen)
        if isinstance(left, Constant):
            return _hash_of_value(right, function, seen)
        if ir.type is BinaryType.ADDITION:
            # keccak256(p) + i: an element of the region at that hash, as solc lays out
            # dynamic arrays (offsets far smaller than the distance between two hashes)
            return _hash_of_value(left, function, seen) or _hash_of_value(right, function, seen)
        return None
    callee = inline_callee(function, ir) if isinstance(ir, InternalCall) else None
    if callee is not None:
        return _returned_hash(callee, seen)
    return None


def _hash_of_value(value: object, function: Function, seen: set[Function]) -> Operation | None:
    definitions = _definitions(function).get(value, [])
    if len(definitions) != 1:
        return None
    return _hash_of(definitions[0], function, seen)


def _returned_hash(callee: Function, seen: set[Function]) -> Operation | None:
    """The hash a function with a single return value always returns."""
    if callee in seen or len(callee.returns) != 1:
        return None
    seen.add(callee)
    hashes: list[Operation] = []
    for node in callee.nodes:
        for ir in node.irs_ssa_of(Return):
            values = ir.values
            found = _hash_of_value(values[0], callee, seen) if len(values) == 1 else None
            if found is None:
                return None
            hashes.append(found)
    # Without an explicit return, the named return variable holds the result
    if not hashes:
        for version in callee.returns_ssa:
            found = _hash_of_value(version, callee, seen)
            if found is not None:
                hashes.append(found)
    return hashes[0] if hashes else None


_MSTORE = "mstore(uint256,uint256)"
_MSTORE8 = "mstore8(uint256,uint256)"
_MAX_HASHED = 256
_MAX_STATEMENTS = 64


def hash_input(keccak: SolidityCall, function: Function) -> HashInput | None:
    """The input of a Yul `keccak256(p, n)` with constant p and n: the bytes the straight-line
    statements before it store there (`mstore(0x0c, SEED)`, `mstore(0x00, caller())`), the
    latest store of each byte winning. Bytes no store reaches are unknown."""
    if keccak.function.name != "keccak256(uint256,uint256)" or len(keccak.arguments) != 2:
        return None
    start = constant_slot(keccak.arguments[0], function)
    length = constant_slot(keccak.arguments[1], function)
    if start is None or length is None or length > _MAX_HASHED:
        return None
    data: list[int | None] = [None] * length
    known = [False] * length
    for ir in _statements_before(keccak):
        if not isinstance(ir, SolidityCall) or ir.function.name not in (_MSTORE, _MSTORE8):
            if isinstance(ir, (InternalCall, SolidityCall)) and not _is_pure_builtin(ir):
                break
            continue
        offset = constant_slot(ir.arguments[0], function)
        if offset is None:
            break
        value = constant_slot(ir.arguments[1], function)
        width = 1 if ir.function.name == _MSTORE8 else 32
        word = None if value is None else (value & 0xFF if width == 1 else value)
        for index in range(width):
            position = offset + index - start
            if 0 <= position < length and not known[position]:
                known[position] = True
                data[position] = (
                    None if word is None else (word >> (8 * (width - 1 - index))) & 0xFF
                )
    return HashInput(keccak, length, tuple(data))


def _is_pure_builtin(ir: SolidityCall | InternalCall) -> bool:
    """Builtins that do not write memory (only mstore, mstore8 and the copies do)."""
    if isinstance(ir, InternalCall):
        return False
    name = ir.function.name
    return not name.startswith(
        (
            "mcopy",
            "calldatacopy",
            "codecopy",
            "extcodecopy",
            "returndatacopy",
            "call",
            "staticcall",
            "delegatecall",
            "callcode",
            "create",
        )
    )


def _statements_before(ir: Operation) -> list[Operation]:
    """The operations run before ir in its straight-line code, latest first."""
    node = ir.node
    irs = node.irs_ssa
    before = list(reversed(irs[: irs.index(ir)])) if ir in irs else []
    for _ in range(_MAX_STATEMENTS):
        if len(node.fathers) != 1:
            break
        node = node.fathers[0]
        if len(node.sons) != 1:
            break
        before += list(reversed(node.irs_ssa))
    return before


def hashed_site(value: object, function: Function) -> Operation | None:
    """The keccak256 operation a slot operand of function is computed from, through copies,
    conversions, constant offsets and the results of internal calls; None if it is not a
    hashed slot."""
    return _hash_of_value(value, function, set())


_WORD = 2**256 - 1
_FOLDS: dict[BinaryType, Callable[[int, int], int]] = {
    BinaryType.ADDITION: lambda a, b: a + b,
    BinaryType.SUBTRACTION: lambda a, b: a - b,
    BinaryType.MULTIPLICATION: lambda a, b: a * b,
    BinaryType.AND: lambda a, b: a & b,
    BinaryType.OR: lambda a, b: a | b,
    BinaryType.CARET: lambda a, b: a ^ b,
    BinaryType.LEFT_SHIFT: lambda a, b: a << b if b < 256 else 0,
    BinaryType.RIGHT_SHIFT: lambda a, b: a >> b,
}


def constant_slot(value: object, function: Function) -> int | None:
    """The integer a slot operand of function always holds: a constant, a constant state
    variable (`_OWNER_SLOT`), or arithmetic on them (`not(_ROLE_SLOT_SEED)`)."""
    return _constant(value, function, 0)


def _word(constant: Constant) -> int | None:
    """The 256-bit word of a number or bytes32 constant (a folded `keccak256("...")`)."""
    number = constant.value
    if isinstance(number, int) and not isinstance(number, bool):
        return number & _WORD
    word = constant.bytes_value()
    return int.from_bytes(word) if word is not None and len(word) == 32 else None


def _constant(value: object, function: Function, depth: int) -> int | None:
    if depth > 16:
        return None
    if isinstance(value, Constant):
        return _word(value)
    if isinstance(value, (StateVariable, TopLevelVariable)):
        folded = folded_variable(value)
        return None if folded is None else folded & _WORD
    definitions = _definitions(function).get(value, [])
    if len(definitions) != 1:
        return None
    ir = definitions[0]
    if isinstance(ir, Assignment):
        return _constant(ir.rvalue, function, depth + 1)
    if isinstance(ir, TypeConversion):
        return _constant(ir.variable, function, depth + 1)
    if isinstance(ir, Unary) and ir.type is UnaryType.TILD:
        operand = _constant(ir.rvalue, function, depth + 1)
        return None if operand is None else operand ^ _WORD
    if isinstance(ir, Binary) and ir.type in _FOLDS:
        left = _constant(ir.variable_left, function, depth + 1)
        right = _constant(ir.variable_right, function, depth + 1)
        if left is None or right is None:
            return None
        return _FOLDS[ir.type](left, right) & _WORD
    return None


def has_hashed_storage(type_: object) -> bool:
    """Whether a variable of type_ keeps elements at keccak256-computed slots: a mapping, a
    dynamic array, bytes or string, or a struct or fixed array containing one."""
    if isinstance(type_, MappingType):
        return True
    if isinstance(type_, ArrayType):
        return type_.is_dynamic or has_hashed_storage(type_.type)
    if isinstance(type_, ElementaryType):
        return type_.name in ("bytes", "string")
    if isinstance(type_, StructureType):
        return any(has_hashed_storage(elem.type) for elem in type_.type.elems_ordered)
    return False
