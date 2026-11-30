from typing import Union, TYPE_CHECKING

from slither.visitors.expression.node_uses import analyze_node_expression
from slither.core.cfg.node import Node
from slither.core.cfg.node import NodeType
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.expressions.expression_parsing import (
    parse_expression,
    parse_modifier_invocation,
)

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.solc_parsing.declarations.function import FunctionSolc
    from slither.solc_parsing.declarations.modifier import ModifierSolc


class NodeSolc:
    def __init__(self, node: Node) -> None:
        self._unparsed_expression: n.Expression | n.ModifierInvocation | None = None
        self._node = node

    @property
    def underlying_node(self) -> Node:
        return self._node

    def add_unparsed_expression(self, expression: n.Expression | n.ModifierInvocation) -> None:
        assert self._unparsed_expression is None
        self._unparsed_expression = expression

    def analyze_expressions(self, caller_context: Union["FunctionSolc", "ModifierSolc"]) -> None:
        if self._node.type is NodeType.VARIABLE and not self._node.expression:
            variable = self._node.variable_declaration
            assert variable is not None
            if variable.expression is not None:
                self._node.add_expression(variable.expression)
        if self._unparsed_expression is not None:
            self._node.add_expression(self._parse_unparsed_expression(caller_context))

        expression = self._node.expression
        if not expression:
            return
        if self._node.type is NodeType.VARIABLE:
            # Update the expression to be an assignement to the variable
            variable = self._node.variable_declaration
            assert variable is not None
            expression = assignment_to_variable(variable, expression, self._node.compilation_unit)
            self._node.add_expression(expression, bypass_verif_empty=True)
        analyze_node_expression(self._node)

    def _parse_unparsed_expression(
        self, caller_context: Union["FunctionSolc", "ModifierSolc"]
    ) -> Expression:
        assert self._unparsed_expression is not None
        if isinstance(self._unparsed_expression, n.ModifierInvocation):
            return parse_modifier_invocation(self._unparsed_expression, caller_context)
        return parse_expression(self._unparsed_expression, caller_context)


def assignment_to_variable(
    variable: Variable, value: Expression, compilation_unit: "SlitherCompilationUnit"
) -> AssignmentOperation:
    """`variable = value`, for the node declaring variable with value as initial value"""
    variable_type = variable.type
    # Solidity variables are typed by parse_type
    assert variable_type is None or isinstance(variable_type, Type)
    assignment = AssignmentOperation(
        Identifier(variable), value, AssignmentOperationType.ASSIGN, variable_type
    )
    if value.source_mapping is not None:
        assignment.set_offset(value.source_mapping, compilation_unit)
    return assignment
