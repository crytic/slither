"""crytic/slither#1701: `type` of a binary, unary or assignment operation is the type of its
result, and `operator` is its operator."""

import pytest

from slither.core.declarations import Function
from slither.hir.assignment_operation import AssignmentOperation, AssignmentOperationType
from slither.hir.binary_operation import BinaryOperation, BinaryOperationType
from slither.hir.unary_operation import UnaryOperation, UnaryOperationType

SOLIDITY = """
contract C {
    uint8 x;
    function assign(uint8 a) public returns (uint8) { x += a; x = a; return x; }
    function add(uint8 a, uint8 b) public pure returns (uint8) { return a + b; }
    function neg(int16 a) public pure returns (int16) { return -a; }
    function less(uint a, uint b) public pure returns (bool) { return a < b; }
}
"""

VYPER = """
x: uint8

@external
def assign(a: uint8) -> uint8:
    self.x += a
    self.x = a
    return self.x

@external
def add(a: uint8, b: uint8) -> uint8:
    return a + b

@external
def neg(a: int16) -> int16:
    return -a

@external
def less(a: uint256, b: uint256) -> bool:
    return a < b
"""


def _operation[T](function: Function, kind: type[T]) -> T:
    found = [node.expression for node in function.nodes if isinstance(node.expression, kind)]
    assert len(found) == 1, f"expected one {kind.__name__} in {function.name}: {found}"
    return found[0]


def _check(functions: dict[str, Function]) -> None:
    addition = _operation(functions["add"], BinaryOperation)
    assert addition.operator is BinaryOperationType.ADDITION
    assert addition.type == "uint8"
    assert str(addition) == "a + b"

    negation = _operation(functions["neg"], UnaryOperation)
    assert negation.operator is UnaryOperationType.MINUS_PRE
    assert negation.type == "int16"
    assert str(negation) == "- a"

    comparison = _operation(functions["less"], BinaryOperation)
    assert comparison.operator is BinaryOperationType.LESS
    assert comparison.type == "bool"

    assignments = [
        node.expression
        for node in functions["assign"].nodes
        if isinstance(node.expression, AssignmentOperation)
    ]
    assert [a.operator for a in assignments] == [
        AssignmentOperationType.ASSIGN_ADDITION,
        AssignmentOperationType.ASSIGN,
    ]
    assert [a.type for a in assignments] == ["uint8", "uint8"]
    assert str(assignments[0]).endswith("x += a")


@pytest.mark.parametrize("legacy", [False, True])
def test_solc_operation_types(slither_from_solidity_source, legacy: bool) -> None:
    with slither_from_solidity_source(SOLIDITY, legacy=legacy) as sl:
        contract = sl.get_contract_from_name("C")[0]
        _check({f.name: f for f in contract.functions})


def test_vyper_operation_types(slither_from_vyper_source) -> None:
    with slither_from_vyper_source(VYPER) as sl:
        _check({f.name: f for f in sl.contracts[0].functions})
