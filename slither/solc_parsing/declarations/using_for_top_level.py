"""
Using For Top Level module
"""

import logging
from typing import TYPE_CHECKING

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import (
    StructureTopLevel,
    EnumTopLevel,
)
from slither.core.declarations.using_for_top_level import UsingForTopLevel
from slither.core.scope.scope import FileScope
from slither.core.solidity_types import Type, TypeAliasTopLevel
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.solidity_types.type_parsing import parse_type

if TYPE_CHECKING:
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc

LOGGER = logging.getLogger("UsingForTopLevelSolc")


class UsingForTopLevelSolc(CallerContextExpression):
    """
    UsingFor class
    """

    def __init__(
        self,
        uftl: UsingForTopLevel,
        top_level_data: n.UsingForDirective,
        slither_parser: "SlitherCompilationUnitSolc",
    ) -> None:
        if top_level_data.type_name is None:
            raise ParsingError(f"Top level using for without type at {top_level_data.src}")
        self._type_name = top_level_data.type_name
        self._global = top_level_data.is_global
        self._library_name = top_level_data.library_name
        self._functions = top_level_data.function_list

        self._using_for = uftl
        self._slither_parser = slither_parser

    def analyze(self) -> None:
        type_name = parse_type(self._type_name, self)
        self._using_for.using_for[type_name] = []

        if self._library_name is not None:
            library_name = parse_type(self._library_name, self)
            if not isinstance(library_name, UserDefinedType):
                # "using L for T": L is always a library (a UserDefinedType)
                LOGGER.error(f"Top level using for: {library_name} is not a library")
                return
            self._using_for.using_for[type_name].append(library_name)
            self._propagate_global(type_name)
            return

        for f in self._functions:
            # User defined operator
            if f.operator is not None and f.definition is not None:
                if not isinstance(type_name, TypeAliasTopLevel):
                    # Solidity only allows operators on user defined value types
                    LOGGER.error(f"Top level using for: operator {f.operator} on {type_name}")
                    continue
                # Top level function
                self._analyze_operator(f.operator, f.definition.name, type_name)
            elif f.function is not None:
                self._analyze_function(f.function.name, type_name)

    def _analyze_function(self, name: str, type_name: Type) -> None:
        full_name_split = name.split(".")
        if len(full_name_split) == 1:
            # Top level function
            self._analyze_top_level_function(full_name_split[0], type_name)
        elif len(full_name_split) == 2:
            # It can be a top level function behind an aliased import
            # or a library function
            first_part = full_name_split[0]
            function_name = full_name_split[1]
            self._check_aliased_import(first_part, function_name, type_name)
        else:
            # MyImport.MyLib.a we don't care of the alias
            library_name_str = full_name_split[1]
            function_name = full_name_split[2]
            self._analyze_library_function(library_name_str, function_name, type_name)

    def _check_aliased_import(
        self,
        first_part: str,
        function_name: str,
        type_name: Type,
    ) -> None:
        # We check if the first part appear as alias for an import
        # if it is then function_name must be a top level function
        # otherwise it's a library function
        for i in self._using_for.file_scope.imports:
            if i.alias == first_part:
                self._analyze_top_level_function(function_name, type_name)
                return
        self._analyze_library_function(first_part, function_name, type_name)

    def _analyze_top_level_function(self, function_name: str, type_name: Type) -> None:
        for tl_function in self._using_for.file_scope.functions:
            # The library function is bound to the first parameter's type
            if (
                tl_function.name == function_name
                and tl_function.parameters
                and type_name == tl_function.parameters[0].type
            ):
                self._using_for.using_for[type_name].append(tl_function)
                self._propagate_global(type_name)
                break

    def _analyze_operator(
        self, operator: str, function_name: str, type_name: TypeAliasTopLevel
    ) -> None:
        for tl_function in self._using_for.file_scope.functions:
            # The library function is bound to the first parameter's type
            if (
                tl_function.name == function_name
                and tl_function.parameters
                and type_name == tl_function.parameters[0].type
            ):
                type_name.operators[operator] = tl_function
                break

    def _analyze_library_function(
        self,
        library_name: str,
        function_name: str,
        type_name: Type,
    ) -> None:
        found = False
        for c in self.compilation_unit.contracts:
            if found:
                break
            if c.name == library_name:
                for cf in c.functions:
                    # The library function is bound to the first parameter's type
                    if (
                        cf.name == function_name
                        and cf.parameters
                        and type_name == cf.parameters[0].type
                    ):
                        self._using_for.using_for[type_name].append(cf)
                        self._propagate_global(type_name)
                        found = True
                        break
        if not found:
            LOGGER.warning(
                f"Top level using for: Library {library_name} - function {function_name} not found"
            )

    def _propagate_global(self, type_name: Type) -> None:
        if self._global:
            for scope in self.compilation_unit.scopes.values():
                if isinstance(type_name, TypeAliasTopLevel):
                    for alias in scope.type_aliases.values():
                        if alias == type_name:
                            scope.using_for_directives.add(self._using_for)
                elif isinstance(type_name, UserDefinedType):
                    self._propagate_global_UserDefinedType(scope, type_name)
                else:
                    LOGGER.error(
                        f"Error when propagating global using for {type_name} {type(type_name)}"
                    )

    def _propagate_global_UserDefinedType(
        self, scope: FileScope, type_name: UserDefinedType
    ) -> None:
        underlying = type_name.type
        if isinstance(underlying, StructureTopLevel):
            for struct in scope.structures.values():
                if struct == underlying:
                    scope.using_for_directives.add(self._using_for)
        elif isinstance(underlying, EnumTopLevel):
            for enum in scope.enums.values():
                if enum == underlying:
                    scope.using_for_directives.add(self._using_for)
        else:
            LOGGER.error(
                f"Error when propagating global {underlying} {type(underlying)} not a StructTopLevel or EnumTopLevel"
            )

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._slither_parser.compilation_unit

    @property
    def slither_parser(self) -> "SlitherCompilationUnitSolc":
        return self._slither_parser

    @property
    def underlying_using_for(self) -> UsingForTopLevel:
        return self._using_for
