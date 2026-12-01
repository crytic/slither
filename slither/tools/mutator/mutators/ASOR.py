from slither.slithir.operations import Binary
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils import shadow
from slither.utils.source_mapping import source_of

assignment_operators = ["+=", "-=", "=", "|=", "^=", "&=", "<<=", ">>=", "*=", "/=", "%="]


class ASOR(AbstractMutator):
    NAME = "ASOR"
    HELP = "Assignment Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            operators = [
                ir.assignment_operator
                for ir in node.irs
                if isinstance(ir, Binary) and ir.assignment_operator is not None
            ]
            if shadow.ENABLED:
                old = shadow.old_asor_operators(node)
                shadow.report("asor", list(dict.fromkeys(operators)), old, node)
            for operator in operators:
                old_str = source_of(node).content
                halves = old_str.split(operator)
                for op in assignment_operators:
                    if op != operator:
                        self._replace_node(result, node, f"{halves[0]}{op}{halves[1]}")
        return result
