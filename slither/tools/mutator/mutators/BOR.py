from slither.slithir.operations import Binary, BinaryType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of

bitwise_operators = [
    BinaryType.AND,
    BinaryType.OR,
    BinaryType.LEFT_SHIFT,
    BinaryType.RIGHT_SHIFT,
    BinaryType.CARET,
]


class BOR(AbstractMutator):
    NAME = "BOR"
    HELP = "Bitwise Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            for ir in node.irs:
                if isinstance(ir, Binary) and ir.type in bitwise_operators:
                    halves = source_of(node).content.split(ir.type.value)
                    if len(halves) != 2:
                        continue  # skip if assembly
                    for op in bitwise_operators:
                        if op != ir.type:
                            self._replace_node(result, node, f"{halves[0]}{op.value}{halves[1]}")
        return result
