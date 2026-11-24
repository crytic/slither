from typing import Union, TYPE_CHECKING

from slither.core.cfg.node import Node
from slither.core.cfg.node import NodeType
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.identifier import Identifier
from slither.core.solidity_types.type import Type
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.expressions.expression_parsing import (
    parse_expression,
    parse_modifier_invocation,
)
from slither.visitors.expression.call_classification import classify_calls
from slither.visitors.expression.find_calls import FindCalls
from slither.visitors.expression.read_var import ReadVar
from slither.visitors.expression.write_var import WriteVar

if TYPE_CHECKING:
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
        if self._node.type == NodeType.VARIABLE and not self._node.expression:
            variable = self._node.variable_declaration
            assert variable is not None
            if variable.expression is not None:
                self._node.add_expression(variable.expression)
        if isinstance(self._unparsed_expression, n.ModifierInvocation):
            invocation = parse_modifier_invocation(self._unparsed_expression, caller_context)
            self._node.add_expression(invocation)
        elif self._unparsed_expression is not None:
            expression = parse_expression(self._unparsed_expression, caller_context)
            self._node.add_expression(expression)
            # self._unparsed_expression = None

        if self._node.expression:
            if self._node.type == NodeType.VARIABLE:
                variable = self._node.variable_declaration
                assert variable is not None
                variable_type = variable.type
                # Solidity variables are typed by parse_type
                assert variable_type is None or isinstance(variable_type, Type)
                # Update the expression to be an assignement to the variable
                _expression = AssignmentOperation(
                    Identifier(variable),
                    self._node.expression,
                    AssignmentOperationType.ASSIGN,
                    variable_type,
                )
                source_mapping = self._node.expression.source_mapping
                if source_mapping is not None:
                    _expression.set_offset(source_mapping, self._node.compilation_unit)
                self._node.add_expression(_expression, bypass_verif_empty=True)

            expression = self._node.expression
            read_var = ReadVar(expression)
            self._node.variables_read_as_expression = read_var.result()

            write_var = WriteVar(expression)
            self._node.variables_written_as_expression = write_var.result()

            find_call = FindCalls(expression)
            self._node.calls_as_expression = find_call.result()

            # Classify calls into internal and external
            # Internal: direct calls, Solidity built-ins (abi.encode, etc.), library calls
            # External: calls to external contracts
            internal, external = classify_calls(self._node.calls_as_expression)
            self._node.internal_calls_as_expressions = internal
            self._node.external_calls_as_expressions = external
