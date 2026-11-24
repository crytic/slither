from slither.core.cfg.node import Node
from slither.core.expressions.call_expression import CallExpression
from slither.visitors.expression.call_classification import classify_calls
from slither.visitors.expression.find_calls import FindCalls
from slither.visitors.expression.read_var import ReadVar
from slither.visitors.expression.write_var import WriteVar


def finalize_node(node: Node) -> None:
    """Compute the variables and calls of a node once its expression is set."""
    expression = node.expression
    if expression is None:
        return
    node.variables_read_as_expression = ReadVar(expression).result()
    node.variables_written_as_expression = WriteVar(expression).result()
    calls = [c for c in FindCalls(expression).result() if isinstance(c, CallExpression)]
    node.calls_as_expression = calls
    internal, external = classify_calls(calls)
    node.internal_calls_as_expressions = internal
    node.external_calls_as_expressions = external
