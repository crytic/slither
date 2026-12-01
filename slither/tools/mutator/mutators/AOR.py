from slither.slithir.operations import Binary, BinaryType, Origin
from slither.tools.mutator.utils.patch import MutationResult
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.utils import shadow

arithmetic_operators = [
    BinaryType.ADDITION,
    BinaryType.DIVISION,
    BinaryType.MULTIPLICATION,
    BinaryType.SUBTRACTION,
    BinaryType.MODULO,
]

_LOWERINGS = (
    Origin.PUSH,
    Origin.POP,
    Origin.INCDEC_PRE,
    Origin.INCDEC_POST,
    Origin.UNARY_MINUS,
)


class AOR(AbstractMutator):
    NAME = "AOR"
    HELP = "Arithmetic operator replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        for node in self._mutable_nodes():
            # push, pop and the unary operators lower to arithmetic that is not in the source
            irs = [
                ir
                for ir in node.irs
                if isinstance(ir, Binary)
                and ir.type in arithmetic_operators
                and ir.origin not in _LOWERINGS
            ]
            if shadow.ENABLED:
                shadow.report("aor", irs, shadow.old_aor_binaries(node, arithmetic_operators), node)
            for ir in irs:
                halves = source_of(node).content.split(ir.type.value)
                if len(halves) != 2:
                    continue  # skip if assembly
                for op in arithmetic_operators:
                    if op != ir.type:
                        self._replace_node(result, node, f"{halves[0]}{op.value}{halves[1]}")
        return result
