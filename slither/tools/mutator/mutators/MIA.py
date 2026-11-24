from slither.core.cfg.node import Node, NodeType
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
                if self.should_mutate_node(node) and node.type is NodeType.IF:
                    self._mutate_condition(result, node)
        return result

    def _mutate_condition(self, result: MutationResult, node: Node) -> None:
        """Replace the condition of an if with true, false and its negation"""
        expression = node.expression
        if expression is None:
            return
        start = source_of(expression).start
        stop = start + source_of(expression).length
        old_str = source_of(node).content
        line_no = source_of(node).lines[0]
        new_strs = ["true", "false"]
        if not isinstance(expression, UnaryOperation):
            new_strs.append(str(UnaryOperationType.BANG) + "(" + old_str + ")")
        for new_str in new_strs:
            create_patch_with_line(result, self.in_file, start, stop, old_str, new_str, line_no)
