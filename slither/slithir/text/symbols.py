"""Symbol tables and type resolution used to build Slither objects from SlithIR text."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeVar

from slither.core.declarations import Contract, Enum, Event, Function, Structure
from slither.core.declarations.custom_error import CustomError
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    MappingType,
    TypeAlias,
    TypeInformation,
    UserDefinedType,
)
from slither.core.solidity_types.elementary_type import ElementaryTypeName
from slither.core.solidity_types.type import Type
from slither.core.variables.function_type_variable import FunctionTypeVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.text.printer import format_type
from slither.slithir.text.syntax import (
    ArrayTypeSyntax,
    FunctionAsType,
    FunctionRef,
    FunctionTypeSyntax,
    MappingTypeSyntax,
    NamedType,
    NoneType,
    RawType,
    SignatureRef,
    TupleTypeSyntax,
    TypeInformationSyntax,
    TypeSyntax,
)

# What a variable's type can be in Slither: a Type, a tuple of types, a function (for
# references to a function selector), the compiler's raw type string, or unknown
VariableType = Type | list["VariableType"] | Function | str | None


T = TypeVar("T")


class IRTextBuildError(SlithIRError):
    def __init__(self, message: str, line: int | None = None) -> None:
        location = f"line {line}: " if line is not None else ""
        super().__init__(location + message)
        self.line = line


@dataclass
class SymbolTable:
    """Every named declaration of a SlithIR file, by the name the text uses for it."""

    contracts: dict[str, Contract] = field(default_factory=dict)
    structures: dict[str, Structure] = field(default_factory=dict)
    enums: dict[str, Enum] = field(default_factory=dict)
    aliases: dict[str, TypeAlias] = field(default_factory=dict)
    events: dict[str, list[Event]] = field(default_factory=dict)
    errors: dict[str, list[CustomError]] = field(default_factory=dict)
    state_variables: dict[str, StateVariable] = field(default_factory=dict)
    top_level_variables: dict[str, TopLevelVariable] = field(default_factory=dict)
    top_level_functions: list[Function] = field(default_factory=list)

    def declare(self, table: dict[str, T], name: str, value: T, line: int) -> None:
        if name in table:
            raise IRTextBuildError(f"{name} is declared twice", line)
        table[name] = value

    def contract(self, name: str, line: int) -> Contract:
        if name not in self.contracts:
            raise IRTextBuildError(f"unknown contract {name}", line)
        return self.contracts[name]

    ###############################################################################
    # region Types
    ###############################################################################

    def _named_type(self, syntax: NamedType) -> Type:
        name = syntax.name
        if name in ElementaryTypeName:
            return ElementaryType(name)
        if name in self.contracts:
            return UserDefinedType(self.contracts[name])
        if name in self.structures:
            return UserDefinedType(self.structures[name])
        if name in self.enums:
            return UserDefinedType(self.enums[name])
        if name in self.aliases:
            return self.aliases[name]
        raise IRTextBuildError(f"unknown type {name}", syntax.line)

    def solidity_type(self, syntax: TypeSyntax) -> Type:
        resolved = self.variable_type(syntax)
        if not isinstance(resolved, Type):
            raise IRTextBuildError(f"expected a Solidity type, found {format_type(resolved)}")
        return resolved

    def _function_type(self, syntax: FunctionTypeSyntax) -> FunctionType:
        def variable(t: TypeSyntax) -> FunctionTypeVariable:
            var = FunctionTypeVariable()
            var.name = ""
            var.set_type(self.solidity_type(t))
            return var

        return FunctionType(
            [variable(t) for t in syntax.params],
            [variable(t) for t in syntax.returns],
            syntax.visibility,
            syntax.state_mutability,
        )

    def _type_information(self, syntax: TypeInformationSyntax) -> TypeInformation:
        inner = self.solidity_type(syntax.inner)
        if isinstance(inner, ElementaryType):
            return TypeInformation(inner)
        if isinstance(inner, UserDefinedType) and isinstance(inner.type, (Contract, Enum)):
            return TypeInformation(inner.type)
        raise IRTextBuildError(f"type() of {format_type(inner)} is not supported")

    def _array_type(self, syntax: ArrayTypeSyntax) -> ArrayType:
        if syntax.max_length is not None:
            return BoundedArrayType(self.solidity_type(syntax.base), syntax.max_length)
        return ArrayType(self.solidity_type(syntax.base), syntax.length)

    def _type(
        self,
        syntax: NamedType
        | ArrayTypeSyntax
        | MappingTypeSyntax
        | FunctionTypeSyntax
        | TypeInformationSyntax,
    ) -> Type:
        if isinstance(syntax, NamedType):
            return self._named_type(syntax)
        if isinstance(syntax, ArrayTypeSyntax):
            return self._array_type(syntax)
        if isinstance(syntax, MappingTypeSyntax):
            return MappingType(self.solidity_type(syntax.key), self.solidity_type(syntax.value))
        if isinstance(syntax, FunctionTypeSyntax):
            return self._function_type(syntax)
        return self._type_information(syntax)

    def variable_type(self, syntax: TypeSyntax) -> VariableType:
        if isinstance(syntax, NoneType):
            return None
        if isinstance(syntax, RawType):
            return syntax.text
        if isinstance(syntax, TupleTypeSyntax):
            return [self.variable_type(t) for t in syntax.items]
        if isinstance(syntax, FunctionAsType):
            return self.function(syntax.ref)
        return self._type(syntax)

    def _signature(self, params: tuple[TypeSyntax, ...]) -> str:
        return "(" + ",".join(format_type(self.variable_type(p)) for p in params) + ")"

    # endregion
    ###############################################################################
    # region References
    ###############################################################################

    def _function_candidates(self, ref: FunctionRef) -> list[Function]:
        if ref.owner is None:
            return list(self.top_level_functions)
        contract = self.contract(ref.owner, ref.line)
        declarer = self.contract(ref.declarer or ref.owner, ref.line)
        candidates: list[Function] = []
        for function in contract.functions + list(contract.modifiers):
            if function.contract_declarer is declarer:
                candidates.append(function)
        return candidates

    def function(self, ref: FunctionRef) -> Function:
        if ref.owner is not None and ref.declarer is None and ref.owner not in self.contracts:
            # A Yul function nested in a top level function: its path starts with that function
            ref = FunctionRef(None, None, (ref.owner, *ref.path), ref.params, ref.line)
        signature = self._signature(ref.params)
        path = list(ref.path)
        for function in self._function_candidates(ref):
            if [*function.internal_scope, function.name] != path:
                continue
            if _parameter_signature(function) == signature:
                return function
        owner = "" if ref.owner is None else f"{ref.owner}."
        raise IRTextBuildError(f"unknown function {owner}{'.'.join(path)}{signature}", ref.line)

    def signature_target(self, kind: str, ref: SignatureRef) -> Event | CustomError:
        table: dict[str, list[Event]] | dict[str, list[CustomError]]
        table = self.events if kind == "event" else self.errors
        key = ref.name if ref.owner is None else f"{ref.owner}.{ref.name}"
        signature = self._signature(ref.params)
        for candidate in table.get(key, []):
            params = candidate.elems if isinstance(candidate, Event) else candidate.parameters
            if _parameter_signature_of(params) == signature:
                return candidate
        raise IRTextBuildError(f"unknown {kind} {key}{signature}", ref.line)

    # endregion


def _parameter_signature_of(params: Sequence[Variable]) -> str:
    return "(" + ",".join(format_type(v.type) for v in params) + ")"


def _parameter_signature(function: Function) -> str:
    return _parameter_signature_of(function.parameters)
