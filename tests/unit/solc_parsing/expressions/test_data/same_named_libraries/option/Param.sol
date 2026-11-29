// SPDX-License-Identifier: MIT
pragma solidity 0.8.15;
struct OptionParam { uint256 a; }
library ParamLibrary {
    function check(OptionParam memory p, uint96 ts) internal pure { require(p.a > ts); }
}
