from slither.core.cfg.node import Node
from slither.slithir.operations import Binary, BinaryType
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of

relational_operators = [
    BinaryType.LESS,
    BinaryType.GREATER,
    BinaryType.LESS_EQUAL,
    BinaryType.GREATER_EQUAL,
    BinaryType.EQUAL,
    BinaryType.NOT_EQUAL,
]


class ROR(AbstractMutator):
    NAME = "ROR"
    HELP = "Relational Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}

        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for node in function.nodes:
                if not self.should_mutate_node(node):
                    continue
                for ir in node.irs:
                    if isinstance(ir, Binary) and ir.type in relational_operators:
                        self._mutate_comparison(result, node, ir)
        return result

    def _mutate_comparison(self, result: MutationResult, node: Node, ir: Binary) -> None:
        """Replace the operator of a non-address comparison with every other relational one"""
        if ir.expression is None:
            return
        if str(ir.variable_left.type) == "address" or str(ir.variable_right) == "address":
            return
        alternative_ops = relational_operators[:]
        alternative_ops.remove(ir.type)
        for op in alternative_ops:
            start = source_of(ir.expression).start
            stop = start + source_of(ir.expression).length
            old_str = source_of(node).content
            line_no = source_of(node).lines
            new_str = (
                f"{old_str.split(ir.type.value)[0]}{op.value}{old_str.split(ir.type.value)[1]}"
            )
            create_patch_with_line(result, self.in_file, start, stop, old_str, new_str, line_no[0])
