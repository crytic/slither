"""Regression tests for the source patches applied by slither-flat (Flattening)."""

from typing import Any

from slither.tools.flattening.flattening import Flattening

SOURCE = """
pragma solidity 0.8.19;
library L {
    function f(uint a) external pure returns (uint) { return a; }
    function g(uint a) public pure returns (uint) { return a; }
}
contract C {
    uint private x;
    function h(uint[] calldata a) external returns (uint) { assert(a.length > 0); return a[0]; }
}
"""


def _patched(slither_from_solidity_source, contract_name: str, **kwargs: Any) -> str:
    with slither_from_solidity_source(SOURCE) as sl:
        cu = sl.compilation_units[0]
        flat = Flattening(cu, **kwargs)
        return flat._source_codes[cu.get_contract_from_name(contract_name)[0]]


def test_external_to_public(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", external_to_public=True)
    assert "function h(uint[] memory a) public returns" in code


def test_convert_library_to_internal(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "L", convert_library_to_internal=True)
    assert "function f(uint a) internal pure" in code
    assert "function g(uint a) internal pure" in code


def test_private_to_internal(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", private_to_internal=True)
    assert "uint internal x;" in code


def test_remove_assert(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", remove_assert=True)
    assert " // assert(a.length > 0)" in code
