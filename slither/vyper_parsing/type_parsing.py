"""
Conversion of Vyper types (annotations and compiler-inferred types) to Slither types.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeGuard

from slither.core.declarations.contract import Contract
from slither.core.declarations.enum import Enum
from slither.core.declarations.structure import Structure
from slither.core.declarations.structure_contract import StructureContract
from slither.core.variables.structure_variable import StructureVariable
from slither.core.expressions.expression import Expression
from slither.core.expressions.literal import Literal
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType, ElementaryTypeName
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.solc_parsing.exceptions import ParsingError
from slither.utils.integer_conversion import convert_string_to_int
from slither.visitors.expression.constants_folding import ConstantFolding, NotConstant
from slither.vyper_parsing.ast.types import (
    ASTNode,
    Attribute,
    Call,
    EllipsisNode,
    Int,
    Name,
    Subscript,
    Tuple,
    VyType,
    vy_type_from_json,
)

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper

# Vyper's decimal is a signed fixed point number with 10 decimals that fits in 168 bits
DECIMAL_TYPE = "fixed168x10"

_RENAMED_ELEMENTARY = {"decimal": DECIMAL_TYPE, "String": "string", "Bytes": "bytes"}


def elementary_type(name: str, max_length: int | None = None) -> ElementaryType | None:
    """The type named `name`; `max_length` is the bound N of Bytes[N] and String[N]."""
    name = _RENAMED_ELEMENTARY.get(name, name)
    if name in ElementaryTypeName:
        return ElementaryType(name, max_length)
    return None


def user_type(declaration: Structure | Enum | Contract) -> UserDefinedType:
    return UserDefinedType(declaration)


def _named_type(name: str, module: ContractVyper) -> Type:
    elementary = elementary_type(name)
    if elementary is not None:
        return elementary
    declaration = module.find_type(name)
    if declaration is None:
        raise ParsingError(f"Unknown type {name} in {module.underlying_contract.name}")
    return user_type(declaration)


def _constant_length(expression: Expression, src: str) -> int:
    try:
        folded = ConstantFolding(expression, "uint256").result()
    except NotConstant as e:
        raise ParsingError(f"Array length is not a constant at {src}") from e
    value = folded.converted_value
    if isinstance(value, bytes):
        raise ParsingError(f"Array length is not an integer at {src}")
    return convert_string_to_int(value)


def _length_expression(node: ASTNode, module: ContractVyper) -> Expression:
    from slither.vyper_parsing.expressions.expression_parsing import parse_expression

    if isinstance(node, Int):
        return Literal(str(node.value), ElementaryType("uint256"))
    return parse_expression(node, module.declaration_context())


def constant_int(node: ASTNode, module: ContractVyper) -> int:
    """The value of an integer literal or constant expression, such as a bound."""
    return _constant_length(_length_expression(node, module), node.src)


def _parse_subscript(annotation: Subscript, module: ContractVyper) -> Type:
    base = annotation.value
    if isinstance(base, Name) and base.id in ("String", "Bytes"):
        name = _RENAMED_ELEMENTARY[base.id]
        if isinstance(annotation.slice, EllipsisNode):
            return ElementaryType(name)
        expression = _length_expression(annotation.slice, module)
        return ElementaryType(name, _constant_length(expression, annotation.slice.src))
    if isinstance(base, Name) and base.id in ("HashMap", "DynArray"):
        if not isinstance(annotation.slice, Tuple) or len(annotation.slice.elements) != 2:
            raise ParsingError(f"Malformed {base.id} annotation at {annotation.src}")
        first, second = annotation.slice.elements
        if base.id == "HashMap":
            return MappingType(parse_annotation(first, module), parse_annotation(second, module))
        return _dynamic_array(parse_annotation(first, module), second, module)
    element = parse_annotation(base, module)
    return ArrayType(element, _length_expression(annotation.slice, module))


def _dynamic_array(element_type: Type, bound: ASTNode, module: ContractVyper) -> Type:
    if isinstance(bound, EllipsisNode):
        # Interfaces leave the bound of their arguments and results open (Vyper >= 0.5)
        return ArrayType(element_type, None)
    if isinstance(bound, Int):
        return BoundedArrayType(element_type, bound.value)
    # The bound is lowered once: lowering adds a reference to the constants it reads
    expression = _length_expression(bound, module)
    return BoundedArrayType(element_type, _constant_length(expression, bound.src), expression)


def _imported_module(alias: Name, module: ContractVyper) -> ContractVyper:
    imported = module.find_module(alias.id)
    if imported is None:
        raise ParsingError(f"Unknown module {alias.id} at {alias.src}")
    return imported


def _indexed_type(annotation: Call, module: ContractVyper) -> Type:
    """The type of an event field ``indexed(T)``."""
    if len(annotation.args) != 1:
        raise ParsingError(f"Unsupported type annotation at {annotation.src}")
    return parse_annotation(annotation.args[0], module)


def parse_annotation(annotation: ASTNode, module: ContractVyper) -> Type:
    """Return the Slither type of a type annotation written in module."""
    if isinstance(annotation, Name):
        return _named_type(annotation.id, module)
    if isinstance(annotation, Attribute) and isinstance(annotation.value, Name):
        return _named_type(annotation.attr, _imported_module(annotation.value, module))
    if isinstance(annotation, Subscript):
        return _parse_subscript(annotation, module)
    if isinstance(annotation, Call):
        return _indexed_type(annotation, module)
    if isinstance(annotation, Tuple):
        return _tuple_type([parse_annotation(x, module) for x in annotation.elements], module)
    raise ParsingError(f"Unsupported type annotation at {annotation.src}")


def _tuple_type(elements: list[Type], module: ContractVyper) -> UserDefinedType:
    """
    Vyper variables can hold tuples (``x: (uint256, bool) = f()``). They are modeled as a
    structure whose field ``_i`` is the i-th element: ``x[1]`` is lowered to ``x._1``. The
    module declares one such structure per list of element types.
    """
    contract = module.underlying_contract
    declared = contract.structures_as_dict
    for structure in declared.values():
        if is_tuple_structure(structure) and _element_types(structure) == elements:
            return UserDefinedType(structure)
    structure = StructureContract(contract.compilation_unit)
    structure.set_contract(contract)
    structure.set_offset("-1:-1:-1", contract.compilation_unit)
    for index, element_type in enumerate(elements):
        elem = StructureVariable()
        elem.name = f"_{index}"
        elem.type = element_type
        elem.set_structure(structure)
        elem.set_offset("-1:-1:-1", contract.compilation_unit)
        structure.elems[f"_{index}"] = elem
        structure.add_elem_in_order(f"_{index}")
    name = "FAKE_TUPLE" + "".join(f"_{index}" for index in range(len(elements)))
    # Tuples of as many elements of other types
    others = sum(1 for other in declared if other == name or other.startswith(f"{name}$"))
    structure.name = f"{name}${others}" if others else name
    structure.canonical_name = f"{contract.name}.{structure.name}"
    declared[structure.name] = structure
    return UserDefinedType(structure)


def _element_types(structure: Structure) -> list[object]:
    return [elem.type for elem in structure.elems_ordered]


def tuple_member_types(vy_type: VyType, module: ContractVyper) -> list[Type] | None:
    """The types of the components of a tuple type inferred by the compiler."""
    members = vy_type.data.get("member_types")
    if vy_type.typeclass != "tuple" or not isinstance(members, list):
        return None
    types: list[Type] = []
    for member in members:
        member_type = vy_type_from_json(member)
        nested = tuple_member_types(member_type, module)
        converted = (
            _tuple_type(nested, module) if nested is not None else type_from_vy(member_type, module)
        )
        if converted is None:
            return None
        types.append(converted)
    return types


def tuple_value_type(member_types: list[Type], module: ContractVyper) -> UserDefinedType:
    """The type of a variable holding a tuple (see _tuple_type)."""
    return _tuple_type(member_types, module)


def is_tuple_structure(declaration: object) -> TypeGuard[Structure]:
    return isinstance(declaration, Structure) and declaration.name.startswith("FAKE_TUPLE")


def parse_return_annotation(annotation: ASTNode, module: ContractVyper) -> list[Type]:
    if isinstance(annotation, Tuple):
        return [parse_annotation(x, module) for x in annotation.elements]
    return [parse_annotation(annotation, module)]


def _sub_type(vy_type: VyType, key: str, module: ContractVyper) -> Type:
    sub = vy_type.member(key)
    converted = type_from_vy(sub, module) if sub is not None else None
    if converted is None:
        raise ParsingError(f"Unsupported Vyper type {vy_type.data}")
    return converted


def _container_type(vy_type: VyType, module: ContractVyper) -> Type | None:
    typeclass = vy_type.typeclass
    if typeclass == "hashmap":
        return MappingType(
            _sub_type(vy_type, "key_type", module), _sub_type(vy_type, "value_type", module)
        )
    length = vy_type.length
    if typeclass == "static_array" and length is not None:
        return ArrayType(_sub_type(vy_type, "value_type", module), length)
    if typeclass == "dynamic_array" and length is not None:
        return BoundedArrayType(_sub_type(vy_type, "value_type", module), length)
    return None


def _interface(vy_type: VyType, module: ContractVyper) -> Contract | None:
    decl = vy_type.decl
    contract = module.unit.contract_from_decl(decl) if decl is not None else None
    if contract is not None:
        return contract
    # Interfaces bundled with the compiler are named by their path
    interface = module.unit.module_from_path(vy_type.name)
    return interface.underlying_contract if interface is not None else None


def type_from_vy(vy_type: VyType, module: ContractVyper) -> Type | None:
    """
    Return the Slither type of a type inferred by the Vyper compiler, or None when the
    node is not a value (a module, a builtin function, a tuple, ...).
    """
    typeclass = vy_type.typeclass
    if typeclass == "" and vy_type.name == "self":
        # The type of `self` (the contract itself) in an expression, such as `[self]`
        return ElementaryType("address")
    if typeclass in ("bytes", "string"):
        return elementary_type(vy_type.name, vy_type.length)
    if typeclass in ("integer", "bytes_m", "decimal", ""):
        return elementary_type(vy_type.name)
    if typeclass in ("hashmap", "static_array", "dynamic_array"):
        return _container_type(vy_type, module)
    if typeclass == "interface":
        contract = _interface(vy_type, module)
        return user_type(contract) if contract is not None else None
    if typeclass in ("struct", "flag"):
        declaration = module.find_type(vy_type.name) or module.unit.find_type_anywhere(vy_type.name)
        return user_type(declaration) if declaration is not None else None
    return None
