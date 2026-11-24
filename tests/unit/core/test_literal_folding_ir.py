"""Literal-only arithmetic is folded into constants when lowered to SlithIR"""

from slither.slithir.operations import Assignment, Binary, BinaryType, Unary
from slither.slithir.variables import Constant

SOURCE = """
contract Folding {
    function modulo() external pure returns (int256) {
        int256 a = (-5 % 3) + 1;
        return a;
    }
    function negated_modulo() external pure returns (int256) {
        int256 b = -(-5 % 3);
        return b;
    }
    function bitwise_not() external pure returns (int256) {
        int256 c = ~5 + 1;
        return c;
    }
    function negated_bitwise_not() external pure returns (int256) {
        int256 d = -(~5);
        return d;
    }
}
"""


def _function(slither, name: str):
    contract = slither.get_contract_from_name("Folding")[0]
    return next(f for f in contract.functions if f.name == name)


def _binary_types(function) -> list[BinaryType]:
    return [ir.type for ir in function.slithir_operations if isinstance(ir, Binary)]


def test_modulo_operand_is_not_folded(slither_from_solidity_source) -> None:
    """Solidity's modulo truncates (-5 % 3 == -2): it is computed by the IR, not folded"""
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        for name in ("modulo", "negated_modulo"):
            function = _function(slither, name)
            assert BinaryType.MODULO in _binary_types(function), name
            modulo = next(
                ir
                for ir in function.slithir_operations
                if isinstance(ir, Binary) and ir.type is BinaryType.MODULO
            )
            left = modulo.variable_left
            assert isinstance(left, Constant) and left.value == -5


def test_bitwise_not_operand_is_lowered(slither_from_solidity_source) -> None:
    """~ is not folded: an expression using it is lowered instead of failing"""
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        for name in ("bitwise_not", "negated_bitwise_not"):
            function = _function(slither, name)
            assert any(isinstance(ir, Unary) for ir in function.slithir_operations), name
            assigned = [ir for ir in function.slithir_operations if isinstance(ir, Assignment)]
            assert len(assigned) == 1
            assert not isinstance(assigned[0].rvalue, Constant)
