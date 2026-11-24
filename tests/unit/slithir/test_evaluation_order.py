from slither.slithir.operations import InternalCall


SOURCE = """
contract Order {
    mapping(uint256 => uint256) m;
    uint256[4] arr;
    uint256 t;
    function l() internal returns (uint256) { t = t * 10 + 1; return 1; }
    function r() internal returns (uint256) { t = t * 10 + 2; return 2; }
    function k() internal returns (uint256) { t = t * 10 + 3; return 3; }
    function assign() external { m[l()] = r(); }
    function compound() external { m[l()] += r(); }
    function tuple() external { (arr[l()], arr[k()]) = (r(), 4); }
    function nested() external { arr[l()] = arr[k()] = r(); }
}
"""


def _call_order(slither, signature: str) -> list[str]:
    function = slither.get_contract_from_name("Order")[0].get_function_from_signature(signature)
    return [ir.function.name for ir in function.slithir_operations if isinstance(ir, InternalCall)]


def test_assignment_evaluates_right_hand_side_first(slither_from_solidity_source) -> None:
    """solc (legacy and via-IR) evaluates the right-hand side of an assignment first."""
    with slither_from_solidity_source(SOURCE) as slither:
        assert _call_order(slither, "assign()") == ["r", "l"]
        assert _call_order(slither, "compound()") == ["r", "l"]
        assert _call_order(slither, "tuple()") == ["r", "l", "k"]
        assert _call_order(slither, "nested()") == ["r", "k", "l"]
