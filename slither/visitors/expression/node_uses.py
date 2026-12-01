"""The variables and calls of a node, computed from its expression."""

from slither.core.cfg.node import Node
from slither.visitors.expression.call_classification import (
    ExternalIdentifierPredicate,
    classify_calls,
)
from slither.visitors.expression.find_calls import FindCalls
from slither.visitors.expression.read_var import ReadVar
from slither.visitors.expression.write_var import WriteVar


def compute_expression_uses(node: Node) -> None:
    """Compute the variables and calls of a node from its expression (Yul nodes classify their
    built-in calls with the Yul predicate)"""
    if node.is_yul:
        from slither.solc_parsing.yul.parse_yul import _is_external_yul_identifier

        analyze_node_expression(node, _is_external_yul_identifier)
    else:
        analyze_node_expression(node)


def analyze_node_expression(
    node: Node, is_external_identifier: ExternalIdentifierPredicate | None = None
) -> None:
    """Compute the variables and calls of a node once its expression is set.

    is_external_identifier tells which called identifiers are external calls (see classify_calls).
    """
    expression = node.expression
    if expression is None:
        return
    node.variables_read_as_expression = ReadVar(expression).result()
    node.variables_written_as_expression = WriteVar(expression).result()
    calls = FindCalls(expression).result()
    node.calls_as_expression = calls
    internal, external = classify_calls(calls, is_external_identifier)
    node.internal_calls_as_expressions = internal
    node.external_calls_as_expressions = external
