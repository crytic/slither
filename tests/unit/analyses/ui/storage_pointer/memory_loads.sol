// A load of a memory location returns the references stored at that location only.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract C {
    struct Reserve {
        string symbol;
        string name;
        uint256 amount;
    }

    uint256 total;

    function names(uint256 v) external returns (Reserve[] memory) {
        Reserve[] memory reserves = new Reserve[](3);
        for (uint256 i = 0; i < reserves.length; i++) {
            Reserve memory reserve = reserves[i];
            reserve.symbol = string(abi.encodePacked(i));
            reserve.name = reserve.symbol;
            reserve.amount = v;
        }
        total = v; //~ depends: total <- v
        return reserves;
    }
}
