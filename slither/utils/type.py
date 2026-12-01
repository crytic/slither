import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from slither.core.solidity_types import (
    ArrayType,
    MappingType,
    ElementaryType,
    ContractType,
    EnumType,
    StructureType,
    UserDefinedType,
    TypeAlias,
)
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.declarations import Enum
    from slither.core.variables.local_variable import LocalVariable

# A type as it appears in a signature: structures are unrolled into (nested) lists of types
type SignatureType = "Type | list[SignatureType]"


def variable_solidity_type(variable: Variable) -> Type:
    """
    Return the type of a variable that always has a single Solidity type
    (state variables, parameters, return values, structure fields, ...)
    """
    variable_type = variable.type
    if variable_type is None:
        raise SlitherException(f"Variable {variable} has no Solidity type: {variable_type!r}")
    return variable_type


def _flatten_signature_type(t: SignatureType) -> list[Type]:
    if isinstance(t, Type):
        return [t]
    return [flat for x in t for flat in _flatten_signature_type(x)]


def _enum_signature_type(enum: "Enum") -> ElementaryType:
    """The smallest uint holding the values of the enum"""
    number_values = len(enum.values)
    # IF below 65536, avoid calling log2
    if number_values <= 256:
        return ElementaryType("uint8")
    if number_values <= 65536:
        return ElementaryType("uint16")
    return ElementaryType(f"uint{int(math.log2(number_values))}")


def _signature_string(t: Type, ancestors: frozenset[Type]) -> str:
    """The signature of t, nested in the structures ancestors"""
    match t:
        case ArrayType():
            element = _signature_string(t.type, ancestors)
            if t.length is None:
                return element + "[]"
            return element + f"[{t.length_value}]"
        case StructureType() if t in ancestors:
            # A recursive structure, which cannot be a parameter of a public function
            return str(t)
        case StructureType():
            nested = ancestors | {t}
            fields = [
                _signature_string(variable_solidity_type(x), nested) for x in t.type.elems_ordered
            ]
            return "(" + ",".join(fields) + ")"
        case _:
            converted = convert_type_for_solidity_signature(t)
            assert isinstance(converted, Type)
            return str(converted)


def convert_type_for_solidity_signature_to_string(t: Type) -> str:
    return _signature_string(t, frozenset())


def convert_type_for_solidity_signature(
    t: Type, ancestors: frozenset[Type] = frozenset()
) -> SignatureType:
    """
    The type of t in a signature: a contract is an address, an enum the smallest uint holding its
    values, a user defined value type its underlying type, and a structure the list of its fields.

    ancestors are the structures t is nested in. Solidity allows a recursive structure if it is not
    used in a public or external function:

        struct St { St[] a; uint b; }
        function f(St memory s) internal {}

    A structure is not unrolled inside itself, which would never terminate. Sibling fields of the
    same type are each unrolled.
    """
    match t:
        case TypeAlias():
            return t.type
        case ContractType():
            return ElementaryType("address")
        case EnumType():
            return _enum_signature_type(t.type)
        case StructureType() if t not in ancestors:
            nested = ancestors | {t}
            return [
                convert_type_for_solidity_signature(variable_solidity_type(x), nested)
                for x in t.type.elems_ordered
            ]
        case _:
            return t


def _export_nested_types_from_variable(current_type: Type, ret: list[Type]) -> None:
    """
    Export the list of nested types (mapping/array)
    :param variable:
    :return: list(Type)
    """
    match current_type:
        case MappingType():
            underlying_type = convert_type_for_solidity_signature(current_type.type_from)
            ret.extend(_flatten_signature_type(underlying_type))
            _export_nested_types_from_variable(current_type.type_to, ret)
        case ArrayType():
            ret.append(ElementaryType("uint256"))
            _export_nested_types_from_variable(current_type.type, ret)


def export_nested_types_from_variable(variable: Variable) -> list[Type]:
    """
    Export the list of nested types (mapping/array)
    :param variable:
    :return: list(Type)
    """
    l: list[Type] = []
    variable_type = variable.type
    if variable_type is not None:
        _export_nested_types_from_variable(variable_type, l)
    return l


def _export_return_type_from_variable(underlying_type: Type, all_types: bool) -> list[Type]:
    match underlying_type:
        case MappingType():
            return export_return_type_from_variable(underlying_type.type_to) if all_types else []
        case ArrayType():
            return export_return_type_from_variable(underlying_type.type) if all_types else []
        case StructureType():
            ret: list[Type] = []
            for r in underlying_type.type.elems_ordered:
                ret += export_return_type_from_variable(r, all_types=False)
            return ret
        case _:
            return [underlying_type]


def export_return_type_from_variable(
    variable_or_type: Type | Variable, all_types: bool = True
) -> list[Type]:
    """
    Return the type returned by a variable.
    If all_types set to false, filter array/mapping. This is useful as the mapping/array in a structure are not
    returned by solidity
    :param variable_or_type
    :param all_types
    :return: Type
    """

    if isinstance(variable_or_type, Type):
        return _export_return_type_from_variable(variable_or_type, all_types)
    return _export_return_type_from_variable(variable_solidity_type(variable_or_type), all_types)


def is_underlying_type_address(t: "Type") -> bool:
    """
    Return true if the underlying type is an address
    i.e. if the type is an address or a contract
    """

    if t == ElementaryType("address"):
        return True
    if isinstance(t, ContractType):
        return True
    return False


def _library_type_name(t: Type) -> str:
    """solc's name of a type in the signature of a library function: structures, enums and user
    defined value types by their canonical names (L.S), contracts by theirs."""
    match t:
        case StructureType() | EnumType():
            return t.type.canonical_name
        case ContractType():
            return t.type.name
        case TypeAlias():
            return str(t)
        case ArrayType():
            length = "" if t.length_value is None else str(t.length_value)
            return f"{_library_type_name(t.type)}[{length}]"
        case MappingType():
            return f"mapping({_library_type_name(t.type_from)} => {_library_type_name(t.type_to)})"
    return str(t)


def library_signature(name: str, parameters: Sequence["LocalVariable"]) -> str:
    """The signature of an external or public library function, which names storage pointers
    `T storage` and does not unroll structures (`f(L.S storage,uint256)`)."""
    types = [
        _library_type_name(variable_solidity_type(p)) + (" storage" if p.is_storage else "")
        for p in parameters
    ]
    return f"{name}({','.join(types)})"
