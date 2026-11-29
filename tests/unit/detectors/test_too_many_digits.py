"""too-many-digits ignores the bytecode that type(C).creationCode becomes."""

from slither.detectors.statements.too_many_digits import TooManyDigits
from slither.slithir.operations import Assignment
from slither.slithir.variables import Constant

SOURCE = """
contract D { function f() external pure returns (uint) { return 2**100; } }
contract C {
    function code() external pure returns (bytes memory) { return type(D).creationCode; }
    function digits() external pure returns (uint) { return 100000000; }
}
"""


def test_contract_code_is_not_a_literal(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        (contract,) = slither.get_contract_from_name("C")
        code = contract.get_function_from_signature("code()")
        constants = [
            ir.rvalue
            for node in code.nodes
            for ir in node.irs
            if isinstance(ir, Assignment) and isinstance(ir.rvalue, Constant)
        ]
        assert any("00000" in constant.original_value for constant in constants)

        slither.register_detector(TooManyDigits)
        (results,) = slither.run_detectors()
        flagged = {result["elements"][0]["name"] for result in results}
        assert flagged == {"digits"}
