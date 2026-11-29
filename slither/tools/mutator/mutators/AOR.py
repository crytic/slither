from slither.slithir.operations import Binary, BinaryType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.core.expressions.unary_operation import UnaryOperation
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.member_access import MemberAccess

arithmetic_operators = [
    BinaryType.ADDITION,
    BinaryType.DIVISION,
    BinaryType.MULTIPLICATION,
    BinaryType.SUBTRACTION,
    BinaryType.MODULO,
]


class AOR(AbstractMutator):
    NAME = "AOR"
    HELP = "Arithmetic operator replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            ir_expression = node.expression

            # Special cases handling .push and .pop on dynamic arrays.
            # The IR for these operations has a binary operation due to internal conversion
            # (see convert_to_push and convert_to_pop in slithir/convert.py)
            # however it's not present in the source code and should not be mutated.

            if (
                isinstance(ir_expression, CallExpression)
                and isinstance(ir_expression.called, MemberAccess)
                and ir_expression.called.member_name == "pop"
            ):
                continue

            # For a .push instruction we skip the last 6 IR operations
            # because they are fixed based on the internal conversion to the IR
            # while we need to look at the preceding instructions because
            # they might contain Binary IR to be mutated.
            # For example for a.push(3+x) it's correct to mutate 3+x.
            irs = (
                node.irs[:-6]
                if isinstance(ir_expression, CallExpression)
                and isinstance(ir_expression.called, MemberAccess)
                and ir_expression.called.member_name == "push"
                else node.irs
            )

            for ir in irs:
                if isinstance(ir, Binary) and ir.type in arithmetic_operators:
                    if isinstance(ir_expression, UnaryOperation):
                        continue
                    halves = source_of(node).content.split(ir.type.value)
                    if len(halves) != 2:
                        continue  # skip if assembly
                    for op in arithmetic_operators:
                        if op != ir.type:
                            self._replace_node(result, node, f"{halves[0]}{op.value}{halves[1]}")
        return result
