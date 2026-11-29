"""`c.f(...)` reaches only functions callable through a member access"""

from slither.slithir.operations import HighLevelCall


def test_yul_function_does_not_shadow_external_target(slither_from_solidity_source) -> None:
    """crytic/slither#2839: the Yul `function f` inside State.f is not a call target of s.f()"""
    source = """
    contract State {
        function f() public returns (uint256) {
            assembly { function f() {} }
            return 0;
        }
    }
    contract C {
        uint256 y;
        State s;
        function g() public { y = s.f(); }
    }
    """
    with slither_from_solidity_source(source) as slither:
        g = slither.get_contract_from_name("C")[0].get_function_from_signature("g()")
        calls = [ir for ir in g.slithir_operations if isinstance(ir, HighLevelCall)]
        assert [ir.function.canonical_name for ir in calls] == ["State.f()"]
