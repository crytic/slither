from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of


class RR(AbstractMutator):
    NAME = "RR"
    HELP = "Revert Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            if node.type not in (
                NodeType.ENTRYPOINT,
                NodeType.IF,
                NodeType.ENDIF,
                NodeType.ENDLOOP,
                NodeType.PLACEHOLDER,
            ):
                old_str = source_of(node).content
                if node.type == NodeType.RETURN and not old_str.lstrip().startswith("return"):
                    continue  # skip the return declarations in fn signatures
                if not old_str.lstrip().startswith("revert"):
                    self._replace_node(result, node, "revert()")
        return result
