from slither.core.cfg.node import Node
from slither.slithir.operations import Binary, BinaryType, Origin
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils import shadow
from slither.utils.source_mapping import source_of

# (operator, is_prefix)
unary_operators = [("++", True), ("--", True), ("++", False), ("--", False), ("-", True)]

_PREFIX = {Origin.INCDEC_PRE: True, Origin.UNARY_MINUS: True, Origin.INCDEC_POST: False}


def _statement_unary(node: Node) -> tuple[str, bool] | None:
    """The unary operator of a statement that is only a `++`, `--` or `-`, and its position"""
    span = source_of(node)
    for ir in node.irs:
        if ir.origin not in _PREFIX or not isinstance(ir, Binary):
            continue
        source = ir.source
        if source is None or (source.start, source.length) != (span.start, span.length):
            continue
        if ir.origin is Origin.UNARY_MINUS:
            return "-", True
        operator = "++" if ir.type is BinaryType.ADDITION else "--"
        return operator, _PREFIX[ir.origin]
    return None


class UOR(AbstractMutator):
    NAME = "UOR"
    HELP = "Unary Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            unary = _statement_unary(node)
            if shadow.ENABLED:
                shadow.report("uor", unary, shadow.old_uor(node), node)
            if unary is None:
                continue
            old_str = source_of(node).content
            for op, is_prefix in unary_operators:
                if (op, is_prefix) == unary:
                    continue
                variable_read = str(node.variables_read[0])
                postfix = variable_read + op
                prefix = op + variable_read
                # The first mutation keeps the operator position, the second one flips it
                first, second = (prefix, postfix) if unary[1] else (postfix, prefix)
                if first != old_str and op != "-":
                    self._replace_node(result, node, first)
                self._replace_node(result, node, second)
        return result
