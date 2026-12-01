"""The typed IR views (Node.irs_of, Node.irs_ssa_of, Function.irs_of) select exactly what an
isinstance filter of the IR selects, in order, and the target contract of each high level call
is the contract the deprecated Function.high_level_calls pairs with it"""

import inspect
from typing import assert_type

import pytest

import slither.slithir.operations as operations
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.slithir.operations import Binary, HighLevelCall, LibraryCall, Operation, Return

SOURCE = """
pragma solidity 0.8.19;

interface I {
    function g() external returns (uint);
}

library L {
    function ext(uint x) public pure returns (uint) { return x; }
}

contract C {
    uint[] arr;

    function me() public pure returns (uint) { return 1; }

    function f(uint x, I i) public returns (uint) {
        uint y = i.g() + L.ext(x) + this.me();
        arr.push(y * 2);
        if (y > arr.length) {
            return y - 1;
        }
        (bool ok, ) = address(i).call("");
        require(ok);
        return y;
    }
}
"""

KINDS = [c for c in vars(operations).values() if inspect.isclass(c) and issubclass(c, Operation)]


def test_irs_of_matches_isinstance_filter(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        functions = sl.get_contract_from_name("C")[0].functions
        for function in functions:
            for kind in KINDS:
                expected = [ir for ir in function.slithir_operations if isinstance(ir, kind)]
                assert function.irs_of(kind) == expected
                for node in function.nodes:
                    assert node.irs_of(kind) == [ir for ir in node.irs if isinstance(ir, kind)]
                    ssa = [ir for ir in node.irs_ssa if isinstance(ir, kind)]
                    assert node.irs_ssa_of(kind) == ssa


def test_irs_of_keeps_order_across_subclasses(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        f = sl.get_contract_from_name("C")[0].get_function_from_signature("f(uint256,address)")
        calls = [type(ir) for node in f.nodes for ir in node.irs_of(HighLevelCall)]
    assert calls == [HighLevelCall, LibraryCall, HighLevelCall]


def test_views_follow_replaced_ir(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        f = sl.get_contract_from_name("C")[0].get_function_from_signature("f(uint256,address)")
        node = next(n for n in f.nodes if n.irs_of(Binary) and n.irs_ssa_of(Binary))
        binary = node.irs_of(Binary)[0]
        node.irs = [ir for ir in node.irs if ir is not binary]
        assert binary not in node.irs_of(Binary)
        node.irs_ssa = []
        assert node.irs_ssa_of(Binary) == []
        ret = next(ir for n in f.nodes for ir in n.irs_ssa_of(Return))
        node.add_ssa_ir(ret)
        assert node.irs_ssa_of(Return) == [ret]


def test_target_contract(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        c = sl.get_contract_from_name("C")[0]
        f = c.get_function_from_signature("f(uint256,address)")
        calls = [call for call in f.calls if call.is_high_level]
        assert [call.operation for call in calls] == f.irs_of(HighLevelCall)
        names = [d.name if d else None for d in (call.target_contract for call in calls)]
        targets = {call.operation: call.target_contract for call in calls}
        with pytest.deprecated_call():
            paired = f.high_level_calls
        with pytest.deprecated_call():
            ssa = [ir.destination_contract for n in f.nodes for ir in n.irs_ssa_of(HighLevelCall)]
    assert names == ["C", "L", "I"]
    assert all(contract is targets[ir] for contract, ir in paired)
    assert ssa == [call.target_contract for call in calls]


def _static_types(node: Node, function: Function) -> None:
    """Checked by ty, not run"""
    assert_type(node.irs_of(Binary), list[Binary])
    assert_type(node.irs_ssa_of(HighLevelCall), list[HighLevelCall])
    assert_type(function.irs_of(Return), list[Return])
