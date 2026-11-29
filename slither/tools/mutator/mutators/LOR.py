from slither.slithir.operations import Binary, BinaryType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of

logical_operators = [
    BinaryType.OROR,
    BinaryType.ANDAND,
]


class LOR(AbstractMutator):
    NAME = "LOR"
    HELP = "Logical Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            for ir in node.irs:
                if isinstance(ir, Binary) and ir.type in logical_operators:
                    halves = source_of(node).content.split(ir.type.value)
                    for op in logical_operators:
                        if op != ir.type:
                            self._replace_node(result, node, f"{halves[0]} {op.value} {halves[1]}")
        return result
