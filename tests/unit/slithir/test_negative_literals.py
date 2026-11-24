from slither.slithir.operations import Assignment, Binary, BinaryType
from slither.slithir.variables import Constant


SOURCE = """
contract NegativeLiterals {
    function f(int16 y) external pure returns (int8, int16, int256, int128) {
        int8 x = -5;
        int16 z = -5 * y;
        int256 w = -(2**255);
        int128 big = int128(-15020747223577971847873055805199241511);
        return (x, z, w, big);
    }
}
"""


def test_negative_literals_are_constants(slither_from_solidity_source) -> None:
    """`-5` is a rational constant, not `0 - 5` computed (and underflowing) in uint256."""
    with slither_from_solidity_source(SOURCE) as slither:
        function = slither.get_contract_from_name("NegativeLiterals")[0].functions[0]
        irs = function.slithir_operations
        subtractions = [
            ir for ir in irs if isinstance(ir, Binary) and ir.type == BinaryType.SUBTRACTION
        ]
        assert subtractions == []
        powers = [ir for ir in irs if isinstance(ir, Binary) and ir.type == BinaryType.POWER]
        assert powers == []
        assigned = {str(ir.lvalue): ir.rvalue for ir in irs if isinstance(ir, Assignment)}
        assert isinstance(assigned["x"], Constant) and assigned["x"].value == -5
        assert isinstance(assigned["w"], Constant) and assigned["w"].value == -(2**255)


def test_literal_operand_takes_the_other_operand_type(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        function = slither.get_contract_from_name("NegativeLiterals")[0].functions[0]
        multiplication = next(
            ir
            for ir in function.slithir_operations
            if isinstance(ir, Binary) and ir.type == BinaryType.MULTIPLICATION
        )
        assert str(multiplication.lvalue.type) == "int16"
