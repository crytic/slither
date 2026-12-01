import warnings

import pytest

from slither.core.declarations import SolidityFunction
from slither.core.expressions.identifier import Identifier


def test_vyper_external_calls_classification(slither_from_vyper_source):
    source = """
@internal
def foo():
    pass

@external
def test(a: address):
    self.foo()
    raw_call(a, b"")
    send(a, 1)
    x: bytes32 = keccak256(b"")
"""
    with slither_from_vyper_source(source) as sl:
        contract = sl.contracts[0]
        func = contract.get_function_from_signature("test(address)")

        external_called = [
            str(call_expr.called) for call_expr in func.external_calls_as_expressions
        ]
        assert any("raw_call" in name for name in external_called)
        # Vyper's send reverts on failure: it is lowered to Solidity's transfer
        assert any("transfer" in name for name in external_called)

        internal_calls = [
            call_expr for node in func.nodes for call_expr in node.internal_calls_as_expressions
        ]
        internal_called = [str(call_expr.called) for call_expr in internal_calls]
        assert any("self.foo" in name for name in internal_called)
        assert any("keccak256" in name for name in internal_called)


def test_yul_external_calls_classification(slither_from_solidity_source):
    source = """
pragma solidity ^0.8.19;

contract Test {
    function yulCalls(address target) external {
        assembly {
            let g := gas()
            let c := call(g, target, 0, 0, 0, 0, 0)
            let cc := callcode(g, target, 0, 0, 0, 0, 0)
            let d := delegatecall(g, target, 0, 0, 0, 0)
            let s := staticcall(g, target, 0, 0, 0, 0)
            pop(c)
            pop(cc)
            pop(d)
            pop(s)
        }
    }
}
"""
    with slither_from_solidity_source(source) as sl:
        contract = sl.contracts[0]
        func = contract.get_function_from_signature("yulCalls(address)")

        external_names = set()
        for call in func.external_calls_as_expressions:
            called = call.called
            assert isinstance(called, Identifier)
            assert isinstance(called.value, SolidityFunction)
            external_names.add(called.value.name.split("(")[0])

        assert external_names == {"call", "callcode", "delegatecall", "staticcall"}


def test_only_calls_to_other_contracts_are_external(slither_from_solidity_source):
    """crytic/slither#2073: abi.encode, library calls and struct member reads were
    listed as external calls"""
    source = """
pragma solidity ^0.8.0;
library Address {
    function sendValue(address payable a, uint256 v) internal {
        (bool ok, ) = a.call{value: v}("");
        require(ok);
    }
}
library Ext { function ext(uint256 a) external pure returns (uint256) { return a; } }
interface IT { function f() external; }
contract C {
    struct S { uint256 x; }
    S s;
    IT t;
    function g(address payable a) external returns (bytes memory r) {
        r = abi.encode(s.x);
        Address.sendValue(a, 1);
        uint256 y = s.x + Ext.ext(1);
        t.f();
    }
}
"""
    with slither_from_solidity_source(source) as sl:
        function = sl.get_contract_from_name("C")[0].get_function_from_signature("g(address)")
        assert function is not None
        external = sorted(str(call) for call in function.external_calls_as_expressions)
        assert external == ["t.f()"]


def test_expression_views_are_deprecated(slither_from_solidity_source):
    """The *_as_expression(s) views warn: the IR (high_level_calls, variables_read, ...) has the
    same facts"""
    source = """
pragma solidity ^0.8.0;
interface IT { function f() external; }
contract C {
    IT t;
    function g() external { t.f(); }
}
"""
    with slither_from_solidity_source(source) as sl:
        function = sl.get_contract_from_name("C")[0].get_function_from_signature("g()")
        assert function is not None
        with pytest.warns(DeprecationWarning, match="external_calls_as_expressions"):
            assert [str(call) for call in function.external_calls_as_expressions] == ["t.f()"]
        with pytest.warns(DeprecationWarning, match="variables_read_as_expression"):
            assert [str(e) for e in function.nodes[1].variables_read_as_expression] == ["t"]
        # The function summary keeps the external calls, without warning
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert function.get_summary()[7] == ["t.f()"]
