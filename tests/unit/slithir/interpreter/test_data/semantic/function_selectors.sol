// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// functionTypes/selector_1.sol: the selector of a function named without `this`, and of a
// function taking a struct, whose ABI signature spells the struct as a tuple
contract B {
    struct S {
        uint256 a;
    }

    function ext() external {}
    function pub() public {}
    function withStruct(S memory) public {}
}

contract C is B {
    function test() public view returns (bytes4, bytes4, bytes4, bytes4) {
        return (B.ext.selector, B.pub.selector, this.ext.selector, pub.selector);
    }

    function structSelector() public pure returns (bool) {
        return withStruct.selector == bytes4(keccak256("withStruct((uint256))"));
    }
}
// ----
// test() -> 0xcf9f23b500000000000000000000000000000000000000000000000000000000, 0x7defb41000000000000000000000000000000000000000000000000000000000, 0xcf9f23b500000000000000000000000000000000000000000000000000000000, 0x7defb41000000000000000000000000000000000000000000000000000000000
// structSelector() -> true
