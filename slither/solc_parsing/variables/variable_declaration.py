import logging
import re

from slither.core.declarations.natspec import parse_natspec
from slither.core.declarations.visibility import Visibility
from slither.core.variables.variable import Variable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.expressions.expression_parsing import parse_expression
from slither.solc_parsing.solidity_types.type_parsing import UnknownType, parse_type

logger = logging.getLogger("VariableDeclarationSolcParsing")


class VariableDeclarationSolc:
    def __init__(
        self,
        variable: Variable,
        declaration: n.VariableDeclaration,
        initial_value: n.Expression | None = None,
    ) -> None:
        """
        A variable is initialized either by the statement declaring it (initial_value),
        or by its declaration (state variables, constants).
        """

        self._variable = variable
        self._was_analyzed = False
        self._elem_to_parse: n.TypeName | UnknownType | None = None
        self._initializedNotParsed: n.Expression | None = None
        self._reference_id: int | None = declaration.id

        self._init_from_declaration(declaration, initial_value or declaration.value)

    @property
    def underlying_variable(self) -> Variable:
        return self._variable

    @property
    def reference_id(self) -> int | None:
        """
        Return the solc id. It can be compared with the referencedDeclaration attr
        Returns None for variables synthesized by Slither
        """
        return self._reference_id

    def _handle_comment(self, documentation: str | None) -> None:
        if documentation is None:
            return
        for candidate in documentation.split(","):
            if "@custom:security non-reentrant" in candidate:
                self._variable.is_reentrant = False

            write_protection = re.search(
                r'@custom:security write-protection="([\w, ()]*)"', candidate
            )
            if write_protection:
                protections = self._variable.write_protection or []
                protections.append(write_protection.group(1))
                self._variable.write_protection = protections

    def _analyze_variable_attributes(self, declaration: n.VariableDeclaration) -> None:
        self._variable.visibility = Visibility(declaration.visibility)

    def _init_from_declaration(
        self, declaration: n.VariableDeclaration, init: n.Expression | None
    ) -> None:
        self._variable.name = declaration.name
        self._variable.is_constant = declaration.mutability == "constant"
        if declaration.mutability == "immutable":
            self._variable.is_immutable = True

        self._handle_comment(declaration.documentation)
        self._variable.natspec = parse_natspec(declaration.documentation)

        self._analyze_variable_attributes(declaration)

        if declaration.type_name is not None:
            self._elem_to_parse = declaration.type_name
        elif declaration.type_string is not None:
            # "var" declaration: the type is only known through its description
            self._elem_to_parse = UnknownType(declaration.type_string)
        else:
            raise ParsingError(f"Variable {declaration.name} has no type ({declaration.src})")

        self._initializedNotParsed = init
        self._variable.initialized = init is not None

    def analyze(self, caller_context: CallerContextExpression) -> None:
        # Can be re-analyzed due to inheritance
        if self._was_analyzed:
            return
        self._was_analyzed = True

        if self._elem_to_parse:
            self._variable.type = parse_type(self._elem_to_parse, caller_context)
            self._elem_to_parse = None

        if self._initializedNotParsed is not None:
            self._variable.expression = parse_expression(self._initializedNotParsed, caller_context)
            self._initializedNotParsed = None
