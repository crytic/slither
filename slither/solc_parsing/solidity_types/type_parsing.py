import logging
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Union

from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.enum import Enum
from slither.core.declarations.structure import Structure
from slither.core.declarations.custom_error_top_level import CustomErrorTopLevel
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types import TypeAlias, TypeAliasTopLevel, TypeAliasContract
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import (
    ElementaryType,
    ElementaryTypeName,
)
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.variables.function_type_variable import FunctionTypeVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.exceptions import ParsingError

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.declarations import Function
    from slither.core.scope.scope import FileScope
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.declarations.custom_error import CustomErrorSolc
    from slither.solc_parsing.declarations.event_top_level import EventTopLevelSolc
    from slither.solc_parsing.declarations.function import FunctionSolc
    from slither.solc_parsing.declarations.structure_top_level import StructureTopLevelSolc
    from slither.solc_parsing.declarations.using_for_top_level import UsingForTopLevelSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc
    from slither.solc_parsing.variables.top_level_variable import TopLevelVariableSolc

logger = logging.getLogger("TypeParsing")


class UnknownType:
    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def name(self) -> str:
        return self._name


_ARRAY_SUFFIX = re.compile(r"\[(\d*)\]$")


def split_array_suffixes(name: str) -> tuple[str, list[int | None]]:
    """The base of a type string and its array lengths, innermost first: "uint8[2][]" is
    ("uint8", [2, None])"""
    lengths: list[int | None] = []
    match = _ARRAY_SUFFIX.search(name)
    while match is not None:
        lengths.insert(0, int(match[1]) if match[1] else None)
        name = name[: match.start()]
        match = _ARRAY_SUFFIX.search(name)
    return name, lengths


def array_of(base: Type, lengths: list[int | None]) -> Type:
    """base wrapped in arrays of lengths, innermost first (None for a dynamic array)"""
    for length in lengths:
        base = ArrayType(base, length)
    return base


def _find_from_type_name(
    name: str,
    functions_direct_access: Collection["Function"],
    contracts_direct_access: Collection["Contract"],
    structures_direct_access: Collection["Structure"],
    all_structures: Collection["Structure"],
    enums_direct_access: Collection["Enum"],
    all_enums: Collection["Enum"],
) -> Type:
    name_elementary, lengths = split_array_suffixes(name.split(" ")[0])
    if name_elementary in ElementaryTypeName:
        return array_of(ElementaryType(name_elementary), lengths)
    # We first look for contract
    # To avoid collision
    # Ex: a structure with the name of a contract
    name_contract = name
    if name_contract.startswith("contract "):
        name_contract = name_contract[len("contract ") :]
    if name_contract.startswith("library "):
        name_contract = name_contract[len("library ") :]
    var_type = next((c for c in contracts_direct_access if c.name == name_contract), None)

    if not var_type:
        var_type = next((st for st in structures_direct_access if st.name == name), None)
    if not var_type:
        var_type = next((e for e in enums_direct_access if e.name == name), None)
    if not var_type:
        # any contract can refer to another contract's enum
        enum_name = name
        if enum_name.startswith("enum "):
            enum_name = enum_name[len("enum ") :]
        elif enum_name.startswith("type(enum"):
            enum_name = enum_name[len("type(enum ") : -1]
        # all_enums = [c.enums for c in contracts]
        # all_enums = [item for sublist in all_enums for item in sublist]
        # all_enums += contract.slither.enums_top_level
        var_type = next((e for e in all_enums if e.canonical_name == enum_name), None)
        if not var_type:
            var_type = next((e for e in all_enums if e.name == enum_name), None)
    if not var_type:
        # any contract can refer to another contract's structure
        name_struct = name
        if name_struct.startswith("struct "):
            name_struct = name_struct[len("struct ") :]
            name_struct = name_struct.split(" ")[0]  # remove stuff like storage pointer at the end
        # all_structures = [c.structures for c in contracts]
        # all_structures = [item for sublist in all_structures for item in sublist]
        # all_structures += contract.slither.structures_top_level
        var_type = next((st for st in all_structures if st.canonical_name == name_struct), None)
        if not var_type:
            var_type = next((st for st in all_structures if st.name == name_struct), None)
        # case where struct xxx.xx[] where not well formed in the AST
        if not var_type:
            name_struct, lengths = split_array_suffixes(name_struct)
            var_type = next((st for st in all_structures if st.canonical_name == name_struct), None)
            if var_type:
                return array_of(UserDefinedType(var_type), lengths)

    if not var_type:
        var_type = next((f for f in functions_direct_access if f.name == name), None)
    if not var_type:
        if name.startswith("function "):
            return _function_type_from_name(
                name,
                lambda type_name: _find_from_type_name(
                    type_name,
                    functions_direct_access,
                    contracts_direct_access,
                    structures_direct_access,
                    all_structures,
                    enums_direct_access,
                    all_enums,
                ),
            )
    if not var_type:
        if name.startswith("mapping("):
            # nested mapping declared with var
            if name.count("mapping(") == 1:
                found = re.findall(r"mapping\(([a-zA-Z0-9\.]*) => ([ a-zA-Z0-9\.\[\]]*)\)", name)
            else:
                found = re.findall(
                    r"mapping\(([a-zA-Z0-9\.]*) => (mapping\([=> a-zA-Z0-9\.\[\]]*\))\)",
                    name,
                )
            assert len(found) == 1
            from_ = found[0][0]
            to_ = found[0][1]

            from_type = _find_from_type_name(
                from_,
                functions_direct_access,
                contracts_direct_access,
                structures_direct_access,
                all_structures,
                enums_direct_access,
                all_enums,
            )
            to_type = _find_from_type_name(
                to_,
                functions_direct_access,
                contracts_direct_access,
                structures_direct_access,
                all_structures,
                enums_direct_access,
                all_enums,
            )

            return MappingType(from_type, to_type)

    if not var_type:
        raise ParsingError("Type not found " + str(name))
    # A function found by name is not a type (UserDefinedType asserts the same)
    assert isinstance(var_type, (Contract, Enum, Structure))
    return UserDefinedType(var_type)


def _function_type_from_name(name: str, find: Callable[[str], Type]) -> FunctionType:
    """The function type of a type string such as "function (uint256) external returns (bool)" """
    found = re.findall(
        r"function \(([ ()\[\]a-zA-Z0-9\.,]*?)\)((?: (?:payable|external|internal|pure|view))*)(?: returns \(([a-zA-Z0-9() \.,]*)\))?",
        name,
    )
    assert len(found) == 1
    visibility = "external" if "external" in found[0][1].split() else "internal"

    def variables(type_names: str) -> list[FunctionTypeVariable]:
        result = []
        for type_name in type_names.split(","):
            if type_name != "":
                var = FunctionTypeVariable()
                var.set_type(find(type_name))
                result.append(var)
        return result

    return FunctionType(variables(found[0][0]), variables(found[0][2]), visibility)


def _add_type_references(type_found: Type, src: str, sl: "SlitherCompilationUnit") -> None:
    if isinstance(type_found, UserDefinedType):
        type_found.type.add_reference_from_raw_source(src, sl)
    elif isinstance(type_found, (TypeAliasTopLevel, TypeAliasContract)):
        type_found.type.add_reference_from_raw_source(src, sl)
        type_found.add_reference_from_raw_source(src, sl)


@dataclass
class _TypeScope:
    """The declarations a type name can refer to from a given caller context."""

    compilation_unit: "SlitherCompilationUnit"
    # Context used to parse the nested type names (array base, mapping key and value)
    next_context: Union[CallerContextExpression, "SlitherCompilationUnitSolc"]
    type_aliases: Mapping[str, TypeAlias]
    functions: Collection["Function"]
    contracts: Collection["Contract"]
    structures_direct_access: Collection["Structure"]
    all_structures: Collection["Structure"]
    enums_direct_access: Collection["Enum"]
    all_enums: Collection["Enum"]

    def find(self, name: str) -> Type:
        return _find_from_type_name(
            name,
            self.functions,
            self.contracts,
            self.structures_direct_access,
            self.all_structures,
            self.enums_direct_access,
            self.all_enums,
        )

    def resolve(self, name: str, reference_src: str | None, alias_reference: bool) -> Type:
        """
        Find the type a type string, as solc prints it, denotes.
        reference_src is the location of a reference to the type, if any.
        """
        if name in self.type_aliases:
            type_alias = self.type_aliases[name]
            if reference_src is not None and alias_reference:
                _add_type_references(type_alias, reference_src, self.compilation_unit)
            return type_alias
        type_found = self.find(name)
        if reference_src is not None:
            _add_type_references(type_found, reference_src, self.compilation_unit)
        return type_found


def _compilation_unit_scope(
    caller_context: Union["SlitherCompilationUnitSolc", "FunctionSolc"],
) -> _TypeScope:
    """Scope of the compilation unit, or of a top level function"""
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc

    if isinstance(caller_context, SlitherCompilationUnitSolc):
        sl = caller_context.compilation_unit
        next_context: CallerContextExpression | SlitherCompilationUnitSolc = caller_context
        type_aliases: Mapping[str, TypeAlias] = sl.type_aliases
    else:
        sl = caller_context.underlying_function.compilation_unit
        # The function's own context: a nested array length can refer to its file's constants
        next_context = caller_context
        type_aliases = caller_context.underlying_function.file_scope.type_aliases
    structures_direct_access: list[Structure] = list(sl.structures_top_level)
    all_structures: list[Structure] = [st for c in sl.contracts for st in c.structures]
    all_structures += structures_direct_access
    enums_direct_access: list[Enum] = list(sl.enums_top_level)
    all_enums: list[Enum] = [e for c in sl.contracts for e in c.enums]
    all_enums += enums_direct_access
    return _TypeScope(
        compilation_unit=sl,
        next_context=next_context,
        type_aliases=type_aliases,
        functions=[],
        contracts=sl.contracts,
        structures_direct_access=structures_direct_access,
        all_structures=all_structures,
        enums_direct_access=enums_direct_access,
        all_enums=all_enums,
    )


_TopLevelParser = Union[
    "StructureTopLevelSolc",
    "CustomErrorSolc",
    "TopLevelVariableSolc",
    "UsingForTopLevelSolc",
    "EventTopLevelSolc",
]


def _top_level_file_scope(caller_context: _TopLevelParser) -> "FileScope":
    """The file a top level declaration, or a custom error, is declared in"""
    from slither.solc_parsing.declarations.custom_error import CustomErrorSolc
    from slither.solc_parsing.declarations.event_top_level import EventTopLevelSolc
    from slither.solc_parsing.declarations.structure_top_level import StructureTopLevelSolc
    from slither.solc_parsing.declarations.using_for_top_level import UsingForTopLevelSolc
    from slither.solc_parsing.variables.top_level_variable import TopLevelVariableSolc

    if isinstance(caller_context, StructureTopLevelSolc):
        scope = caller_context.underlying_structure.file_scope
    elif isinstance(caller_context, TopLevelVariableSolc):
        scope = caller_context.underlying_variable.file_scope
    elif isinstance(caller_context, UsingForTopLevelSolc):
        scope = caller_context.underlying_using_for.file_scope
    elif isinstance(caller_context, EventTopLevelSolc):
        scope = caller_context.underlying_event.file_scope
    else:
        assert isinstance(caller_context, CustomErrorSolc)
        custom_error = caller_context.underlying_custom_error
        if isinstance(custom_error, CustomErrorTopLevel):
            scope = custom_error.file_scope
        else:
            assert isinstance(custom_error, CustomErrorContract)
            scope = custom_error.contract.file_scope
    return scope


def _top_level_scope(caller_context: _TopLevelParser) -> _TypeScope:
    """Scope of a top level declaration, or of a custom error"""
    scope = _top_level_file_scope(caller_context)
    structures_direct_access: list[Structure] = list(scope.structures.values())
    all_structures: list[Structure] = [st for c in scope.contracts.values() for st in c.structures]
    all_structures += structures_direct_access
    all_enums: list[Enum] = [e for c in scope.contracts.values() for e in c.enums]
    all_enums += scope.enums.values()
    return _TypeScope(
        compilation_unit=caller_context.compilation_unit,
        next_context=caller_context,
        type_aliases=scope.type_aliases,
        functions=list(scope.functions),
        contracts=scope.contracts.values(),
        structures_direct_access=structures_direct_access,
        all_structures=all_structures,
        enums_direct_access=[],
        all_enums=all_enums,
    )


def _contract_scope(caller_context: Union["ContractSolc", "FunctionSolc"]) -> _TypeScope:
    """Scope of a contract, or of one of its functions"""
    from slither.solc_parsing.declarations.function import FunctionSolc

    if isinstance(caller_context, FunctionSolc):
        underlying_func = caller_context.underlying_function
        # If contract_parser is set to None, then underlying_function is a FunctionContract
        assert isinstance(underlying_func, FunctionContract)
        contract = underlying_func.contract
        next_context = caller_context.contract_parser
        assert next_context is not None
        scope = underlying_func.file_scope
    else:
        contract = caller_context.underlying_contract
        next_context = caller_context
        scope = contract.file_scope

    structures_direct_access: list[Structure] = list(contract.structures)
    structures_direct_access += scope.structures.values()
    all_structures: list[Structure] = [st for c in scope.contracts.values() for st in c.structures]
    all_structures += scope.structures.values()
    enums_direct_access: list[Enum] = list(contract.enums)
    enums_direct_access += scope.enums.values()
    all_enums: list[Enum] = [e for c in scope.contracts.values() for e in c.enums]
    all_enums += scope.enums.values()
    return _TypeScope(
        compilation_unit=caller_context.compilation_unit,
        next_context=next_context,
        type_aliases=scope.type_aliases,
        functions=contract.functions + contract.modifiers,
        contracts=scope.contracts.values(),
        structures_direct_access=structures_direct_access,
        all_structures=all_structures,
        enums_direct_access=enums_direct_access,
        all_enums=all_enums,
    )


def _type_scope(
    caller_context: Union[CallerContextExpression, "SlitherCompilationUnitSolc"],
) -> _TypeScope:
    # local import to avoid circular dependency
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.declarations.custom_error import CustomErrorSolc
    from slither.solc_parsing.declarations.event_top_level import EventTopLevelSolc
    from slither.solc_parsing.declarations.function import FunctionSolc
    from slither.solc_parsing.declarations.structure_top_level import StructureTopLevelSolc
    from slither.solc_parsing.declarations.using_for_top_level import UsingForTopLevelSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc
    from slither.solc_parsing.variables.top_level_variable import TopLevelVariableSolc

    # Note: for convenience top level functions use the same parser as function in contract
    # but contract_parser is set to None
    if isinstance(caller_context, SlitherCompilationUnitSolc) or (
        isinstance(caller_context, FunctionSolc) and caller_context.contract_parser is None
    ):
        return _compilation_unit_scope(caller_context)
    top_level_parsers = (
        StructureTopLevelSolc,
        CustomErrorSolc,
        TopLevelVariableSolc,
        UsingForTopLevelSolc,
        EventTopLevelSolc,
    )
    if isinstance(caller_context, top_level_parsers):
        return _top_level_scope(caller_context)
    if isinstance(caller_context, (ContractSolc, FunctionSolc)):
        return _contract_scope(caller_context)
    raise ParsingError(f"Incorrect caller context: {type(caller_context)}")


def _parse_function_type_name(
    t: n.FunctionTypeName,
    caller_context: Union[CallerContextExpression, "SlitherCompilationUnitSolc"],
) -> FunctionType:
    from slither.solc_parsing.variables.function_type_variable import FunctionTypeVariableSolc

    def parse_variables(parameters: n.ParameterList) -> list[FunctionTypeVariable]:
        variables: list[FunctionTypeVariable] = []
        for parameter in parameters.parameters:
            var = FunctionTypeVariable()
            var.set_offset(parameter.src, caller_context.compilation_unit)
            FunctionTypeVariableSolc(var, parameter).analyze(caller_context)
            variables.append(var)
        return variables

    return FunctionType(
        parse_variables(t.parameter_types),
        parse_variables(t.return_parameter_types),
        "external" if t.visibility == "external" else "internal",
    )


def type_of_declaration(
    reference: int | None,
    caller_context: Union[CallerContextExpression, "SlitherCompilationUnitSolc"],
) -> Type | None:
    """The type a contract, structure, enum or user defined value type declaration defines"""
    declaration = caller_context.slither_parser.declarations.get(reference)
    if isinstance(declaration, (Contract, Structure, Enum)):
        return UserDefinedType(declaration)
    if isinstance(declaration, TypeAlias):
        return declaration
    return None


def parse_type(
    t: n.TypeName | n.IdentifierPath | UnknownType,
    caller_context: Union[CallerContextExpression, "SlitherCompilationUnitSolc"],
) -> Type:
    """
    caller_context can be a SlitherCompilationUnitSolc because we recursively call the function
    and go up in the context's scope. If we are really lost we just go over the SlitherCompilationUnitSolc
    """
    # local import to avoid circular dependency
    from slither.solc_parsing.expressions.expression_parsing import parse_expression

    if isinstance(t, n.ElementaryTypeName):
        return ElementaryType(t.name)

    if isinstance(t, n.FunctionTypeName):
        return _parse_function_type_name(t, caller_context)

    scope = _type_scope(caller_context)

    if isinstance(t, UnknownType):
        return scope.resolve(t.name, None, alias_reference=False)

    if isinstance(t, (n.UserDefinedTypeName, n.IdentifierPath)):
        type_found = type_of_declaration(t.referenced_declaration, caller_context)
        if type_found is None:
            raise ParsingError(
                f"{t.name} at {t.src} does not name a type (declaration {t.referenced_declaration})"
            )
        _add_type_references(type_found, t.src, scope.compilation_unit)
        return type_found

    if isinstance(t, n.ArrayTypeName):
        length = None
        if t.length is not None:
            assert isinstance(caller_context, CallerContextExpression)
            length = parse_expression(t.length, caller_context)
        return ArrayType(parse_type(t.base_type, scope.next_context), length)

    if isinstance(t, n.Mapping):
        return MappingType(
            parse_type(t.key_type, scope.next_context),
            parse_type(t.value_type, scope.next_context),
        )

    raise ParsingError(f"Type name not found {type(t).__name__} at {t.src}")
