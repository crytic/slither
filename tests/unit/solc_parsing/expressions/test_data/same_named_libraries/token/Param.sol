// SPDX-License-Identifier: MIT
pragma solidity 0.8.15;
struct TokenParam { uint256 b; }
library ParamLibrary {
    function check(TokenParam memory p) internal pure { require(p.b > 0); }
}
