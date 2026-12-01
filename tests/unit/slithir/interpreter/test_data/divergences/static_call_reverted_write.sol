// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// A write that a failed inner call undid does not fail the static call around it (solc
// semantic test various/different_call_type_transient.sol)
contract Writer {
    uint256 public value;

    function set(uint256 v) external {
        value = v;
    }
}

contract StaticCallRevertedWrite {
    Writer writer = new Writer();

    function probe(uint256 v) public view returns (bool) {
        (bool ok, ) = address(writer).staticcall(abi.encodeCall(Writer.set, (v)));
        return ok;
    }

    function f(uint256 v) external view returns (bool) {
        return this.probe(v);
    }
}
