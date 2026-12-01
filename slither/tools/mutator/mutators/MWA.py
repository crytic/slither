from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.slithir.utils.conditions import is_negated_condition
from slither.utils import shadow


class MWA(AbstractMutator):
    NAME = "MWA"
    HELP = '"while" construct around statement'

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            if node.type is not NodeType.IFLOOP:
                continue
            negated = is_negated_condition(node)
            if shadow.ENABLED:
                old = shadow.old_is_unary(node.expression)
                shadow.report("negated-condition", negated, old, node)
            if not negated:
                new_str = "!(" + source_of(node).content + ")"
                self._replace_node(result, node, new_str)
        return result
