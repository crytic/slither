from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.core.expressions.assignment_operation import (
    AssignmentOperationType,
    AssignmentOperation,
)

assignment_operators = [
    AssignmentOperationType.ASSIGN_ADDITION,
    AssignmentOperationType.ASSIGN_SUBTRACTION,
    AssignmentOperationType.ASSIGN,
    AssignmentOperationType.ASSIGN_OR,
    AssignmentOperationType.ASSIGN_CARET,
    AssignmentOperationType.ASSIGN_AND,
    AssignmentOperationType.ASSIGN_LEFT_SHIFT,
    AssignmentOperationType.ASSIGN_RIGHT_SHIFT,
    AssignmentOperationType.ASSIGN_MULTIPLICATION,
    AssignmentOperationType.ASSIGN_DIVISION,
    AssignmentOperationType.ASSIGN_MODULO,
]


class ASOR(AbstractMutator):
    NAME = "ASOR"
    HELP = "Assignment Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            for ir in node.irs:
                if (
                    isinstance(ir.expression, AssignmentOperation)
                    and ir.expression.type in assignment_operators
                ):
                    if ir.expression.type == AssignmentOperationType.ASSIGN:
                        continue
                    alternative_ops = assignment_operators[:]
                    try:
                        alternative_ops.remove(ir.expression.type)
                    except ValueError:
                        continue
                    for op in alternative_ops:
                        if op != ir.expression:
                            old_str = source_of(node).content
                            halves = old_str.split(str(ir.expression.type))
                            self._replace_node(result, node, f"{halves[0]}{op}{halves[1]}")
        return result
