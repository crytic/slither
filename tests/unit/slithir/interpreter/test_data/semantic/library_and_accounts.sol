// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: linked libraries and isoltest builtins
library L {
    function twice(uint256 x) external pure returns (uint256) {
        return 2 * x;
    }
}

contract C {
    function twice(uint256 x) external pure returns (uint256) {
        return L.twice(x);
    }

    function sender() external view returns (address) {
        return msg.sender;
    }

    function pay() external payable returns (uint256) {
        return address(this).balance;
    }
}
// ----
// library: L
// twice(uint256): 21 -> 42
// sender() -> 0x1212121212121212121212121212120000000012
// account: 2 -> 0x1212121212121212121212121212120000002012
// sender() -> 0x1212121212121212121212121212120000002012
// pay(), 5 wei -> 5
// balance -> 5
