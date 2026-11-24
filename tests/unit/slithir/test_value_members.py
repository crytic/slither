"""Members whose value an operation computes are temporaries holding typed constants."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from eth_utils.crypto import keccak

from slither import Slither
from slither.core.solidity_types import ElementaryType
from slither.slithir.operations import Assignment, OperationWithLValue, SolidityCall
from slither.slithir.variables import Constant, ReferenceVariable, TemporaryVariable

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

SOURCE = """
interface I { function f() external; }
contract K {
    event E(uint256);
    function selectors() external pure returns (bytes4, bytes32, bytes4) {
        return (I.f.selector, E.selector, type(I).interfaceId);
    }
    function balances() external view returns (uint256) {
        return msg.sender.balance;
    }
    function code() external pure returns (bytes memory) {
        return type(Child).creationCode;
    }
    function literals() external pure returns (bytes memory, bytes memory) {
        return (hex"ff00", "0x12");
    }
}
contract Child {}
"""


def _operations(slither: Slither, signature: str) -> list[OperationWithLValue]:
    function = slither.get_contract_from_name("K")[0].get_function_from_signature(signature)
    assert function is not None
    return [ir for n in function.nodes for ir in n.irs if isinstance(ir, OperationWithLValue)]


def test_value_members_are_temporaries(slither_from_solidity_source: SlitherFromSource) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        for signature in ("selectors()", "balances()", "code()"):
            for ir in _operations(slither, signature):
                if isinstance(ir, (Assignment, SolidityCall)):
                    assert not isinstance(ir.lvalue, ReferenceVariable), str(ir)
        balance = next(
            ir for ir in _operations(slither, "balances()") if isinstance(ir, SolidityCall)
        )
        assert isinstance(balance.lvalue, TemporaryVariable)
        assert balance.lvalue.type == ElementaryType("uint256")


def test_bytes_constants_are_hex(slither_from_solidity_source: SlitherFromSource) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        selectors = [
            ir.rvalue for ir in _operations(slither, "selectors()") if isinstance(ir, Assignment)
        ]
        assert [c.value for c in selectors if isinstance(c, Constant)] == [
            "0x26121ff0",
            "0x" + keccak(text="E(uint256)").hex(),
            "0x26121ff0",
        ]
        code = next(ir for ir in _operations(slither, "code()") if isinstance(ir, Assignment))
        assert isinstance(code.rvalue, Constant)
        creation = code.rvalue.bytes_value()
        assert creation is not None and creation.startswith(bytes.fromhex("6080"))
        constants = [
            r
            for n in slither.get_contract_from_name("K")[0]
            .get_function_from_signature("literals()")
            .nodes
            for ir in n.irs
            for r in ir.read
            if isinstance(r, Constant)
        ]
        # A hex literal that is not UTF-8 is distinguished from a string that looks like hex
        assert [c.bytes_value() for c in constants] == [b"\xff\x00", None]
