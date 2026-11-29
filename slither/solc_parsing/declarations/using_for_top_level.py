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
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.solidity_types import Type, TypeAliasTopLevel
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.resolution.binding import bind_function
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
        for f in self._functions:
            if f.operator is not None and f.definition is not None:
                if not isinstance(type_name, TypeAliasTopLevel):
                    # Solidity only allows operators on user defined value types
                    LOGGER.error(f"Top level using for: operator {f.operator} on {type_name}")
                    continue
                operator = bind_function(f.definition, self)
                assert isinstance(operator, FunctionTopLevel)
                type_name.operators[f.operator] = operator
            elif f.function is not None:
                self._using_for.using_for[type_name].append(bind_function(f.function, self))
        if self._global:
            self._attach_global(type_name)

    def _attach_global(self, type_name: Type) -> None:
        """A global directive applies wherever its type is used, see global_using_for"""
        declaration = type_name.type if isinstance(type_name, UserDefinedType) else type_name
        if not isinstance(declaration, (StructureTopLevel, EnumTopLevel, TypeAliasTopLevel)):
            raise ParsingError(
                f"Global using for on {type_name}, which is not a top level user defined type "
                f"({self._using_for.source_mapping})"
            )
        declaration.global_using_for.append(self._using_for)

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._slither_parser.compilation_unit

    @property
    def slither_parser(self) -> "SlitherCompilationUnitSolc":
        return self._slither_parser

    @property
    def underlying_using_for(self) -> UsingForTopLevel:
        return self._using_for
