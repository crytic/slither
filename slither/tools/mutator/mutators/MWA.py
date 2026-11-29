from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.core.expressions.unary_operation import UnaryOperationType, UnaryOperation


class MWA(AbstractMutator):
    NAME = "MWA"
    HELP = '"while" construct around statement'

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            if node.type == NodeType.IFLOOP and not isinstance(node.expression, UnaryOperation):
                new_str = str(UnaryOperationType.BANG) + "(" + source_of(node).content + ")"
                self._replace_node(result, node, new_str)
        return result
