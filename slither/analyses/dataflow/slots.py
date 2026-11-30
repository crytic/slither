"""Storage slots computed by keccak256.

solc lays out the elements of mappings and dynamic arrays (and long bytes and strings) at
keccak256-computed slots, and ERC-7201 namespaces and hand-written storage (solady's
`keccak256(seed, key)`) do the same. Such a slot, possibly offset by a constant, is never a
declared variable's own slot or a small constant: a collision is cryptographically
negligible. It may hold the elements of any declared mapping or dynamic array.
"""

from typing import cast

from slither.core.declarations.function import Function
from slither.core.declarations.structure import Structure
from slither.core.solidity_types import ArrayType, ElementaryType, MappingType, UserDefinedType
from slither.core.solidity_types.type import Type
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    InternalCall,
    Operation,
    Return,
    SolidityCall,
    TypeConversion,
)
from slither.slithir.variables import Constant

_HASHES = ("keccak256(", "sha3(")
# Offsetting a hashed slot by a constant keeps it a hashed slot (a struct field, an element)
_OFFSETS = (BinaryType.ADDITION, BinaryType.SUBTRACTION, BinaryType.OR, BinaryType.CARET)
_KEY_DEFINITIONS = "SLOTS_SSA_DEFINITIONS"


def _definitions(function: Function) -> dict[object, list[Operation]]:
    if _KEY_DEFINITIONS in function.context:
        return cast("dict[object, list[Operation]]", function.context[_KEY_DEFINITIONS])
    definitions: dict[object, list[Operation]] = {}
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = getattr(ir, "lvalue", None)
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
        return None
    if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
        return _returned_hash(ir.function, seen)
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
        for ir in node.irs_ssa:
            if not isinstance(ir, Return):
                continue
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


def hashed_site(value: object, function: Function) -> Operation | None:
    """The keccak256 operation a slot operand of function is computed from, through copies,
    conversions, constant offsets and the results of internal calls; None if it is not a
    hashed slot."""
    return _hash_of_value(value, function, set())


def has_hashed_storage(type_: object) -> bool:
    """Whether a variable of type_ keeps elements at keccak256-computed slots: a mapping, a
    dynamic array, bytes or string, or a struct or fixed array containing one."""
    if isinstance(type_, MappingType):
        return True
    if isinstance(type_, ArrayType):
        return type_.is_dynamic or has_hashed_storage(type_.type)
    if isinstance(type_, ElementaryType):
        return type_.name in ("bytes", "string")
    if isinstance(type_, UserDefinedType) and isinstance(type_.type, Structure):
        return any(has_hashed_storage(elem.type) for elem in type_.type.elems_ordered)
    return False
