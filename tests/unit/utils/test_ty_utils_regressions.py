"""Regression tests for bugs found while typing slither/utils with ty (ty-utils)"""

from fractions import Fraction

from slither.utils.integer_conversion import convert_string_to_fraction
from slither.utils.upgradeability import get_proxy_implementation_slot, get_proxy_implementation_var

KECCAK_SLOT_PROXY = """
pragma solidity ^0.8.0;

contract KeccakSlotProxy {
    bytes32 internal constant IMPL_SLOT = keccak256("my.proxy.implementation");

    function _implementation() internal view returns (address impl) {
        bytes32 slot = IMPL_SLOT;
        assembly {
            impl := sload(slot)
        }
    }

    function _delegate(address implementation) internal {
        assembly {
            calldatacopy(0, 0, calldatasize())
            let result := delegatecall(gas(), implementation, 0, calldatasize(), 0, 0)
            returndatacopy(0, 0, returndatasize())
            switch result
            case 0 { revert(0, returndatasize()) }
            default { return(0, returndatasize()) }
        }
    }

    fallback() external payable {
        _delegate(_implementation());
    }
}
"""


def test_convert_string_to_fraction_returns_fraction() -> None:
    # bytes and too-large-but-zero exponents used to return a plain int
    assert isinstance(convert_string_to_fraction(b"\x01\x00"), Fraction)
    assert convert_string_to_fraction(b"\x01\x00") == 256
    assert isinstance(convert_string_to_fraction("0e100"), Fraction)
    assert convert_string_to_fraction("0e100") == 0


def test_proxy_slot_from_computed_constant(slither_from_solidity_source) -> None:
    # A constant slot computed with keccak256 used to raise
    # AttributeError: 'CallExpression' object has no attribute 'value'
    with slither_from_solidity_source(KECCAK_SLOT_PROXY, "0.8.15") as sl:
        proxy = sl.get_contract_from_name("KeccakSlotProxy")[0]
        assert get_proxy_implementation_var(proxy) == proxy.get_state_variable_from_name(
            "IMPL_SLOT"
        )
        assert get_proxy_implementation_slot(proxy) is None
