// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Functions named value or gas were taken for the .value() and .gas() call options of
// solc < 0.7: the call was dropped (crytic/slither#1923) or kept an extra argument (#2046)
interface INamed {
    function value(uint256 z) external returns (uint256, uint256);

    function gas(uint256 z) external returns (uint256, uint256);
}

library Lib {
    struct S {
        uint256 x;
    }

    function value(S memory s, uint256 i) internal pure returns (uint256) {
        return s.x * 3 + i;
    }
}

contract NamedValueAndGas {
    using Lib for Lib.S;

    uint256 public counter;

    function value(uint256 z) external returns (uint256, uint256) {
        counter += z;
        return (z, z * 2);
    }

    function gas(uint256 z) external returns (uint256, uint256) {
        counter += 1;
        return (z + 1, z + 2);
    }

    function interfaceCalls(uint8 z) external returns (uint256) {
        (uint256 a, uint256 b) = INamed(address(this)).value(z);
        (uint256 c, uint256 d) = INamed(address(this)).gas(z);
        return a + b * 10 + c * 100 + d * 1000;
    }

    function libraryCalls(uint8 z) external pure returns (uint256) {
        Lib.S memory s = Lib.S(z);
        return Lib.value(s, 1) + s.value(2);
    }
}
