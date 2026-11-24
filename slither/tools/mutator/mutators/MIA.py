from slither.core.cfg.node import NodeType
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.core.expressions.unary_operation import UnaryOperationType, UnaryOperation


class MIA(AbstractMutator):
    NAME = "MIA"
    HELP = '"if" construct around statement'

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for node in function.nodes:
                if not self.should_mutate_node(node):
                    continue
                if node.type == NodeType.IF and node.expression is not None:
                    # Get the string
                    start = source_of(node.expression).start
                    stop = start + source_of(node.expression).length
                    old_str = source_of(node).content
                    line_no = source_of(node).lines
                    # Replace the expression with true and false
                    for value in ["true", "false"]:
                        new_str = value
                        create_patch_with_line(
                            result,
                            self.in_file,
                            start,
                            stop,
                            old_str,
                            new_str,
                            line_no[0],
                        )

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
