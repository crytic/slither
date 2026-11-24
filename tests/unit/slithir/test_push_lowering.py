"""Lowering of push: the pushed value is read before the array grows."""

from eth_abi.abi import decode
from eth_utils.crypto import keccak

from slither.slithir.interpreter import Interpreter

PUSH = """
contract P {
    uint256[] public items;
    function f() external { items.push(items.length); }
}
"""


def test_push_of_the_length_pushes_the_previous_length(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(PUSH, "0.8.19") as slither:
        contract = slither.get_contract_from_name("P")[0]
        interpreter = Interpreter(contract.compilation_unit)
        interpreter.deploy(contract, 1, 2)
        for _ in range(2):
            assert interpreter.transact(1, 2, keccak(text="f()")[:4]).success
        values = []
        for index in range(2):
            data = keccak(text="items(uint256)")[:4] + index.to_bytes(32, "big")
            values.append(decode(["uint256"], interpreter.transact(1, 2, data).output)[0])
        assert values == [0, 1]
