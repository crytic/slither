"""SSA construction of writes through references and storage pointers"""

from slither import Slither
from slither.core.declarations import Function
from slither.slithir.operations import Phi, PhiCallback
from slither.slithir.utils.ssa_verifier import verify_function_ssa


def _function(slither: Slither, signature: str) -> Function:
    function = slither.get_contract_from_name("C")[0].get_function_from_signature(signature)
    assert function is not None
    return function


def _phis_defining(function: Function, name: str) -> list[Phi]:
    return [
        ir
        for node in function.nodes
        for ir in node.irs_ssa
        if isinstance(ir, Phi) and not isinstance(ir, PhiCallback) and ir.lvalue.name == name
    ]


def test_store_merges_the_version_left_by_a_call_in_the_index(
    slither_from_solidity_source,
) -> None:
    """In s.arr[g()] = 1, the store updates the version of s that g() left"""
    source = """
    contract C {
        struct S { uint x; uint[] arr; }
        S s;
        function g() internal returns (uint) { s.x = 2; return 0; }
        function f() public returns (uint) {
            s.arr[g()] = 1;
            return s.x;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f()")
        assert verify_function_ssa(f) == []
        [callback] = [ir for node in f.nodes for ir in node.irs_ssa if isinstance(ir, PhiCallback)]
        [store_phi] = [phi for phi in _phis_defining(f, "s") if phi.node is callback.node]
        assert store_phi.rvalues == [callback.lvalue]
