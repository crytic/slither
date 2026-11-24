from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.core.expressions.unary_operation import UnaryOperationType, UnaryOperation


class MWA(AbstractMutator):
    NAME = "MWA"
    HELP = '"while" construct around statement'

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}

        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for node in function.nodes:
                if not self.should_mutate_node(node):
                    continue
                if node.type == NodeType.IFLOOP:
                    # Get the string
                    start = source_of(node).start
                    stop = start + source_of(node).length
                    old_str = source_of(node).content
                    line_no = source_of(node).lines
                    if not isinstance(node.expression, UnaryOperation):
                        new_str = str(UnaryOperationType.BANG) + "(" + old_str + ")"
                        create_patch_with_line(
                            result,
                            self.in_file,
                            start,
                            stop,
                            old_str,
                            new_str,
                            line_no[0],
                        )
        return result
