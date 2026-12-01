from slither.core.cfg.node import Node
from slither.core.source_mapping.source_mapping import Source
from slither.slithir.operations import Binary, BinaryType, Origin
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator

# (operator, is_prefix)
unary_operators = [("++", True), ("--", True), ("++", False), ("--", False), ("-", True)]

_PREFIX = {Origin.INCDEC_PRE: True, Origin.UNARY_MINUS: True, Origin.INCDEC_POST: False}


def _unaries(node: Node) -> list[tuple[Source, tuple[str, bool], str]]:
    """The `++`, `--` and unary `-` of the node: their span, (operator, whether it is a
    prefix), and the text of their operand (`nonces[user]` in `return nonces[user]++`)"""
    found: dict[tuple[int, int], tuple[Source, tuple[str, bool], str]] = {}
    for ir in node.irs:
        if not isinstance(ir, Binary) or ir.origin not in _PREFIX:
            continue
        source = ir.source
        if source is None or (source.start, source.length) in found:
            continue
        if ir.origin is Origin.UNARY_MINUS:
            operator = "-"
        else:
            operator = "++" if ir.type is BinaryType.ADDITION else "--"
        is_prefix = _PREFIX[ir.origin]
        text = source.content
        operand = text[len(operator) :] if is_prefix else text[: -len(operator)]
        found[(source.start, source.length)] = (source, (operator, is_prefix), operand.strip())
    return list(found.values())


class UOR(AbstractMutator):
    NAME = "UOR"
    HELP = "Unary Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            for source, unary, operand in _unaries(node):
                self._mutate_unary(result, source, unary, operand)
        return result

    def _mutate_unary(
        self, result: MutationResult, source: Source, unary: tuple[str, bool], operand: str
    ) -> None:
        """Replace the unary operator (only its span) with every other one, before and after the
        operand"""
        old_str = source.content
        start, stop = source.start, source.start + source.length
        line_no = source.lines[0]
        for op, is_prefix in unary_operators:
            if (op, is_prefix) == unary:
                continue
            postfix = operand + op
            prefix = op + operand
            # The first mutation keeps the operator position, the second one flips it
            first, second = (prefix, postfix) if unary[1] else (postfix, prefix)
            if first != old_str and op != "-":
                create_patch_with_line(result, self.in_file, start, stop, old_str, first, line_no)
            create_patch_with_line(result, self.in_file, start, stop, old_str, second, line_no)
