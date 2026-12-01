"""Functions returning msg.sender, directly or through copies and calls (crytic/slither#2755)."""

import pytest

from slither.analyses.returned_values import returned_values, returns_source
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from tests.utils import find_function

SENDER = SolidityVariableComposed("msg.sender")
ORIGIN = SolidityVariableComposed("tx.origin")
DATA = SolidityVariableComposed("msg.data")

SOURCE = """
abstract contract Context {
    function _msgSender() internal view virtual returns (address) { return msg.sender; }
}
abstract contract ERC2771Context is Context {
    address immutable _forwarder;
    constructor(address forwarder) { _forwarder = forwarder; }
    function _msgSender() internal view virtual override returns (address) {
        if (msg.sender == _forwarder && msg.data.length >= 20) {
            return address(bytes20(msg.data[msg.data.length - 20:]));
        }
        return super._msgSender();
    }
}
library L { function same(address a) internal pure returns (address) { return a; } }
contract C is Context {
    using L for address;
    address owner;
    function caller() public view returns (address) { return _msgSender(); }
    function copy() public view returns (address) { address s = msg.sender; return s; }
    function named() public view returns (address s) { s = msg.sender; }
    function chained() public view returns (address) { return caller(); }
    function pair() public view returns (address, uint256) { return (msg.sender, 1); }
    function unpacked() public view returns (uint256 n, address s) { (s, n) = pair(); }
    function forwarded() public view returns (address, uint256) { return pair(); }
    function same(address a) internal pure returns (address) { return a; }
    function throughArgument() public view returns (address payable) {
        return payable(same(msg.sender));
    }
    function throughLibrary() public view returns (address) { return msg.sender.same(); }
    function parameter(address a, address b) public pure returns (address) { return b; }
    function looped(uint256 n) public view returns (address s) {
        s = msg.sender;
        for (uint256 i; i < n; i++) { s = s; }
    }
    function recursive(uint256 n) public view returns (address) {
        if (n == 0) return msg.sender;
        return recursive(n - 1);
    }
    function origin() public view returns (address) { return tx.origin; }
    function stored() public view returns (address) { return owner; }
    function oneBranch(bool b) public view returns (address) {
        if (b) return msg.sender;
        return owner;
    }
    function hashed() public view returns (bytes32) { return keccak256(abi.encode(msg.sender)); }
    function external_() public view returns (address) { return this.caller(); }
}
contract Forwarded is C, ERC2771Context {
    constructor() ERC2771Context(address(1)) {}
    function _msgSender() internal view override(Context, ERC2771Context) returns (address) {
        return ERC2771Context._msgSender();
    }
}
"""


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        ("caller", [0]),
        ("copy", [0]),
        ("named", [0]),
        ("chained", [0]),
        ("pair", [0]),
        ("unpacked", [1]),
        ("forwarded", [0]),
        ("throughArgument", [0]),
        ("throughLibrary", [0]),
        ("looped", [0]),
        ("recursive", [0]),
        ("origin", []),
        ("stored", []),
        ("oneBranch", []),
        ("hashed", []),
        # Called through this, msg.sender is the contract itself
        ("external_", []),
    ],
)
def test_returns_msg_sender(slither_from_solidity_source, function: str, expected: list) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        assert returns_source(find_function(slither, function), SENDER) == expected


def test_other_sources(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        assert returns_source(find_function(slither, "origin"), ORIGIN) == [0]
        assert returns_source(find_function(slither, "copy"), ORIGIN) == []
        parameter = find_function(slither, "parameter")
        a, b = parameter.parameters
        assert returns_source(parameter, b) == [0]
        assert returns_source(parameter, a) == []
        assert returns_source(parameter, b, exact=False) == [0]
        assert returned_values(find_function(slither, "same")) == (
            find_function(slither, "same").parameters[0],
        )


def test_a_parameter_of_another_function_is_refused(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        other = find_function(slither, "parameter").parameters[0]
        with pytest.raises(ValueError, match=r"is not a parameter of C\.copy"):
            returns_source(find_function(slither, "copy"), other)


def test_dependency_is_weaker_than_equality(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        assert returns_source(find_function(slither, "oneBranch"), SENDER, exact=False) == [0]
        assert returns_source(find_function(slither, "hashed"), SENDER, exact=False) == [0]
        assert returns_source(find_function(slither, "stored"), SENDER, exact=False) == []
        assert returns_source(find_function(slither, "unpacked"), SENDER, exact=False) == [1]


def test_erc2771_override_is_resolved_per_binding(slither_from_solidity_source) -> None:
    """caller() returns msg.sender where Context._msgSender runs, and not where
    ERC2771Context overrides it: there it returns the sender appended to the calldata when
    the forwarder calls."""
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        for name in ("caller", "chained"):
            plain = find_function(slither, name)
            forwarded = find_function(slither, name, contract="Forwarded")
            assert plain.contract.name == "C"
            assert returns_source(plain, SENDER) == [0]
            assert returns_source(forwarded, SENDER) == []
            assert returns_source(forwarded, SENDER, exact=False) == [0]
            assert returns_source(forwarded, DATA, exact=False) == [0]
            assert returns_source(plain, DATA, exact=False) == []
        assert returns_source(find_function(slither, "copy", contract="Forwarded"), SENDER) == [0]


@pytest.mark.parametrize("version", ["0.4.25", "0.5.17", "0.7.6"])
def test_older_compilers(slither_from_solidity_source, version: str) -> None:
    source = """
contract C {
    address owner;
    function _sender() internal view returns (address) { return msg.sender; }
    function copy() public view returns (address) { address s = _sender(); return s; }
    function either(bool b) public view returns (address) { return b ? msg.sender : owner; }
}
"""
    with slither_from_solidity_source(source, version) as slither:
        assert returns_source(find_function(slither, "copy"), SENDER) == [0]
        assert returns_source(find_function(slither, "either"), SENDER) == []


def test_inline_assembly_caller_and_origin(slither_from_solidity_source) -> None:
    """Yul caller() and origin() are msg.sender and tx.origin; a value stored to memory and
    loaded back is not followed."""
    source = """
contract C {
    function sender() public view returns (address r) { assembly { r := caller() } }
    function origin_() public view returns (address r) { assembly { r := origin() } }
    function throughMemory() public view returns (address r) {
        assembly {
            mstore(0x00, caller())
            r := mload(0x00)
        }
    }
}
"""
    with slither_from_solidity_source(source, "0.8.28") as slither:
        assert returns_source(find_function(slither, "sender"), SENDER) == [0]
        assert returns_source(find_function(slither, "origin_"), ORIGIN) == [0]
        assert returns_source(find_function(slither, "origin_"), SENDER) == []
        assert returns_source(find_function(slither, "throughMemory"), SENDER) == []
