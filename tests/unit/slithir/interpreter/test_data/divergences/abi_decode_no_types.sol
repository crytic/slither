// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// `abi.decode(data, ())` decodes nothing and succeeds; generating its IR failed an assertion
// on the empty type tuple.
contract AbiDecodeNoTypes {
    uint256 public calls;

    function f(bytes calldata data) external {
        abi.decode(data, ());
        calls += 1;
    }
}
