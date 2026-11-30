import math
from typing import TYPE_CHECKING, TypeAlias as _TypeAlias

from slither.core.solidity_types import (
    ArrayType,
    MappingType,
    ElementaryType,
    UserDefinedType,
    TypeAlias,
)
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.declarations import Enum

# A type as it appears in a signature: structures are unrolled into (nested) lists of types
SignatureType: _TypeAlias = "Type | list[SignatureType]"


def variable_solidity_type(variable: Variable) -> Type:
    """
    Return the type of a variable that always has a single Solidity type
    (state variables, parameters, return values, structure fields, ...)
    """
    variable_type = variable.type
    if not isinstance(variable_type, Type):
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
    from slither.core.declarations import Structure

    if isinstance(t, ArrayType):
        element = _signature_string(t.type, ancestors)
        if t.length is None:
            return element + "[]"
        return element + f"[{t.length_value}]"
    if isinstance(t, UserDefinedType) and isinstance(t.type, Structure):
        if t in ancestors:
            # A recursive structure, which cannot be a parameter of a public function
            return str(t)
        nested = ancestors | {t}
        fields = [
            _signature_string(variable_solidity_type(x), nested) for x in t.type.elems_ordered
        ]
        return "(" + ",".join(fields) + ")"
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
    from slither.core.declarations import Contract, Enum

    if isinstance(t, TypeAlias):
        return t.type
    if not isinstance(t, UserDefinedType):
        return t
    underlying_type = t.type
    if isinstance(underlying_type, Contract):
        return ElementaryType("address")
    if isinstance(underlying_type, Enum):
        return _enum_signature_type(underlying_type)
    if t in ancestors:
        return t
    nested = ancestors | {t}
    return [
        convert_type_for_solidity_signature(variable_solidity_type(x), nested)
        for x in underlying_type.elems_ordered
    ]


def _export_nested_types_from_variable(current_type: Type, ret: list[Type]) -> None:
    """
    Export the list of nested types (mapping/array)
    :param variable:
    :return: list(Type)
    """
    if isinstance(current_type, MappingType):
        underlying_type = convert_type_for_solidity_signature(current_type.type_from)
        ret.extend(_flatten_signature_type(underlying_type))
        next_type = current_type.type_to

    elif isinstance(current_type, ArrayType):
        ret.append(ElementaryType("uint256"))
        next_type = current_type.type
    else:
        return
    _export_nested_types_from_variable(next_type, ret)


def export_nested_types_from_variable(variable: Variable) -> list[Type]:
    """
    Export the list of nested types (mapping/array)
    :param variable:
    :return: list(Type)
    """
    l: list[Type] = []
    variable_type = variable.type
    if isinstance(variable_type, Type):
        _export_nested_types_from_variable(variable_type, l)
    return l


def _export_return_type_from_variable(underlying_type: Type, all_types: bool) -> list[Type]:
    from slither.core.declarations import Structure

    if isinstance(underlying_type, MappingType):
        if not all_types:
            return []
        return export_return_type_from_variable(underlying_type.type_to)

    if isinstance(underlying_type, ArrayType):
        if not all_types:
            return []
        return export_return_type_from_variable(underlying_type.type)

    if isinstance(underlying_type, UserDefinedType) and isinstance(underlying_type.type, Structure):
        ret: list[Type] = []
        for r in underlying_type.type.elems_ordered:
            ret += export_return_type_from_variable(r, all_types=False)

        return ret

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

    from slither.core.declarations.contract import Contract

    if t == ElementaryType("address"):
        return True
    if isinstance(t, UserDefinedType) and isinstance(t.type, Contract):
        return True
    return False
