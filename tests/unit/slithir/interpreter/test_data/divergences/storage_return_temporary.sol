// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The temporary holding a storage reference returned by an internal call was copied to
// memory, so assigning it to a storage pointer failed (found by the points-to oracle)
contract StorageReturnTemporary {
    struct S {
        uint256 a;
        mapping(uint256 => uint256) m;
    }

    S[] list;
    mapping(address => S) byUser;

    function pick(bool c, uint256 i) internal returns (S storage) {
        if (list.length == 0) list.push();
        return c ? list[0] : byUser[address(uint160(i))];
    }

    function f(bool c, uint256 i) external returns (uint256) {
        S storage z = pick(c, i);
        z.m[i] = 5;
        z.a += i % 7;
        pick(!c, i).a = 3;
        return z.a + z.m[i] + list[0].a;
    }
}
