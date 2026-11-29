"""Arithmetic results have the operand type solc reports, whichever operand is narrower"""

from slither.slithir.operations import Binary, LibraryCall


SOURCE = """
library SafeCastLib {
    function safeCastTo128(uint256 x) internal pure returns (uint128) { return uint128(x); }
}
contract A {
    using SafeCastLib for uint256;
    function left(uint128 a, uint256 d) external pure returns (uint128) {
        return (a + d).safeCastTo128();
    }
    function right(uint128 a, uint256 d) external pure returns (uint128) {
        return (d + a).safeCastTo128();
    }
}
"""


def test_mixed_width_sum_reaches_its_using_for(slither_from_solidity_source) -> None:
    """crytic/slither#3103: `(a + d)` is a uint256, so `using SafeCastLib for uint256` applies"""
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("A")[0]
        for signature in ("left(uint128,uint256)", "right(uint128,uint256)"):
            irs = contract.get_function_from_signature(signature).slithir_operations
            sums = [ir for ir in irs if isinstance(ir, Binary)]
            assert [str(ir.lvalue.type) for ir in sums] == ["uint256"]
            calls = [ir for ir in irs if isinstance(ir, LibraryCall)]
            assert [ir.function.canonical_name for ir in calls] == [
                "SafeCastLib.safeCastTo128(uint256)"
            ]
