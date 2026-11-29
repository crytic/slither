// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The type argument `C[]` of abi.decode lost its array dimension when its element was not an
// elementary type, and `uint8[2][]` lost the dimension written second (solc semantic test
// abicoder/contract_array.sol)
contract ArrayTypeArgument {
    enum E { A, B, C }

    function f(uint8 n) external pure returns (ArrayTypeArgument[] memory) {
        ArrayTypeArgument[] memory c = new ArrayTypeArgument[](n % 4);
        return abi.decode(abi.encode(c), (ArrayTypeArgument[]));
    }

    function g(uint8 a, uint8 b) external pure returns (uint8[2][] memory, E[] memory) {
        uint8[2][] memory x = new uint8[2][](1);
        x[0] = [a, b];
        E[] memory e = new E[](2);
        e[1] = E(b % 3);
        return abi.decode(abi.encode(x, e), (uint8[2][], E[]));
    }
}
