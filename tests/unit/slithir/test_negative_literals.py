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


def test_literal_arithmetic_is_folded(slither_from_solidity_source) -> None:
    """`2**256 - 1` is a rational constant: computing `2**256` in uint256 would overflow."""
    source = """
    contract Folded {
        function f() external pure returns (uint256, int256) {
            return (2**256 - 1, (1 - 2) * 3);
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("Folded")[0].functions[0]
        assert not [ir for ir in function.slithir_operations if isinstance(ir, Binary)]
        returned = function.slithir_operations[-1]
        assert [v.value for v in returned.values] == [2**256 - 1, -3]


def test_negation_of_reference_is_typed_by_the_reference(slither_from_solidity_source) -> None:
    source = """
    contract Negate {
        function f(int256[] memory data) external pure returns (int256) { return -data[0]; }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("Negate")[0].functions[0]
        negation = next(ir for ir in function.slithir_operations if isinstance(ir, Binary))
        assert str(negation.lvalue.type) == "int256"


def test_shift_amount_literal_keeps_an_unsigned_type(slither_from_solidity_source) -> None:
    """In `x >> 200` with an int8 `x`, 200 is not an int8."""
    source = """
    contract Shift {
        function f(int8 x) external pure returns (int8) { return x >> 200; }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("Shift")[0].functions[0]
        shift = next(ir for ir in function.slithir_operations if isinstance(ir, Binary))
        assert str(shift.lvalue.type) == "int8"
        assert str(shift.variable_right.type) == "uint256"
