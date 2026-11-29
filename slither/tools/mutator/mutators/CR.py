from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of


class CR(AbstractMutator):
    NAME = "CR"
    HELP = "Comment Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            if node.type not in (NodeType.ENTRYPOINT, NodeType.ENDIF, NodeType.ENDLOOP):
                self._replace_node(result, node, "//" + source_of(node).content)
        return result
