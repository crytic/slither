from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.slithir.utils.conditions import is_negated_condition


class MWA(AbstractMutator):
    NAME = "MWA"
    HELP = '"while" construct around statement'

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            if node.type is not NodeType.IFLOOP:
                continue
            if not is_negated_condition(node):
                new_str = "!(" + source_of(node).content + ")"
                self._replace_node(result, node, new_str)
        return result
