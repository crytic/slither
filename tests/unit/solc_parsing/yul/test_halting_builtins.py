"""crytic/slither#1927: Yul return, revert, stop, invalid and selfdestruct end the CFG path, like
a Solidity revert: no statement runs after them and they do not reach the implicit return."""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function

SOURCE = """
pragma solidity ^0.8.0;
contract C {
    function f(uint a) external returns (uint x) {
        assembly {
            if iszero(a) { revert(0, 0) }
            if eq(a, 1) { stop() }
            if eq(a, 2) { invalid() }
            if eq(a, 3) { selfdestruct(caller()) }
            mstore(0, a)
            return(0, 32)
        }
        x = 1;
    }

    function g() external pure {
        assembly {
            function fail() { revert(0, 0) }
            fail()
        }
    }
}
"""


def _halting(function: Function) -> dict[str, Node]:
    """The halting statements by their text (stop() is parsed as return(0,0))"""
    names = ("revert(", "return(", "invalid(", "selfdestruct(")
    return {
        str(node.expression): node
        for node in function.nodes
        if node.type is NodeType.EXPRESSION and str(node.expression).startswith(names)
    }


def test_yul_halts_end_the_path(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        (contract,) = sl.get_contract_from_name("C")
        f = contract.get_function_from_signature("f(uint256)")
        assert f is not None
        halting = _halting(f)
        assert len(halting) == 5, sorted(halting)
        assert all(node.sons == [] for node in halting.values())
        # x = 1 and the implicit return of x are not reachable: every path halts in assembly
        after = [n for n in f.nodes if str(n.expression) == "x = 1"]
        assert [n.is_reachable for n in after] == [False]
        implicit = [n for n in f.nodes if n.type is NodeType.RETURN]
        assert all(not n.is_reachable for n in implicit)

        (fail,) = [fn for fn in contract.functions if fn.name.startswith("fail")]
        (revert,) = [n for n in fail.nodes if str(n.expression).startswith("revert(")]
        assert revert.sons == []
