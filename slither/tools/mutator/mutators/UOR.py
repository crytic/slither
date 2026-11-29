from slither.core.expressions.unary_operation import UnaryOperationType, UnaryOperation
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of

unary_operators = [
    UnaryOperationType.PLUSPLUS_PRE,
    UnaryOperationType.MINUSMINUS_PRE,
    UnaryOperationType.PLUSPLUS_POST,
    UnaryOperationType.MINUSMINUS_POST,
    UnaryOperationType.MINUS_PRE,
]


class UOR(AbstractMutator):
    NAME = "UOR"
    HELP = "Unary Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            ir_expression = node.expression
            if not (
                isinstance(ir_expression, UnaryOperation) and ir_expression.type in unary_operators
            ):
                continue
            old_str = source_of(node).content
            for op in unary_operators:
                if ir_expression.type == op:
                    continue
                variable_read = str(node.variables_read[0])
                postfix = variable_read + str(op)
                prefix = str(op) + variable_read
                # The first mutation keeps the operator position, the second one flips it
                first, second = (prefix, postfix) if ir_expression.is_prefix else (postfix, prefix)
                if first != old_str and str(op) != "-":
                    self._replace_node(result, node, first)
                self._replace_node(result, node, second)
        return result
