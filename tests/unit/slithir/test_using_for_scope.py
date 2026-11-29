"""`using A for B` resolves in the contract declaring the function, inherited only before 0.7.0"""

import pytest

from slither.slithir.operations import LibraryCall


SOURCE = """
pragma solidity >=0.6.0;
library LibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
library LibB { function pong(uint256 v) internal pure returns (uint256) { return v + 2; } }
abstract contract BaseA {
    using LibA for uint256;
    function a(uint256 v) public pure returns (uint256) { return v.ping(); }
}
abstract contract BaseB {
    using LibB for uint256;
    function b(uint256 v) public pure returns (uint256) { return v.pong(); }
}
contract Derived is BaseA, BaseB {
    function c(uint256 v) public pure returns (uint256) { return v.ping() + v.pong(); }
}
"""

DERIVED_ONLY = """
pragma solidity ^0.8.0;
library LibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
abstract contract Base {
    using LibA for *;
    function a(uint256 v) public pure returns (uint256) { return v.ping(); }
}
library LibB { function other(bytes32 v) internal pure returns (bytes32) { return v; } }
contract Derived is Base {
    using LibB for *;
}
"""


def _library_calls(slither, contract: str, signature: str) -> list[str]:
    function = slither.get_contract_from_name(contract)[0].get_function_from_signature(signature)
    return [
        ir.function.canonical_name
        for ir in function.slithir_operations
        if isinstance(ir, LibraryCall)
    ]


def test_inherited_body_uses_its_declaring_contract(slither_from_solidity_source) -> None:
    """crytic/slither#3082: Derived's own directives must not replace Base's in Base.a"""
    with slither_from_solidity_source(DERIVED_ONLY, "0.8.19") as slither:
        assert _library_calls(slither, "Derived", "a(uint256)") == ["LibA.ping(uint256)"]


@pytest.mark.parametrize("version", ["0.6.12", "0.8.19"])
def test_each_base_keeps_its_directive(slither_from_solidity_source, version: str) -> None:
    with slither_from_solidity_source(SOURCE.replace(" v.ping() + v.pong()", " 0"), version) as sl:
        assert _library_calls(sl, "Derived", "a(uint256)") == ["LibA.ping(uint256)"]
        assert _library_calls(sl, "Derived", "b(uint256)") == ["LibB.pong(uint256)"]


def test_directives_are_inherited_before_0_7(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.6.12") as slither:
        calls = _library_calls(slither, "Derived", "c(uint256)")
        assert calls == ["LibA.ping(uint256)", "LibB.pong(uint256)"]
