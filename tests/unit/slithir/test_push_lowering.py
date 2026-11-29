"""Lowering of push: the pushed value is read before the array grows."""

import pytest
from eth_abi.abi import decode
from eth_utils.crypto import keccak

from slither.slithir.interpreter import Interpreter


PUSH = """
contract P {
    uint256[] public items;
    function f() external { items.push(items.length); }
    function get(uint256 i) external view returns (uint256) { return items[i]; }
}
"""

PUSH_STRUCT_MEMBER = """
contract P {
    struct S { uint256[] a; }
    S s;
    function f() external { s.a.push(s.a.length); }
    function get(uint256 i) external view returns (uint256) { return s.a[i]; }
}
"""

PUSH_NESTED = """
contract P {
    uint256[][] t;
    constructor() { t.push(); }
    function f() external { t[0].push(t[0].length); }
    function get(uint256 i) external view returns (uint256) { return t[0][i]; }
}
"""


PUSH_ASSIGN_NEW_ELEMENT = """
contract P {
    uint256[] items;
    function f() external { items.push() = 7; items.push() += 2; }
    function get(uint256 i) external view returns (uint256) { return items[i]; }
}
"""

PUSH_STORAGE_POINTER_TO_NEW_ELEMENT = """
contract P {
    struct S { uint256 a; uint256 b; }
    S[] items;
    function f() external { S storage it = items.push(); it.a = 7; items.push().b = 2; }
    function get(uint256 i) external view returns (uint256) { return items[i].a + items[i].b; }
}
"""


def _run_f_then_get(slither, calls: int, indexes: int) -> list[int]:
    contract = slither.get_contract_from_name("P")[0]
    interpreter = Interpreter(contract.compilation_unit)
    interpreter.deploy(contract, 1, 2)
    for _ in range(calls):
        assert interpreter.transact(1, 2, keccak(text="f()")[:4]).success
    values = []
    for index in range(indexes):
        data = keccak(text="get(uint256)")[:4] + index.to_bytes(32, "big")
        values.append(decode(["uint256"], interpreter.transact(1, 2, data).output)[0])
    return values


@pytest.mark.parametrize("source", [PUSH_ASSIGN_NEW_ELEMENT, PUSH_STORAGE_POINTER_TO_NEW_ELEMENT])
def test_push_without_value_returns_the_new_element(
    slither_from_solidity_source, source: str
) -> None:
    with slither_from_solidity_source(source, "0.8.19") as slither:
        assert _run_f_then_get(slither, 1, 2) == [7, 2]


PUSH_RETURNS_LENGTH = """
contract P {
    uint256[] items;
    uint256 n;
    function f() external { n = items.push(5) * 10; }
    function get(uint256) external view returns (uint256) { return n; }
}
"""


def test_push_returns_the_new_length_before_solc_0_6(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(PUSH_RETURNS_LENGTH, "0.5.17") as slither:
        assert _run_f_then_get(slither, 2, 1) == [20]


@pytest.mark.parametrize("source", [PUSH, PUSH_STRUCT_MEMBER, PUSH_NESTED])
def test_push_of_the_length_pushes_the_previous_length(
    slither_from_solidity_source, source: str
) -> None:
    with slither_from_solidity_source(source, "0.8.19") as slither:
        assert _run_f_then_get(slither, 2, 2) == [0, 1]
