from slither.utils import shadow
from slither.core.cfg.node import Node
from slither.core.solidity_types import ElementaryType
from slither.slithir.operations import Binary, BinaryType
from slither.slithir.variables import Constant
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of

relational_operators = [
    BinaryType.LESS,
    BinaryType.GREATER,
    BinaryType.LESS_EQUAL,
    BinaryType.GREATER_EQUAL,
    BinaryType.EQUAL,
    BinaryType.NOT_EQUAL,
]

# The operators equivalent on an unsigned operand compared with 0, with 0 on the right
# (`x == 0` is `x <= 0`) or on the left (`0 == x` is `0 >= x`)
_UNSIGNED_ZERO_RIGHT = [
    {BinaryType.EQUAL, BinaryType.LESS_EQUAL},
    {BinaryType.NOT_EQUAL, BinaryType.GREATER},
]
_UNSIGNED_ZERO_LEFT = [
    {BinaryType.EQUAL, BinaryType.GREATER_EQUAL},
    {BinaryType.NOT_EQUAL, BinaryType.LESS},
]


def _is_zero(value: object) -> bool:
    return isinstance(value, Constant) and value.value == 0


def _is_unsigned(value: object) -> bool:
    value_type = getattr(value, "type", None)
    return isinstance(value_type, ElementaryType) and value_type.name.startswith("uint")


def _equivalent_operators(ir: Binary) -> set[BinaryType]:
    """The operators that give the same result as ir's on its operands: their mutants are
    equivalent, no test can kill them"""
    left, right = ir.variable_left, ir.variable_right
    classes: list[set[BinaryType]] = []
    if _is_unsigned(left) and _is_zero(right):
        classes = _UNSIGNED_ZERO_RIGHT
    elif _is_zero(left) and _is_unsigned(right):
        classes = _UNSIGNED_ZERO_LEFT
    for equivalent in classes:
        if ir.type in equivalent:
            return equivalent
    return {ir.type}


class ROR(AbstractMutator):
    NAME = "ROR"
    HELP = "Relational Operator Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}

        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for node in function.nodes:
                if not self.should_mutate_node(node):
                    continue
                for ir in node.irs_of(Binary):
                    if ir.type in relational_operators:
                        self._mutate_comparison(result, node, ir)
        return result

    def _mutate_comparison(self, result: MutationResult, node: Node, ir: Binary) -> None:
        """Replace the operator of a non-address comparison with every other relational one"""
        if shadow.ENABLED and ir.expression is not None:
            shadow.check("source", ir.source, ir.expression.source_mapping, ir)
        source = ir.source
        if source is None:
            return
        if str(ir.variable_left.type) == "address" or str(ir.variable_right.type) == "address":
            return
        equivalent = _equivalent_operators(ir)
        for op in relational_operators:
            if op in equivalent:
                continue
            start = source.start
            stop = start + source.length
            old_str = source_of(node).content
            line_no = source_of(node).lines
            new_str = (
                f"{old_str.split(ir.type.value)[0]}{op.value}{old_str.split(ir.type.value)[1]}"
            )
            create_patch_with_line(result, self.in_file, start, stop, old_str, new_str, line_no[0])
