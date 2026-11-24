"""Interprocedural value-set analysis with branch refinement."""

from slither.analyses.dataflow.value_analysis import ValueDriver
from slither.analyses.dataflow.values import Nullness
from slither.slithir.operations import Assignment, Return

SOURCE = """
contract V {
    uint stored;
    function add1(uint x) internal pure returns (uint) { return x + 1; }
    function constants() public returns (uint) {
        uint a = add1(1);
        uint b = add1(5);
        stored = a;
        return b;
    }
    function loop(uint n) public returns (uint) {
        uint i = 0;
        while (i < n) { i = i + 1; }
        return i;
    }
    function dead(uint v) public returns (uint) {
        if (v == 0) { revert(); }
        require(v < 10);
        return v;
    }
    function countdown(uint n) internal returns (uint) {
        if (n == 0) return 0;
        return countdown(n - 1);
    }
    function recursion(uint n) public returns (uint) { return countdown(n); }
    function dynamicTypes(bytes memory data, string memory text) public pure returns (uint) {
        bytes memory copy = data;
        string memory label = text;
        uint256 size = copy.length;
        require(size > 0 && bytes(label).length != 0);
        return size;
    }
}
"""


def _returned(driver: ValueDriver, function):
    for node in function.nodes:
        for ir in node.irs_ssa:
            if isinstance(ir, Return) and ir.values:
                return driver.value_before(node, ir, ir.values[0])
    return None


def _assigned(driver: ValueDriver, function, name: str):
    for node in function.nodes:
        for ir in node.irs_ssa:
            if (
                isinstance(ir, Assignment)
                and ir.lvalue is not None
                and ir.lvalue.name.startswith(name)
            ):
                return driver.value_before(node, ir, ir.rvalue)
    return None


def test_constants_flow_through_call_contexts(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("V")[0]
        driver = ValueDriver()
        constants = contract.get_function_from_signature("constants()")
        stored = _assigned(driver, constants, "stored")
        assert stored is not None and stored.singleton == 2
        returned = _returned(driver, constants)
        assert returned is not None and returned.singleton == 6


def test_loop_widening_and_refinement(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("V")[0]
        driver = ValueDriver()
        returned = _returned(driver, contract.get_function_from_signature("loop(uint256)"))
        assert returned is not None and returned.low == 0
        dead = contract.get_function_from_signature("dead(uint256)")
        value = _returned(driver, dead)
        assert value is not None
        assert value.nullness is Nullness.NONZERO
        assert (value.low, value.high) == (1, 9)


def test_recursive_summary(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("V")[0]
        driver = ValueDriver()
        value = _returned(driver, contract.get_function_from_signature("recursion(uint256)"))
        assert value is not None and value.singleton == 0


def test_dynamic_types_are_unbounded(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        contract = slither.get_contract_from_name("V")[0]
        driver = ValueDriver()
        function = contract.get_function_from_signature("dynamicTypes(bytes,string)")
        value = _returned(driver, function)
        assert value is not None and value.nullness is Nullness.NONZERO


EDGE_SOURCE = """
interface I { function g() external; }
contract E {
    uint s;
    function refinedAtJoin(uint x) public pure returns (uint) {
        uint y = x;
        if (x == 0) { y = 1; }
        return y;
    }
    function catchSeesStateBeforeCall(I i) public returns (uint) {
        s = 7;
        try i.g() { return 0; } catch { return s; }
    }
}
"""


def test_block_arguments_keep_branch_refinements(slither_from_solidity_source) -> None:
    """The argument passed on the edge x != 0 is refined there: the join receives it nonzero"""
    with slither_from_solidity_source(EDGE_SOURCE) as slither:
        contract = slither.get_contract_from_name("E")[0]
        driver = ValueDriver()
        returned = _returned(driver, contract.get_function_from_signature("refinedAtJoin(uint256)"))
        assert returned is not None and returned.nullness is Nullness.NONZERO


def test_catch_clause_sees_state_before_try_call(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(EDGE_SOURCE) as slither:
        contract = slither.get_contract_from_name("E")[0]
        driver = ValueDriver()
        function = contract.get_function_from_signature("catchSeesStateBeforeCall(address)")
        returned = [
            driver.value_before(node, ir, ir.values[0])
            for node in function.nodes
            for ir in node.irs_ssa
            if isinstance(ir, Return) and ir.values
        ]
        assert [r.singleton if r is not None else None for r in returned] == [0, 7]


REVERT_SOURCE = """
contract R {
    error Zero();
    function customError(uint a) public pure returns (uint) {
        if (a == 0) revert Zero();
        return a;
    }
    function yulRevert(uint a) public pure returns (uint) {
        if (a == 0) { assembly { revert(0, 0) } }
        return a;
    }
    function invalidOpcode(uint a) public pure returns (uint) {
        if (a == 0) { assembly { invalid() } }
        return a;
    }
    function isZero(uint a) internal pure returns (bool) {
        if (a != 0) { return false; }
    }
    function implicitReturn(uint x) public pure returns (uint) {
        if (!isZero(x)) { return x; }
        return 1;
    }
    function clamp(uint n) internal pure returns (uint) {
        if (n == 0) return 0;
        uint r = clamp(n - 1);
        if (r >= 5) return 5;
        return r + 1;
    }
    function widenedRecursion(uint n) public pure returns (uint) { return clamp(n); }
}
"""


def _first_return(slither, signature: str):
    contract = slither.get_contract_from_name("R")[0]
    return _returned(ValueDriver(), contract.get_function_from_signature(signature))


def test_custom_error_and_yul_reverts_end_the_path(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(REVERT_SOURCE) as slither:
        for signature in ("customError(uint256)", "yulRevert(uint256)", "invalidOpcode(uint256)"):
            value = _first_return(slither, signature)
            assert value is not None and value.nullness is Nullness.NONZERO, signature


def test_exit_without_return_keeps_both_outcomes(slither_from_solidity_source) -> None:
    """isZero(0) falls through and returns false, so !isZero(x) does not prove x != 0."""
    with slither_from_solidity_source(REVERT_SOURCE) as slither:
        value = _first_return(slither, "implicitReturn(uint256)")
        assert value is not None and value.nullness is Nullness.UNKNOWN


def test_recursion_widened_above_its_fixpoint_terminates(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(REVERT_SOURCE) as slither:
        value = _first_return(slither, "widenedRecursion(uint256)")
        assert value is not None and (value.low, value.high) == (0, 5)


CONVERSION_SOURCE = """
contract K {
    function maxUint() public pure returns (uint) { uint m = uint256(-1); return m; }
    function maxUint8() public pure returns (uint) { uint m = uint8(-1); return m; }
}
"""


def test_constant_conversion_wraps_to_the_target_type(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CONVERSION_SOURCE, "0.6.12") as slither:
        contract = slither.get_contract_from_name("K")[0]
        driver = ValueDriver()
        expected = {"maxUint()": 2**256 - 1, "maxUint8()": 255}
        for signature, singleton in expected.items():
            value = _returned(driver, contract.get_function_from_signature(signature))
            assert value is not None and value.singleton == singleton, signature
